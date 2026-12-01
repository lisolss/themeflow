from __future__ import annotations

import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from themeflow.market.tdx_server_pool import default_server_pool_path, load_active_servers
from themeflow.cycle.models import TrackDefinition

_SUPPLEMENT_HEADER = ("date", "open", "high", "low", "close", "vol", "amount", "grow")
_DEFAULT_TDX_SERVERS: tuple[tuple[str, int], ...] = (
    ("139.9.43.104", 7709),
    ("139.9.50.246", 7709),
    ("114.28.173.133", 7709),
    ("103.251.85.94", 7709),
    ("139.9.43.31", 7709),
    ("139.9.90.169", 7709),
)


def _latest_date_in_market_d(path: Path) -> str:
    if not path.exists():
        return ""
    try:
        with path.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 512))
            lines = [ln.strip() for ln in fh.read().decode("utf-8", "ignore").splitlines() if ln.strip()]
        if not lines:
            return ""
        last = lines[-1]
        if last.startswith("datetime,") or last.startswith("date,"):
            return ""
        return last.split(",")[0][:10]
    except OSError:
        return ""


def find_codes_needing_supplement(
    tracks: dict[str, TrackDefinition],
    *,
    market_root: Path | str,
    supplement_dir: Path | str,
    target_date: str,
) -> list[str]:
    """Identify codes missing from market/d or stale (notably 688* STAR Market stocks)."""
    m_dir = Path(market_root) / "d"
    s_dir = Path(supplement_dir)
    all_codes = sorted({c for t in tracks.values() for c in t.codes})
    missing: list[str] = []
    for code in all_codes:
        # pytdx.hq.TdxHq_API only serves SH (6*) and SZ (0*/3*) equities; skip BSE (4*/8*/92*) tickers
        # to avoid guaranteed false failures on every post_market sync-bars run.
        if code.startswith(("4", "8", "92")):
            continue
        m_latest = _latest_date_in_market_d(m_dir / f"{code}.csv")
        if m_latest >= target_date and target_date:
            continue
        # Only supplement if absent in market/d, or if 688/689 STAR Market stock is stale
        s_latest = _latest_date_in_market_d(s_dir / f"{code}.csv")
        if not m_latest or code.startswith(("688", "689")):
            if not s_latest or (target_date and s_latest < target_date):
                missing.append(code)
    return missing


def _market_flag(code: str) -> int:
    return 1 if code.startswith(("5", "6")) else 0


def _read_existing_supplement(path: Path) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return rows
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                d = str(row.get("date") or "")[:10]
                if len(d) != 10:
                    continue
                try:
                    rows[d] = {
                        "date": d,
                        "open": float(row.get("open") or 0),
                        "high": float(row.get("high") or 0),
                        "low": float(row.get("low") or 0),
                        "close": float(row.get("close") or 0),
                        "vol": float(row.get("vol") or 0),
                        "amount": float(row.get("amount") or 0),
                    }
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def _write_supplement_csv(path: Path, rows_by_date: dict[str, dict[str, Any]]) -> None:
    ordered = [rows_by_date[d] for d in sorted(rows_by_date)]
    if not ordered:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(_SUPPLEMENT_HEADER)
        prev_close: float | None = None
        for row in ordered:
            cl = float(row["close"])
            grow = ((cl / prev_close) - 1.0) if (prev_close and prev_close > 0 and cl > 0) else 0.0
            if abs(grow) > 0.31:
                grow = 0.0
            writer.writerow([
                row["date"],
                round(float(row["open"]), 4),
                round(float(row["high"]), 4),
                round(float(row["low"]), 4),
                round(cl, 4),
                round(float(row["vol"]), 2),
                round(float(row["amount"]), 2),
                round(grow, 6),
            ])
            if cl > 0:
                prev_close = cl
    tmp.replace(path)


