from __future__ import annotations

from collections.abc import Callable
from hashlib import blake2s
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from themeflow.market.tdx_server_pool import default_server_pool_path, load_active_servers


DEFAULT_TDX_SERVERS: tuple[tuple[str, int], ...] = (
    ("139.9.43.104", 7709),
    ("139.9.50.246", 7709),
    ("114.28.173.133", 7709),
    ("103.251.85.94", 7709),
    ("139.9.43.31", 7709),
    ("139.9.90.169", 7709),
    ("114.28.173.134", 7709),
    ("114.28.173.135", 7709),
)

PYTDX_QUOTE_BATCH_SIZE = 80


@dataclass(slots=True)
class TdxLive:
    dry_run: bool = False
    client_factory: Callable[[], Any] | None = None
    tdx_servers: list[tuple[str, int]] | None = None
    server_pool_path: Path | str | None = None
    timeout: float = 3.0
    provider: str = "auto"

    def realtime_quote(self, codes: list[str]) -> list[dict]:
        if self.dry_run:
            return [{"code": code, "dry_run": True, "available": False} for code in codes]
        if self.provider.lower() == "pytdx":
            return self._quote_with_pytdx(codes)
        if self.client_factory:
            return self._quote_with_mootdx_client(codes, self._client())
        client = self._client()
        fallback_reason = ""
        if isinstance(client, dict):
            fallback_reason = str(client.get("reason") or "mootdx unavailable")
            primary = [{**client, "code": code, "dry_run": False, "available": False} for code in codes]
        else:
            primary = self._quote_with_mootdx_client(codes, client)
            if all(row.get("available") for row in primary):
                return primary
            fallback_reason = _join_reasons(primary) or "mootdx quote not returned"
            if fallback_reason == "quote not returned":
                fallback_reason = "mootdx quote not returned"
        fallback = self._quote_with_pytdx(codes)
        if any(row.get("available") for row in fallback):
            return _merge_quotes(primary, fallback)
        reason = _join_reasons(fallback) or "pytdx quote not returned"
        return [
            {
                **row,
                "available": False,
                "reason": _combine_reason(fallback_reason, reason),
            }
            for row in primary
        ]

    def _quote_with_mootdx_client(self, codes: list[str], client: Any) -> list[dict]:
        if isinstance(client, dict):
            return [{**client, "code": code, "dry_run": False, "available": False} for code in codes]
        try:
            rows = _rows(client.quotes(symbol=codes))
        except TypeError:
            rows = _rows(client.quotes(codes))
        except Exception as exc:
            return [{"code": code, "dry_run": False, "available": False, "reason": str(exc)} for code in codes]
        by_code = {_code(row): row for row in rows}
        return [self._quote_payload(code, by_code.get(code, {})) for code in codes]

    def _quote_with_pytdx(self, codes: list[str]) -> list[dict]:
        try:
            from pytdx.hq import TdxHq_API  # type: ignore
        except Exception as exc:
            reason = f"pytdx not installed: {exc}"
            return [{"code": code, "dry_run": False, "available": False, "reason": reason} for code in codes]

        errors: list[str] = []
        for ip, port in self._rotated_tdx_servers(codes):
            api = TdxHq_API()
            connected = False
            try:
                connected = bool(api.connect(ip, int(port), time_out=self.timeout))
                if not connected:
                    errors.append(f"{ip}:{port}=connect_false")
                    continue
                by_code = _quote_pytdx_batches(api, codes)
                if not any(by_code.values()):
                    errors.append(f"{ip}:{port}=empty_quotes")
                    continue
                return [self._quote_payload(code, by_code.get(code, {})) for code in codes]
            except Exception as exc:
                errors.append(f"{ip}:{port}={exc}")
            finally:
                if connected:
                    try:
                        api.disconnect()
                    except Exception:
                        pass
        detail = "; ".join(errors) if errors else "no server attempted"
        reason = f"pytdx connect/query failed after {len(errors)} server attempts: {detail}"
        return [{"code": code, "dry_run": False, "available": False, "reason": reason} for code in codes]

    def minute_bars(self, code: str, count: int = 240) -> list[dict]:
        if self.dry_run:
            return [{"code": code, "count": count, "dry_run": True}]
        client = self._client()
        if isinstance(client, dict):
            return [{**client, "code": code, "count": count, "available": False}]
        try:
            rows = _rows(client.bars(symbol=code, count=count))
        except TypeError:
            rows = _rows(client.bars(code, count=count))
        except Exception as exc:
            return [{"code": code, "count": count, "available": False, "reason": str(exc)}]
        return [self._bar_payload(code, row) for row in rows]

    def adapter_status(self) -> dict:
        client = self._client()
        if isinstance(client, dict):
            return {"available": False, "reason": client.get("reason", "unavailable")}
        return {"available": True, "provider": type(client).__name__}

    def _client(self):
        if self.client_factory:
            try:
                return self.client_factory()
            except Exception as exc:
                return {"reason": str(exc)}
        try:
            from mootdx.quotes import Quotes  # type: ignore

            return Quotes.factory(market="std")
        except Exception:
            try:
                from pytdx.hq import TdxHq_API  # type: ignore

                return TdxHq_API()
            except Exception:
                return {"reason": "mootdx/pytdx not installed"}

    def _tdx_servers(self) -> tuple[tuple[str, int], ...]:
        if self.tdx_servers:
            return tuple((str(ip), int(port)) for ip, port in self.tdx_servers)
        pool_path = self.server_pool_path or default_server_pool_path()
        active = load_active_servers(pool_path)
        stale_last_good = load_active_servers(pool_path, max_age_days=None)
        return _unique_servers((*active, *DEFAULT_TDX_SERVERS, *stale_last_good))

    def _rotated_tdx_servers(self, codes: list[str]) -> tuple[tuple[str, int], ...]:
        servers = self._tdx_servers()
        if len(servers) < 2 or not codes:
            return servers
        normalized = [str(code).strip() for code in codes if str(code).strip()]
        if not normalized:
            return servers
        material = f"{normalized[0]}|{normalized[-1]}|{len(normalized)}".encode("ascii", errors="ignore")
        offset = int.from_bytes(blake2s(material, digest_size=4).digest(), byteorder="big") % len(servers)
        return servers[offset:] + servers[:offset]

    @staticmethod
    def _quote_payload(code: str, row: dict[str, Any]) -> dict:
        if not row:
            return {"code": code, "dry_run": False, "available": False, "reason": "quote not returned"}
        price = _float(row, "price", "close", "last")
        last_close = _float(row, "last_close", "pre_close", "lastclose")
        change_pct = (price / last_close - 1.0) if price and last_close else 0.0
        return {
            "code": code,
            "dry_run": False,
            "available": True,
            "price": price,
            "last_close": last_close,
            "open": _float(row, "open"),
            "high": _float(row, "high"),
            "low": _float(row, "low"),
            "vol": _float(row, "vol", "volume"),
            "amount": _float(row, "amount"),
            "change_pct": change_pct,
        }

    @staticmethod
    def _bar_payload(code: str, row: dict[str, Any]) -> dict:
        return {
            "code": code,
            "available": True,
            "datetime": str(row.get("datetime") or row.get("date") or ""),
            "open": _float(row, "open"),
            "close": _float(row, "close"),
            "high": _float(row, "high"),
            "low": _float(row, "low"),
            "vol": _float(row, "vol", "volume"),
            "amount": _float(row, "amount"),
        }


