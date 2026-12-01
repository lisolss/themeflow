"""ThemeFlow Cycle V4 P2 tests: futures -> E1 events (roll-gap capping, weekly dedup, sign), monthly endorsement lag (PIT)."""
from __future__ import annotations

import csv
import json
import math
from datetime import date, timedelta
from pathlib import Path

from themeflow.cycle.hf_indicators import HFIndicators, _parse_period


def _bdays(n: int, start: date = date(2025, 1, 2)) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _write_fut(root: Path, sym: str, closes: list[float], days: list[str]) -> None:
    fp = root / "data" / "cycle" / "hf" / "futures" / f"{sym}.csv"
    fp.parent.mkdir(parents=True, exist_ok=True)
    with fp.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "close", "volume", "hold"])
        for d, c in zip(days, closes):
            w.writerow([d, c, 1, 1])


def _cfg(**kw) -> dict:
    base = {
        "futures": [{"id": "LH0", "name": "生猪", "tracks": {"猪肉": 1, "饲料": -1}}],
        "event": {"vol_window": 120, "min_vol_obs": 60, "ret_window": 20, "z_on": 1.0, "z_strong": 2.0, "cap_sigma": 3.0},
        "endorse": [],
    }
    base.update(kw)
    return base


def _noise(n: int, amp: float = 0.01) -> list[float]:
    # deterministic zero-drift wiggle
    return [amp * math.sin(i * 1.7) for i in range(n)]


def test_roll_gap_is_not_a_breakout(tmp_path: Path) -> None:
    days = _bdays(260)
    rets = _noise(260)
    rets[200] = 0.12  # one-day stitched-contract roll jump, otherwise flat
    px, c = [], 100.0
    for r in rets:
        c *= math.exp(r)
        px.append(c)
    _write_fut(tmp_path, "LH0", px, days)
    ev = HFIndicators(tmp_path, cfg=_cfg()).futures_events("LH0", "生猪")
    assert not [e for e in ev if days[200] <= e["day"] <= days[215]]


def test_sustained_rally_fires_once_per_week_and_respects_sign(tmp_path: Path) -> None:
    days = _bdays(260)
    rets = _noise(260)
    for i in range(200, 240):
        rets[i] += 0.012  # steady 40-day rally
    px, c = [], 100.0
    for r in rets:
        c *= math.exp(r)
        px.append(c)
    _write_fut(tmp_path, "LH0", px, days)
    hf = HFIndicators(tmp_path, cfg=_cfg())
    ev = hf.futures_events("LH0", "生猪")
    ups = [e for e in ev if e["move"] == "up" and e["day"] >= days[200]]
    assert ups, "rally should fire"
    weeks = [date.fromisoformat(e["day"]).isocalendar()[:2] for e in ups]
    assert len(weeks) == len(set(weeks))  # at most one per ISO week
    assert all(e["day"] > days[200] for e in ups)  # never before the move (PIT)
    assert {i["direction"] for i in hf.items_for_track("猪肉") if i["day"] >= days[200]} == {"bull"}
    assert {i["direction"] for i in hf.items_for_track("饲料") if i["day"] >= days[200]} == {"bear"}
    assert hf.items_for_track("白酒") == []


def test_monthly_endorsement_visible_only_after_lag(tmp_path: Path) -> None:
    fp = tmp_path / "data" / "cycle" / "hf" / "macro" / "hog_capacity.csv"
    fp.parent.mkdir(parents=True, exist_ok=True)
    with fp.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["period", "value"])
        for per, v in [("2026-06", 4100), ("2026-07", 4080), ("2026-08", 4060), ("2026-09", 4040), ("2026-10", 3990)]:
            w.writerow([per, v])
    cfg = _cfg(futures=[], endorse=[{
        "id": "hog_capacity", "name": "能繁母猪存栏", "lag_days": 25, "rule": "change_3p",
        "threshold": 0.01, "tracks": {"猪肉": -1},
    }])
    hf = HFIndicators(tmp_path, cfg=cfg)
    before = hf.endorsement("猪肉", "2026-11-24")   # Oct data visible from 2026-11-25
    after = hf.endorsement("猪肉", "2026-11-25")
    assert before["detail"][0]["period"] == "2026-09"
    assert after["detail"][0]["period"] == "2026-10"
    assert after["up"] and "能繁母猪存栏" in after["up"][0]       # -2.2% vs 3 periods ago = supply clearing
    assert hf.endorsement("白酒", "2026-11-25") == {"up": [], "down": [], "detail": []}


def test_level_rule_and_period_parsing(tmp_path: Path) -> None:
    fp = tmp_path / "data" / "cycle" / "hf" / "macro" / "electricity.csv"
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text("period,value\n2026-09,6.2\n2026-10,1.5\n", encoding="utf-8")
    cfg = _cfg(futures=[], endorse=[{
        "id": "electricity", "name": "全社会用电量同比", "lag_days": 20, "rule": "level",
        "up": 5.0, "down": 2.0, "tracks": {"电力": 1},
    }])
    hf = HFIndicators(tmp_path, cfg=cfg)
    assert hf.endorsement("电力", "2026-11-01")["up"]           # Sep 6.2% visible
    assert hf.endorsement("电力", "2026-11-20")["down"]         # Oct 1.5% visible from 11-20
    assert _parse_period("2026.10") == "2026-10"
    assert _parse_period("2026年3月份") == "2026-03"
    assert _parse_period("202611") == "2026-11"
    assert _parse_period("abc") is None


def test_missing_files_are_harmless(tmp_path: Path) -> None:
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "cycle_indicators.json").write_text(json.dumps(_cfg()), encoding="utf-8")
    hf = HFIndicators(tmp_path)
    assert hf.items_for_track("猪肉") == []
    assert hf.endorsement("猪肉", "2026-11-26")["detail"] == []


def test_d9_next_year_announcement_date_falls_back_to_statutory() -> None:
    from themeflow.cycle.f10_gauge import _norm_ann_date

    assert _norm_ann_date("20190426", 2019, "Q1") == "2019-04-26"      # normal filing kept
    assert _norm_ann_date("2019-05-20", 2019, "Q1") == "2019-05-20"    # late filing within 30d kept
    assert _norm_ann_date("20200425", 2019, "Q1") == "2019-05-01"      # next-year comparative date -> statutory
    assert _norm_ann_date("20200829", 2019, "Q2") == "2019-09-01"
    assert _norm_ann_date("", 2019, "annual") == "2020-05-01"
