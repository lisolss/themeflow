from __future__ import annotations

import ipaddress
import json
import os
import socket
import time
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from themeflow.core.archive import atomic_write_json


SERVER_POOL_SCHEMA_VERSION = 1
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
FULL_PROBE_SYMBOLS: tuple[tuple[int, str], ...] = ((0, "000001"), (1, "600519"))
BOOTSTRAP_TDX_SERVERS: tuple[tuple[str, int], ...] = (
    ("139.9.43.104", 7709),
    ("139.9.50.246", 7709),
    ("114.28.173.133", 7709),
    ("103.251.85.94", 7709),
    ("139.9.43.31", 7709),
    ("139.9.90.169", 7709),
    ("114.28.173.134", 7709),
    ("114.28.173.135", 7709),
)


def default_server_pool_path() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "runtime" / "tdx_server_pool.json"


def default_server_history_path() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "runtime" / "tdx_server_health.jsonl"


def collect_candidates(
    *,
    prior: Iterable[object] | None = None,
    sources: Iterable[Iterable[object]] | None = None,
    bootstrap: Iterable[object] = BOOTSTRAP_TDX_SERVERS,
) -> list[tuple[str, int]]:
    result: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    for values in [prior or (), *(sources or ()), bootstrap]:
        for value in values:
            endpoint = _endpoint_from_value(value)
            if endpoint is None or endpoint in seen:
                continue
            seen.add(endpoint)
            result.append(endpoint)
    return result


def load_active_servers(path: Path | str | None, *, max_age_days: int | None = 7) -> list[tuple[str, int]]:
    state = load_server_pool_state(path)
    if not state:
        return []
    if max_age_days is not None:
        generated_at = _state_timestamp(state)
        if generated_at and generated_at < datetime.now(timezone.utc) - timedelta(days=max(0, int(max_age_days))):
            return []
    return _active_endpoints_from_state(state)


def load_server_pool_state(path: Path | str | None) -> dict[str, Any]:
    if path is None:
        return {}
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def probe_server(
    endpoint: tuple[str, int],
    *,
    mode: Literal["full", "active"],
    api_factory: Callable[[], Any] | None = None,
    timeout_seconds: float = 2.0,
) -> dict[str, Any]:
    normalized = _endpoint_from_value(endpoint)
    if normalized is None:
        return _probe_result("", 0, mode=mode, error="invalid_endpoint")
    ip, port = normalized
    started = time.perf_counter()
    api: Any = None
    connected = False
    stage = "connect"
    try:
        api = (api_factory or _default_api_factory)()
        connected = bool(api.connect(ip, port, time_out=float(timeout_seconds)))
        if not connected:
            return _probe_result(ip, port, mode=mode, error="connect_false", started=started)
        stage = "quotes"
        quotes = _rows(api.get_security_quotes(list(FULL_PROBE_SYMBOLS)))
        quote_error = _validate_probe_quotes(quotes)
        if quote_error:
            return _probe_result(ip, port, mode=mode, error=quote_error, quote_ok=False, started=started)
        if mode == "active":
            return _probe_result(ip, port, mode=mode, healthy=True, quote_ok=True, bars_ok=None, started=started)
        stage = "bars"
        bars = _rows(api.get_security_bars(4, 0, "000001", 0, 1))
        if not bars:
            return _probe_result(ip, port, mode=mode, error="empty_bars", quote_ok=True, bars_ok=False, started=started)
        return _probe_result(ip, port, mode=mode, healthy=True, quote_ok=True, bars_ok=True, started=started)
    except (TimeoutError, socket.timeout):
        return _probe_result(ip, port, mode=mode, error=f"{stage}_timeout", started=started)
    except Exception as exc:  # noqa: BLE001
        return _probe_result(ip, port, mode=mode, error=_classify_exception(exc, stage), started=started)
    finally:
        if connected and api is not None:
            try:
                api.disconnect()
            except Exception:  # noqa: BLE001
                pass


