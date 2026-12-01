"""ThemeFlow Cycle V4 P2: industry high-frequency indicators.

- Futures main-continuous closes (akshare futures_zh_daily_sina) -> E1 events, source family "hf_data", lag 0.
  Sina "XX0" series are raw stitched contracts, so roll days jump. Daily log returns are capped at
  +-cap_sigma * trailing sigma before summing, which keeps roll gaps from looking like breakouts.
  An event fires when the 20-day capped return reaches z_on sigma; at most one per ISO week per
  direction, so a sustained move yields one event per week (keywords carry the week).
- Monthly industry data (sow inventory, power consumption) -> B-layer endorsement only, visible only
  after month end + lag_days (PIT).
Network access only happens in sync_hf_indicators(); everything else reads cached CSVs.
"""
from __future__ import annotations

import csv
import json
import math
import re
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import Any

DEFAULT_EVENT = {"vol_window": 120, "min_vol_obs": 60, "ret_window": 20, "z_on": 1.0, "z_strong": 2.0, "cap_sigma": 3.0}


def load_indicator_config(project_root: Path | str) -> dict[str, Any]:
    fp = Path(project_root) / "configs" / "cycle_indicators.json"
    if not fp.exists():
        return {"futures": [], "endorse": [], "event": dict(DEFAULT_EVENT)}
    try:
        cfg = json.loads(fp.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"futures": [], "endorse": [], "event": dict(DEFAULT_EVENT)}
    cfg.setdefault("futures", [])
    cfg.setdefault("endorse", [])
    cfg["event"] = {**DEFAULT_EVENT, **(cfg.get("event") or {})}
    return cfg


def hf_dir(project_root: Path | str) -> Path:
    return Path(project_root) / "data" / "cycle" / "hf"


# ----------------------------------------------------------------- sync (network)
def _write_rows(fp: Path, header: list[str], rows: dict[str, list[Any]]) -> None:
    fp.parent.mkdir(parents=True, exist_ok=True)
    tmp = fp.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for k in sorted(rows):
            w.writerow(rows[k])
    tmp.replace(fp)