def _rows(value) -> list[dict]:
    if value is None:
        return []
    if hasattr(value, "to_dict"):
        try:
            return list(value.to_dict("records"))
        except TypeError:
            return list(value.to_dict().values())
    if isinstance(value, dict):
        return [value]
    return [dict(row) for row in value]


def _quote_pytdx_batches(api: Any, codes: list[str]) -> dict[str, dict]:
    by_code: dict[str, dict] = {}
    for batch in _batches(codes, PYTDX_QUOTE_BATCH_SIZE):
        by_code.update(_quote_pytdx_batch_resilient(api, batch))
    return by_code


def _quote_pytdx_batch_resilient(api: Any, codes: list[str]) -> dict[str, dict]:
    if not codes:
        return {}
    symbols = [(_market_for_code(code), code) for code in codes]
    rows = _rows(api.get_security_quotes(symbols))
    if rows:
        return {_code(row): row for row in rows}
    if len(codes) == 1:
        return {}
    midpoint = len(codes) // 2
    result = _quote_pytdx_batch_resilient(api, codes[:midpoint])
    result.update(_quote_pytdx_batch_resilient(api, codes[midpoint:]))
    return result


def _unique_servers(servers) -> tuple[tuple[str, int], ...]:
    result: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    for ip, port in servers:
        try:
            endpoint = (str(ip), int(port))
        except (TypeError, ValueError):
            continue
        if endpoint in seen:
            continue
        seen.add(endpoint)
        result.append(endpoint)
    return tuple(result)


def _batches(codes: list[str], batch_size: int) -> list[list[str]]:
    size = max(1, int(batch_size))
    return [codes[index : index + size] for index in range(0, len(codes), size)]


def _code(row: dict) -> str:
    return str(row.get("code") or row.get("symbol") or row.get("证券代码") or "")


def _float(row: dict, *keys: str) -> float:
    for key in keys:
        try:
            value = row.get(key)
            if value is not None and value != "":
                return float(value)
        except (TypeError, ValueError):
            continue
    return 0.0


def _market_for_code(code: str) -> int:
    text = str(code).strip()
    if text.startswith(("5", "6", "9", "11", "13")):
        return 1
    return 0


def _join_reasons(rows: list[dict]) -> str:
    reasons: list[str] = []
    for row in rows:
        reason = str(row.get("reason") or "").strip()
        if reason and reason not in reasons:
            reasons.append(reason)
    return "; ".join(reasons)


def _combine_reason(*parts: str) -> str:
    reasons: list[str] = []
    for part in parts:
        text = str(part or "").strip()
        if text and text not in reasons:
            reasons.append(text)
    return "; ".join(reasons)


def _merge_quotes(primary: list[dict], fallback: list[dict]) -> list[dict]:
    fallback_by_code = {str(row.get("code")): row for row in fallback}
    merged: list[dict] = []
    for row in primary:
        if row.get("available"):
            merged.append(row)
            continue
        candidate = fallback_by_code.get(str(row.get("code")))
        merged.append(candidate if candidate and candidate.get("available") else row)
    return merged