def refresh_server_pool(
    *,
    mode: Literal["auto", "full", "active"],
    state_path: Path | str | None = None,
    history_path: Path | str | None = None,
    candidates: Iterable[tuple[str, int]] | None = None,
    active_limit: int = 8,
    max_workers: int | None = None,
    timeout_seconds: float = 2.0,
    probe: Callable[[tuple[str, int], str], dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    target = Path(state_path) if state_path is not None else default_server_pool_path()
    history = Path(history_path) if history_path is not None else default_server_history_path()
    timestamp = _as_utc(now or datetime.now(timezone.utc))
    previous = load_server_pool_state(target)
    lock_path = target.with_suffix(target.suffix + ".lock")
    if not _acquire_lock(lock_path):
        return {
            "status": "already_running",
            "mode": mode,
            "state_path": str(target),
            "history_path": str(history),
            "active_count": len(_active_endpoints_from_state(previous)),
        }
    try:
        effective_mode = _resolve_mode(mode, previous, timestamp)
        source_errors: list[str] = []
        if effective_mode == "active":
            endpoints = _active_endpoints_from_state(previous)
            if not endpoints:
                effective_mode = "full"
        if effective_mode == "full":
            if candidates is None:
                sources, source_errors = _default_candidate_sources()
                endpoints = collect_candidates(
                    prior=_active_endpoints_from_state(previous),
                    sources=sources,
                    bootstrap=BOOTSTRAP_TDX_SERVERS,
                )
            else:
                endpoints = collect_candidates(prior=(), sources=[candidates], bootstrap=())
        if not endpoints:
            return _publish_attempt(
                history,
                {
                    "status": "failed",
                    "mode": effective_mode,
                    "candidate_count": 0,
                    "healthy_count": 0,
                    "active_count": len(_active_endpoints_from_state(previous)),
                    "state_path": str(target),
                    "history_path": str(history),
                    "generated_at": timestamp.isoformat(),
                    "errors": {"no_candidates": 1},
                },
            )

        worker_count = max_workers if max_workers and max_workers > 0 else (16 if effective_mode == "full" else 8)
        started = time.perf_counter()
        probe_fn = probe or (lambda endpoint, selected_mode: probe_server(endpoint, mode=selected_mode, timeout_seconds=timeout_seconds))
        rows: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=max(1, min(int(worker_count), len(endpoints)))) as executor:
            futures = {executor.submit(probe_fn, endpoint, effective_mode): endpoint for endpoint in endpoints}
            for future in as_completed(futures):
                endpoint = futures[future]
                try:
                    row = future.result()
                except Exception as exc:  # noqa: BLE001
                    row = _probe_result(endpoint[0], endpoint[1], mode=effective_mode, error=_classify_exception(exc, "probe"))
                rows.append(_normalize_probe_row(row, endpoint, effective_mode, timestamp))
        duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
        previous_by_endpoint = _previous_rows_by_endpoint(previous)
        merged = [_merge_probe_counters(row, previous_by_endpoint.get((row["ip"], row["port"]), {})) for row in rows]
        healthy = [row for row in merged if row["healthy"]]
        healthy.sort(key=lambda row: (-int(row["consecutive_successes"]), int(row["consecutive_failures"]), float(row["latency_ms"]), row["ip"], int(row["port"])))
        selected = [_with_role(row, index) for index, row in enumerate(healthy[: max(1, int(active_limit))])]
        errors = Counter(str(row.get("error") or "unknown") for row in merged if not row["healthy"])
        if not selected:
            return _publish_attempt(
                history,
                {
                    "status": "failed",
                    "mode": effective_mode,
                    "candidate_count": len(endpoints),
                    "healthy_count": 0,
                    "active_count": len(_active_endpoints_from_state(previous)),
                    "state_path": str(target),
                    "history_path": str(history),
                    "generated_at": timestamp.isoformat(),
                    "duration_ms": duration_ms,
                    "errors": dict(errors),
                    "source_errors": source_errors,
                },
            )

        status = "ready" if len(selected) >= 3 else "degraded"
        new_state = {
            "schema_version": SERVER_POOL_SCHEMA_VERSION,
            "status": status,
            "generated_at": timestamp.isoformat(),
            "last_attempt_at": timestamp.isoformat(),
            "last_full_scan_at": timestamp.isoformat() if effective_mode == "full" else str(previous.get("last_full_scan_at") or ""),
            "scan_mode": effective_mode,
            "candidate_count": len(endpoints),
            "healthy_count": len(healthy),
            "active_limit": max(1, int(active_limit)),
            "active_servers": selected,
            "scan_summary": {"duration_ms": duration_ms, "errors": dict(errors)},
            "source_errors": source_errors,
        }
        atomic_write_json(target, new_state)
        return _publish_attempt(
            history,
            {
                "status": status,
                "mode": effective_mode,
                "candidate_count": len(endpoints),
                "healthy_count": len(healthy),
                "active_count": len(selected),
                "state_path": str(target),
                "history_path": str(history),
                "generated_at": timestamp.isoformat(),
                "duration_ms": duration_ms,
                "errors": dict(errors),
                "selected_servers": [(row["ip"], row["port"]) for row in selected],
                "source_errors": source_errors,
            },
        )
    finally:
        _release_lock(lock_path)


def _default_api_factory() -> Any:
    from pytdx.hq import TdxHq_API  # type: ignore

    try:
        return TdxHq_API(heartbeat=False, raise_exception=False)
    except TypeError:
        return TdxHq_API(heartbeat=False)


def _default_candidate_sources() -> tuple[list[list[tuple[str, int]]], list[str]]:
    sources: list[list[tuple[str, int]]] = []
    errors: list[str] = []
    try:
        from mootdx.consts import HQ_HOSTS  # type: ignore

        sources.append(_hosts_to_endpoints(HQ_HOSTS))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"mootdx_hosts={type(exc).__name__}")
    try:
        from tdxpy.constants import hq_hosts  # type: ignore

        sources.append(_hosts_to_endpoints(hq_hosts))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"tdxpy_hosts={type(exc).__name__}")
    try:
        from themeflow.market.tdx_live import DEFAULT_TDX_SERVERS

        sources.append(list(DEFAULT_TDX_SERVERS))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"themeflow_defaults={type(exc).__name__}")
    return sources, errors