def _read_keyed(fp: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if not fp.exists():
        return out
    try:
        with fp.open("r", encoding="utf-8-sig", newline="") as fh:
            rd = csv.reader(fh)
            next(rd, None)
            for row in rd:
                if row:
                    out[row[0]] = row
    except OSError:
        pass
    return out


def _call_with_timeout(fn, timeout_s: float):
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["v"] = fn()
        except Exception as exc:  # noqa: BLE001 - network/source errors are reported, never fatal
            box["e"] = exc

    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(timeout_s)
    if th.is_alive():
        raise TimeoutError(f"timeout after {timeout_s:.0f}s")
    if "e" in box:
        raise box["e"]
    return box.get("v")


def sync_hf_indicators(project_root: Path | str, *, timeout_s: float = 40.0) -> dict[str, Any]:
    """Fetch configured series via akshare and merge into data/cycle/hf/*.csv. Never raises."""
    cfg = load_indicator_config(project_root)
    root = hf_dir(project_root)
    summary: dict[str, Any] = {"ok": [], "errors": {}}
    try:
        import akshare as ak  # noqa: PLC0415 - optional dependency, only needed for sync
    except Exception as exc:  # noqa: BLE001
        summary["errors"]["akshare"] = repr(exc)
        return summary
    for fut in cfg.get("futures") or []:
        sym = str(fut.get("id") or "")
        if not sym:
            continue
        try:
            df = _call_with_timeout(lambda s=sym: ak.futures_zh_daily_sina(symbol=s), timeout_s)
            fp = root / "futures" / f"{sym}.csv"
            rows = _read_keyed(fp)
            for rec in df.to_dict("records"):
                d = str(rec.get("date"))[:10]
                c = rec.get("close")
                if len(d) == 10 and c is not None and c == c:
                    rows[d] = [d, float(c), rec.get("volume"), rec.get("hold")]
            _write_rows(fp, ["date", "close", "volume", "hold"], rows)
            summary["ok"].append(sym)
        except Exception as exc:  # noqa: BLE001
            summary["errors"][sym] = repr(exc)[:200]
    for ind in cfg.get("endorse") or []:
        iid = str(ind.get("id") or "")
        src = str(ind.get("source") or "")
        fn = getattr(ak, src, None)
        if not iid or fn is None:
            summary["errors"][iid or src] = "source function not found"
            continue
        try:
            arg = ind.get("source_arg")
            df = _call_with_timeout((lambda f=fn, a=arg: f(symbol=a)) if arg else (lambda f=fn: f()), timeout_s)
            pcol, fcol = str(ind.get("period_col")), str(ind.get("field"))
            fp = root / "macro" / f"{iid}.csv"
            rows = _read_keyed(fp)
            for rec in df.to_dict("records"):
                per = _parse_period(rec.get(pcol))
                val = rec.get(fcol)
                try:
                    val = float(val)
                except (TypeError, ValueError):
                    continue
                if per and val == val:
                    rows[per] = [per, val]
            _write_rows(fp, ["period", "value"], rows)
            summary["ok"].append(iid)
        except Exception as exc:  # noqa: BLE001
            summary["errors"][iid] = repr(exc)[:200]
    return summary


def _parse_period(raw: Any) -> str | None:
    m = re.search(r"(\d{4})\D*(\d{1,2})", str(raw or ""))
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    if not (1990 <= y <= 2100 and 1 <= mo <= 12):
        return None
    return f"{y:04d}-{mo:02d}"


def _period_end(per: str) -> date:
    y, m = int(per[:4]), int(per[5:7])
    nxt = date(y + (m // 12), m % 12 + 1, 1)
    return nxt - timedelta(days=1)


# --------------------------------------------------------------- read (offline)
class HFIndicators:
    """Offline reader: futures -> E1 items per track; monthly data -> B-layer endorsement."""

    def __init__(self, project_root: Path | str, cfg: dict[str, Any] | None = None) -> None:
        self.root = hf_dir(project_root)
        self.cfg = cfg or load_indicator_config(project_root)
        self.ev = {**DEFAULT_EVENT, **(self.cfg.get("event") or {})}
        self._fut_events: dict[str, list[dict[str, Any]]] = {}
        self._macro: dict[str, list[tuple[str, str, float]]] = {}
        self.loaded: dict[str, str] = {}

    def _series(self, sym: str) -> list[tuple[str, float]]:
        fp = self.root / "futures" / f"{sym}.csv"
        rows: list[tuple[str, float]] = []
        for d, row in sorted(_read_keyed(fp).items()):
            try:
                c = float(row[1])
            except (IndexError, ValueError):
                continue
            if c > 0:
                rows.append((d, c))
        if rows:
            self.loaded[sym] = rows[-1][0]
        return rows

    def futures_events(self, sym: str, name: str) -> list[dict[str, Any]]:
        if sym in self._fut_events:
            return self._fut_events[sym]
        ser = self._series(sym)
        ev = self.ev
        vw, mo, rw = int(ev["vol_window"]), int(ev["min_vol_obs"]), int(ev["ret_window"])
        z_on, z_st, cap = float(ev["z_on"]), float(ev["z_strong"]), float(ev["cap_sigma"])
        rets = [math.log(ser[i][1] / ser[i - 1][1]) for i in range(1, len(ser))]
        out: list[dict[str, Any]] = []
        capped: list[float] = []
        fired: set[tuple[str, str]] = set()
        for i, r in enumerate(rets):
            hist = rets[max(0, i - vw):i]  # strictly before day i
            if len(hist) < mo:
                capped.append(r)
                continue
            mu = sum(hist) / len(hist)
            sd = math.sqrt(sum((x - mu) ** 2 for x in hist) / (len(hist) - 1)) or 1e-9
            capped.append(max(-cap * sd, min(cap * sd, r)))
            if len(capped) < rw:
                continue
            r20 = sum(capped[-rw:])
            z = r20 / (sd * math.sqrt(rw))
            if abs(z) < z_on:
                continue
            day = ser[i + 1][0]
            dirn = "up" if z > 0 else "down"
            iso = date.fromisoformat(day).isocalendar()
            wk = f"{iso[0]}-W{iso[1]:02d}"
            if (wk, dirn) in fired:
                continue
            fired.add((wk, dirn))
            out.append({
                "day": day, "move": dirn, "z": round(z, 2), "ret20": round(math.expm1(r20), 4),
                "importance": 3 if abs(z) >= z_st else 2, "keywords": [f"hf:{sym}:{dirn}:{wk}"],
                "summary": f"{name}期货20日{math.expm1(r20)*100:+.1f}%（{z:+.1f}σ），价格{'上行' if dirn == 'up' else '下行'}",
            })
        self._fut_events[sym] = out
        return out

    def items_for_track(self, track_name: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for fut in self.cfg.get("futures") or []:
            sign = (fut.get("tracks") or {}).get(track_name)
            if not sign:
                continue
            for e in self.futures_events(str(fut["id"]), str(fut.get("name") or fut["id"])):
                good = (e["move"] == "up") == (int(sign) > 0)
                items.append({**e, "direction": "bull" if good else "bear", "indicator": fut["id"]})
        items.sort(key=lambda x: x["day"])
        return items

    def _macro_rows(self, iid: str) -> list[tuple[str, str, float]]:
        if iid in self._macro:
            return self._macro[iid]
        rows: list[tuple[str, str, float]] = []
        for per, row in sorted(_read_keyed(self.root / "macro" / f"{iid}.csv").items()):
            try:
                rows.append((per, "", float(row[1])))
            except (IndexError, ValueError):
                continue
        self._macro[iid] = rows
        if rows:
            self.loaded[iid] = rows[-1][0]
        return rows

    def endorsement(self, track_name: str, as_of: str) -> dict[str, Any]:
        up: list[str] = []
        down: list[str] = []
        detail: list[dict[str, Any]] = []
        d0 = date.fromisoformat(as_of)
        for ind in self.cfg.get("endorse") or []:
            sign = (ind.get("tracks") or {}).get(track_name)
            if not sign:
                continue
            lag = int(ind.get("lag_days") or 0)
            vis = [r for r in self._macro_rows(str(ind["id"])) if _period_end(r[0]) + timedelta(days=lag) <= d0]
            if not vis:
                continue
            name = str(ind.get("name") or ind["id"])
            per, _, val = vis[-1]
            stale_days = int(ind.get("stale_days") or 120)
            if (d0 - (_period_end(per) + timedelta(days=lag))).days > stale_days:
                detail.append({"id": ind["id"], "period": per, "value": val, "stale": True})
                continue
            if ind.get("rule") == "change_3p":
                if len(vis) < 4 or vis[-4][2] == 0:
                    continue
                chg = val / vis[-4][2] - 1.0
                sig = chg * int(sign)
                txt = f"{name}{per}较3期前{chg*100:+.1f}%"
                if sig >= float(ind.get("threshold") or 0.01):
                    up.append(txt)
                elif sig <= -float(ind.get("threshold") or 0.01):
                    down.append(txt)
                detail.append({"id": ind["id"], "period": per, "value": val, "change_3p": round(chg, 4)})
            else:
                txt = f"{name}{per} {val:+.1f}%"
                hi, lo = float(ind.get("up", 0)), float(ind.get("down", 0))
                if (int(sign) > 0 and val >= hi) or (int(sign) < 0 and val <= lo):
                    up.append(txt)
                elif (int(sign) > 0 and val <= lo) or (int(sign) < 0 and val >= hi):
                    down.append(txt)
                detail.append({"id": ind["id"], "period": per, "value": val})
        return {"up": up, "down": down, "detail": detail}