def sync_supplement_bars(
    tracks: dict[str, TrackDefinition],
    *,
    project_root: Path | str,
    market_root: Path | str,
    target_date: str,
    allow_network: bool = True,
    max_workers: int = 6,
    timeout_seconds: float = 3.0,
) -> dict[str, Any]:
    """Fetch missing daily bars (e.g. 688 STAR Market) into private themeflow cache."""
    proj = Path(project_root)
    supplement_dir = proj / "data" / "cycle" / "supplement_bars"
    supplement_dir.mkdir(parents=True, exist_ok=True)
    needed = find_codes_needing_supplement(
        tracks,
        market_root=market_root,
        supplement_dir=supplement_dir,
        target_date=target_date,
    )
    if not needed or not allow_network:
        return {
            "status": "skipped" if not allow_network else "up_to_date",
            "needed_count": len(needed),
            "updated_count": 0,
            "failed_count": 0,
            "supplement_dir": str(supplement_dir),
        }

    try:
        from pytdx.hq import TdxHq_API  # type: ignore
    except Exception as exc:
        return {
            "status": "unavailable",
            "needed_count": len(needed),
            "updated_count": 0,
            "failed_count": len(needed),
            "error": f"pytdx import failed: {exc}",
        }

    pool_path = default_server_pool_path()
    servers = load_active_servers(pool_path) or list(_DEFAULT_TDX_SERVERS)
    if not servers:
        servers = list(_DEFAULT_TDX_SERVERS)

    # Probe first 3 healthy servers to verify connectivity
    working_servers: list[tuple[str, int]] = []
    for ip, port in servers[:6]:
        api = TdxHq_API()
        try:
            if api.connect(ip, int(port), time_out=timeout_seconds):
                bars = api.get_security_bars(9, 1, "688256", 0, 2)
                if bars:
                    working_servers.append((ip, int(port)))
        except Exception:
            pass
        finally:
            try:
                api.disconnect()
            except Exception:
                pass
        if len(working_servers) >= 3:
            break

    if not working_servers:
        return {
            "status": "no_healthy_tdx",
            "needed_count": len(needed),
            "updated_count": 0,
            "failed_count": len(needed),
        }

    workers = max(1, min(max_workers, len(working_servers) * 2))
    chunks: list[list[str]] = [[] for _ in range(workers)]
    for i, code in enumerate(needed):
        chunks[i % workers].append(code)

    def _worker(chunk: list[str], srv_idx: int) -> tuple[int, int]:
        if not chunk:
            return 0, 0
        ip, port = working_servers[srv_idx % len(working_servers)]
        api = TdxHq_API()
        ok_cnt, fail_cnt = 0, 0
        connected = False
        try:
            connected = bool(api.connect(ip, port, time_out=timeout_seconds))
            if not connected:
                # fallback server
                for alt_ip, alt_port in working_servers:
                    if (alt_ip, alt_port) != (ip, port):
                        connected = bool(api.connect(alt_ip, alt_port, time_out=timeout_seconds))
                        if connected:
                            break
            if not connected:
                return 0, len(chunk)
            for code in chunk:
                out_path = supplement_dir / f"{code}.csv"
                existing = _read_existing_supplement(out_path)
                count = 30 if len(existing) >= 200 else 360
                try:
                    raw_bars = api.get_security_bars(9, _market_flag(code), code, 0, count) or []
                    if not raw_bars:
                        fail_cnt += 1
                        continue
                    for b in raw_bars:
                        dt_raw = str(b.get("datetime") or "")[:10]
                        if len(dt_raw) != 10:
                            continue
                        cl = float(b.get("close") or 0)
                        if cl <= 0:
                            continue
                        existing[dt_raw] = {
                            "date": dt_raw,
                            "open": float(b.get("open") or cl),
                            "high": float(b.get("high") or cl),
                            "low": float(b.get("low") or cl),
                            "close": cl,
                            "vol": float(b.get("vol") or 0),
                            "amount": float(b.get("amount") or 0),
                        }
                    _write_supplement_csv(out_path, existing)
                    ok_cnt += 1
                except Exception:
                    fail_cnt += 1
        finally:
            if connected:
                try:
                    api.disconnect()
                except Exception:
                    pass
        return ok_cnt, fail_cnt

    total_ok, total_fail = 0, 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = [ex.submit(_worker, ch, idx) for idx, ch in enumerate(chunks)]
        for fut in futures:
            o, f = fut.result()
            total_ok += o
            total_fail += f

    return {
        "status": "ok" if total_ok > 0 else "failed",
        "needed_count": len(needed),
        "updated_count": total_ok,
        "failed_count": total_fail,
        "supplement_dir": str(supplement_dir),
        "synced_at": datetime.now().astimezone().isoformat(),
    }