def _hosts_to_endpoints(hosts: Iterable[object]) -> list[tuple[str, int]]:
    endpoints: list[tuple[str, int]] = []
    for host in hosts:
        if isinstance(host, (tuple, list)) and len(host) >= 3:
            endpoint = _endpoint_from_value((host[1], host[2]))
        else:
            endpoint = _endpoint_from_value(host)
        if endpoint is not None:
            endpoints.append(endpoint)
    return endpoints


def _endpoint_from_value(value: object) -> tuple[str, int] | None:
    if isinstance(value, dict):
        ip = value.get("ip") or value.get("addr")
        port = value.get("port")
    elif isinstance(value, (tuple, list)) and len(value) >= 2:
        ip, port = value[0], value[1]
    else:
        return None
    try:
        address = str(ip).strip()
        try:
            ipaddress.ip_address(address)
        except ValueError:
            address = socket.gethostbyname(address)
            ipaddress.ip_address(address)
        integer_port = int(port)
    except (TypeError, ValueError, OSError):
        return None
    if not 1 <= integer_port <= 65535:
        return None
    return address, integer_port


def _active_endpoints_from_state(state: dict[str, Any]) -> list[tuple[str, int]]:
    raw = state.get("active_servers")
    if not isinstance(raw, list):
        return []
    endpoints: list[tuple[str, int]] = []
    for row in raw:
        if not isinstance(row, dict) or row.get("quote_ok") is not True:
            continue
        endpoint = _endpoint_from_value(row)
        if endpoint is not None:
            endpoints.append(endpoint)
    return endpoints


def _state_timestamp(state: dict[str, Any]) -> datetime | None:
    for key in ("generated_at", "last_full_scan_at"):
        value = _parse_datetime(state.get(key))
        if value is not None:
            return value
    return None


def _parse_datetime(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _rows(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if hasattr(value, "to_dict"):
        try:
            records = value.to_dict("records")
        except TypeError:
            records = value.to_dict()
        if isinstance(records, list):
            return [dict(row) for row in records if isinstance(row, dict)]
        if isinstance(records, dict):
            return [dict(records)]
    if isinstance(value, dict):
        return [dict(value)]
    try:
        return [dict(row) for row in value]
    except (TypeError, ValueError):
        return []


def _is_pre_open_window(now: datetime | None = None) -> bool:
    current = (now or datetime.now(timezone.utc).astimezone()).time()
    return (9, 0) <= (current.hour, current.minute) <= (9, 30)


def _validate_probe_quotes(rows: list[dict[str, Any]], *, now: datetime | None = None) -> str:
    by_code = {str(row.get("code") or ""): row for row in rows}
    expected = {code for _, code in FULL_PROBE_SYMBOLS}
    if not expected.issubset(by_code):
        return "empty_quotes" if not rows else "partial_quotes"
    pre_open = _is_pre_open_window(now)
    for code in expected:
        row = by_code[code]
        try:
            last_close = float(row.get("last_close") or 0)
            price = float(row.get("price") or 0)
            bid1 = float(row.get("bid1") or 0)
            ask1 = float(row.get("ask1") or 0)
            if last_close <= 0:
                return "invalid_quote_values"
            if price <= 0 and bid1 <= 0 and ask1 <= 0 and not pre_open:
                return "invalid_quote_values"
        except (TypeError, ValueError):
            return "invalid_quote_values"
    return ""


def _probe_result(
    ip: str,
    port: int,
    *,
    mode: str,
    healthy: bool = False,
    quote_ok: bool = False,
    bars_ok: bool | None = None,
    error: str = "",
    started: float | None = None,
) -> dict[str, Any]:
    return {
        "ip": ip,
        "port": port,
        "healthy": healthy,
        "quote_ok": quote_ok,
        "bars_ok": bars_ok,
        "error": error,
        "latency_ms": round((time.perf_counter() - started) * 1000.0, 3) if started is not None else 0.0,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
    }


def _classify_exception(exc: Exception, stage: str) -> str:
    name = type(exc).__name__.lower()
    if "responseheader" in name or "parser" in name or "protocol" in name:
        return "protocol_error"
    if "timeout" in name:
        return f"{stage}_timeout"
    return f"{stage}_error"


def _resolve_mode(mode: str, state: dict[str, Any], now: datetime) -> Literal["full", "active"]:
    if mode == "full":
        return "full"
    if mode == "active":
        return "active" if _active_endpoints_from_state(state) else "full"
    last_full = _parse_datetime(state.get("last_full_scan_at"))
    same_shanghai_day = bool(last_full and last_full.astimezone(SHANGHAI_TZ).date() == now.astimezone(SHANGHAI_TZ).date())
    return "active" if same_shanghai_day and _active_endpoints_from_state(state) else "full"


def _normalize_probe_row(row: object, endpoint: tuple[str, int], mode: str, timestamp: datetime) -> dict[str, Any]:
    value = dict(row) if isinstance(row, dict) else {}
    ip, port = endpoint
    normalized = _endpoint_from_value((value.get("ip", ip), value.get("port", port))) or endpoint
    healthy = bool(value.get("healthy"))
    return {
        "ip": normalized[0],
        "port": normalized[1],
        "healthy": healthy,
        "quote_ok": bool(value.get("quote_ok", healthy)),
        "bars_ok": value.get("bars_ok", True if healthy and mode == "full" else None),
        "error": str(value.get("error") or ""),
        "latency_ms": _positive_float(value.get("latency_ms")),
        "checked_at": str(value.get("checked_at") or timestamp.isoformat()),
        "mode": mode,
    }


def _previous_rows_by_endpoint(state: dict[str, Any]) -> dict[tuple[str, int], dict[str, Any]]:
    rows = state.get("active_servers")
    result: dict[tuple[str, int], dict[str, Any]] = {}
    if not isinstance(rows, list):
        return result
    for row in rows:
        if not isinstance(row, dict):
            continue
        endpoint = _endpoint_from_value(row)
        if endpoint is not None:
            result[endpoint] = row
    return result


def _merge_probe_counters(row: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]:
    merged = dict(row)
    previous_successes = _nonnegative_int(previous.get("consecutive_successes"))
    previous_failures = _nonnegative_int(previous.get("consecutive_failures"))
    if merged["healthy"]:
        merged["consecutive_successes"] = previous_successes + 1
        merged["consecutive_failures"] = 0
    else:
        merged["consecutive_successes"] = 0
        merged["consecutive_failures"] = previous_failures + 1
    return merged


def _with_role(row: dict[str, Any], index: int) -> dict[str, Any]:
    role = "primary" if index == 0 else "hot_standby" if index < 3 else "reserve"
    selected = dict(row)
    selected["role"] = role
    selected["quote_ok"] = True
    return selected


def _positive_float(value: object) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return 0.0
    return parsed if parsed >= 0 else 0.0


def _nonnegative_int(value: object) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _publish_attempt(history_path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    history_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with history_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        payload = {**payload, "history_write_error": True}
    return payload


def _acquire_lock(path: Path, *, stale_seconds: float = 600.0) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            age = time.time() - path.stat().st_mtime
            if age > stale_seconds:
                path.unlink(missing_ok=True)
                return _acquire_lock(path, stale_seconds=stale_seconds)
        except OSError:
            pass
        return False
    try:
        os.write(descriptor, str(os.getpid()).encode("ascii", errors="ignore"))
    finally:
        os.close(descriptor)
    return True


def _release_lock(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
