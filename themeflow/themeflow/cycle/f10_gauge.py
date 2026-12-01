from __future__ import annotations

import csv
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from themeflow.core.archive import atomic_write_json

_QUARTER_DIR_RE = re.compile(r"^(\d{4})_(Q[1-3]|annual)$")
FINANCIAL_TRACKS = frozenset({"银行", "保险", "证券", "多元金融"})
BIOTECH_TRACKS = frozenset({"创新药", "生物制药", "减肥药"})


def period_available_date(year: int, quarter: str) -> str:
    """Conservative statutory PIT availability date for A-share financial reports."""
    q = str(quarter or "").strip()
    if q == "Q1":
        return f"{year}-05-01"
    if q == "Q2":
        return f"{year}-09-01"
    if q == "Q3":
        return f"{year}-11-01"
    return f"{year + 1}-05-01"


def _report_end_date(year: int, quarter: str) -> str:
    q = str(quarter or "").strip()
    if q == "Q1":
        return f"{year}-03-31"
    if q == "Q2":
        return f"{year}-06-30"
    if q == "Q3":
        return f"{year}-09-30"
    return f"{year}-12-31"


def _parse_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return None if np.isnan(f) or np.isinf(f) else f
    except (TypeError, ValueError):
        return None


def _norm_ann_date(raw: Any, year: int, quarter: str) -> str:
    stat = period_available_date(year, quarter)
    text = str(raw or "").strip()
    if len(text) == 8 and text.isdigit():
        text = f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    else:
        text = text[:10]
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        rep_end = _report_end_date(year, quarter)
        # V4 D9: historical native rows (2016 ~ 2025Q1) carry the *next year's* same-quarter
        # announcement date (the comparative column), ~1 year late. Accept the raw date only up to
        # statutory deadline + 30 days; otherwise fall back to the statutory availability date.
        late_cap = (date.fromisoformat(stat) + timedelta(days=30)).isoformat()
        if rep_end <= text <= late_cap:
            return text
    return stat


def _parse_quarter_folder(qdir: Path, year: int, quarter: str) -> list[tuple[str, dict[str, Any]]]:
    """Read raw income/cashflow/indicators CSVs for one quarter folder (strictly read-only)."""
    out: list[tuple[str, dict[str, Any]]] = []
    period = f"{year}_{quarter}"
    try:
        stock_dirs = [p for p in qdir.iterdir() if p.is_dir() and len(p.name) == 6 and p.name.isdigit()]
    except OSError:
        return out

    for sdir in stock_dirs:
        code = sdir.name
        rev: float | None = None
        cost: float | None = None
        np_val: float | None = None
        np_parent: float | None = None
        np_total: float | None = None
        gm: float | None = None
        capex: float | None = None
        bvps: float | None = None
        rev_yoy_direct: float | None = None
        np_yoy_direct: float | None = None
        ann_raw: str = ""

        inc_fp = sdir / "income.csv"
        if inc_fp.exists():
            try:
                with inc_fp.open("r", encoding="utf-8-sig", errors="ignore", newline="") as fh:
                    row = next(csv.DictReader(fh), None)
                if row:
                    rev = _parse_float(row.get("营业收入") or row.get("营业总收入"))
                    cost = _parse_float(row.get("营业成本"))
                    np_parent = _parse_float(
                        row.get("归属于母公司所有者的净利润")
                        or row.get("归属母公司股东的净利润")
                        or row.get("归属于母公司股东的净利润")
                    )
                    np_total = _parse_float(row.get("净利润"))
                    np_val = np_parent if np_parent is not None else np_total
                    ann_raw = str(row.get("公告日期") or row.get("最新公告日期") or "")
            except OSError:
                pass

        ind_fp = sdir / "indicators.csv"
        if ind_fp.exists():
            try:
                with ind_fp.open("r", encoding="utf-8-sig", errors="ignore", newline="") as fh:
                    row = next(csv.DictReader(fh), None)
                if row:
                    gm = _parse_float(row.get("销售毛利率(%)") or row.get("毛利率(%)"))
                    bv = _parse_float(row.get("每股净资产") or row.get("每股净资产(元)"))
                    if bv is not None and bv > 0:
                        bvps = bv
                    ry = _parse_float(row.get("营业总收入同比增长(%)"))
                    ny = _parse_float(
                        row.get("净利润同比增长(%)")
                        or row.get("净利润增长率(%)")
                        or row.get("归属母公司股东的净利润同比增长(%)")
                    )
                    if ry is not None:
                        rev_yoy_direct = ry / 100.0
                    if ny is not None:
                        np_yoy_direct = ny / 100.0
            except OSError:
                pass

        # V4.2 PIT BVPS fallback from balance.csv (2016-2025 native folders without indicators.csv)
        if bvps is None:
            bal_fp = sdir / "balance.csv"
            if bal_fp.exists():
                try:
                    with bal_fp.open("r", encoding="utf-8-sig", errors="ignore", newline="") as fh:
                        row = next(csv.DictReader(fh), None)
                    if row:
                        eq = _parse_float(
                            row.get("归属于母公司股东权益合计")
                            or row.get("归属于母公司所有者权益合计")
                            or row.get("所有者权益(或股东权益)合计")
                            or row.get("所有者权益合计")
                        )
                        sh = _parse_float(row.get("实收资本(或股本)") or row.get("股本") or row.get("实收资本"))
                        if eq is not None and sh is not None and eq > 0 and sh > 1e5:
                            bvps = eq / sh
                        if not ann_raw:
                            ann_raw = str(row.get("公告日期") or "")
                except OSError:
                    pass

        # V4 D4: unified YTD gross profit (rev - cost when cost exists, else rev * gm_ytd)
        gp_ytd: float | None = None
        if rev is not None and cost is not None and rev > 1e6:
            gp_ytd = rev - cost
            if gm is None:
                gm = (rev - cost) / rev * 100.0
        elif rev is not None and gm is not None:
            gp_ytd = rev * gm / 100.0

        cf_fp = sdir / "cashflow.csv"
        if cf_fp.exists():
            try:
                with cf_fp.open("r", encoding="utf-8-sig", errors="ignore", newline="") as fh:
                    row = next(csv.DictReader(fh), None)
                if row:
                    capex = _parse_float(
                        row.get("购建固定资产、无形资产和其他长期资产所支付的现金")
                        or row.get("购建固定资产、无形资产和其他长期资产支付的现金")
                    )
                    if not ann_raw:
                        ann_raw = str(row.get("公告日期") or "")
            except OSError:
                pass

        if rev is None and np_val is None and gm is None:
            continue

        out.append((
            code,
            {
                "avail": _norm_ann_date(ann_raw, year, quarter),
                "period": period,
                "year": year,
                "quarter": quarter,
                "rev": rev,
                "np": np_val,
                "np_parent": np_parent,
                "np_total": np_total,
                "gp": gp_ytd,
                "gm": round(gm, 3) if gm is not None else None,
                "capex": capex,
                "bvps": round(bvps, 4) if (bvps is not None and bvps > 0) else None,
                "rev_yoy_d": rev_yoy_direct,
                "np_yoy_d": np_yoy_direct,
            },
        ))
    return out


class F10Gauge:
    """V3 Native 2016-2026 Three-Statement PIT F10 Gauge (with summaries_cache fallback for unit tests)."""

    CACHE_FILENAME = "f10_native_cache_v4.json"

    def __init__(self, f10_root: Path | str | None, *, cache_dir: Path | str | None = None) -> None:
        self.f10_root = Path(f10_root) if f10_root else None
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self._by_code: dict[str, list[dict[str, Any]]] = {}
        self._forecast_by_code: dict[str, list[dict[str, Any]]] = {}
        self._loaded = False
        self.data_source = "unloaded"
        self.load_errors: list[str] = []

    def _discover_quarter_dirs(self) -> list[tuple[int, str, Path]]:
        if not self.f10_root or not self.f10_root.exists():
            return []
        found: list[tuple[int, str, Path]] = []
        try:
            for p in sorted(self.f10_root.iterdir()):
                if not p.is_dir():
                    continue
                m = _QUARTER_DIR_RE.match(p.name)
                if m:
                    found.append((int(m.group(1)), m.group(2), p))
        except OSError as exc:
            self.load_errors.append(f"f10_dir_scan_error: {exc}")
        return found

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if not self.f10_root or not self.f10_root.exists():
            self.data_source = "missing_root"
            return

        q_dirs = self._discover_quarter_dirs()
        if q_dirs:
            self._load_native_quarters(q_dirs)
            if self._by_code:
                self.data_source = "native_f10_3stmt"
                return

        # Fallback: summaries_cache_quarterly_*.json (supports unit test temp fixtures cleanly)
        self._load_summaries_cache()

    def _load_native_quarters(self, q_dirs: list[tuple[int, str, Path]]) -> None:
        signature = f"v42sq1:{len(q_dirs)}:{q_dirs[0][0]}_{q_dirs[0][1]}:{q_dirs[-1][0]}_{q_dirs[-1][1]}"
        cache_path = (self.cache_dir / self.CACHE_FILENAME) if self.cache_dir else None

        if cache_path and cache_path.exists():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8-sig"))
                if isinstance(cached, dict) and cached.get("signature") == signature and isinstance(cached.get("by_code"), dict):
                    self._by_code = cached["by_code"]
                    return
            except (OSError, json.JSONDecodeError) as exc:
                self.load_errors.append(f"cache_read_error: {exc}")

        raw_by_code: dict[str, list[dict[str, Any]]] = {}
        with ThreadPoolExecutor(max_workers=8) as ex:
            futures = [ex.submit(_parse_quarter_folder, qpath, yr, qtr) for yr, qtr, qpath in q_dirs]
            for fut in futures:
                for code, rec in fut.result():
                    raw_by_code.setdefault(code, []).append(rec)

        compiled: dict[str, list[dict[str, Any]]] = {}
        for code, recs in raw_by_code.items():
            compiled[code] = _compile_single_quarter(recs)

        self._by_code = compiled
        if cache_path and compiled:
            try:
                atomic_write_json(cache_path, {"signature": signature, "by_code": compiled})
            except OSError as exc:
                self.load_errors.append(f"cache_write_error: {exc}")

    def _load_summaries_cache(self) -> None:
        if not self.f10_root:
            return
        caches = sorted(self.f10_root.glob("summaries_cache_quarterly_*.json"))
        if not caches:
            self.data_source = "empty"
            return
        try:
            items = json.loads(caches[-1].read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            self.load_errors.append(f"summaries_cache_error: {exc}")
            self.data_source = "error"
            return
        if not isinstance(items, list):
            self.data_source = "invalid"
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code") or "").strip().zfill(6)
            if not code:
                continue
            recs: list[dict[str, Any]] = []
            for fin in item.get("financials") or []:
                if not isinstance(fin, dict):
                    continue
                year = int(fin.get("year") or 0)
                quarter = str(fin.get("quarter") or "").strip()
                if year < 2016 or not quarter:
                    continue
                recs.append({
                    "avail": period_available_date(year, quarter),
                    "period": f"{year}_{quarter}",
                    "year": year,
                    "quarter": quarter,
                    "rev": fin.get("revenue"),
                    "np": fin.get("net_profit"),
                    "gm": fin.get("gross_margin"),
                })
            by_pq = {r["period"]: r for r in recs}
            for r in recs:
                prev = by_pq.get(f"{r['year'] - 1}_{r['quarter']}")
                r["np_yoy"] = _calc_yoy(r.get("np"), prev.get("np") if prev else None)
                r["rev_yoy"] = _calc_yoy(r.get("rev"), prev.get("rev") if prev else None)
                r["gm_chg"] = (
                    (float(r["gm"]) - float(prev["gm"]))
                    if (prev and r.get("gm") is not None and prev.get("gm") is not None)
                    else None
                )
                r["capex_yoy"] = None
            recs.sort(key=lambda x: (x["avail"], x["period"]))
            self._by_code[code] = recs
        self.data_source = "summaries_cache"

    def _forecasts_for(self, code: str) -> list[dict[str, Any]]:
        if code in self._forecast_by_code:
            return self._forecast_by_code[code]
        rows: list[dict[str, Any]] = []
        if self.f10_root:
            fp = self.f10_root / "forecast" / code / "forecast.csv"
            if fp.exists():
                try:
                    with fp.open("r", encoding="utf-8-sig", newline="") as fh:
                        for raw in csv.DictReader(fh):
                            pub = str(raw.get("profitForcastExpPubDate") or "")[:10]
                            if len(pub) == 10:
                                rows.append({
                                    "pub_date": pub,
                                    "type": str(raw.get("profitForcastType") or "").strip(),
                                })
                except OSError:
                    pass
        rows.sort(key=lambda x: x["pub_date"])
        self._forecast_by_code[code] = rows
        return rows

    def evaluate_sector(
        self,
        codes: list[str],
        as_of_date: str,
        *,
        include_forecasts: bool = True,
        leader_codes: list[str] | None = None,
        track_name: str = "",
        archetype: str = "",
    ) -> dict[str, Any]:
        """Evaluate strictly PIT F10 fundamentals (Aggregate + Top-5 Leaders + EW Median + Accounting Profile)."""
        self._ensure_loaded()
        if track_name in FINANCIAL_TRACKS:
            acct_profile = "financial"
        elif track_name in BIOTECH_TRACKS:
            acct_profile = "biotech"
        else:
            acct_profile = "standard"
        gm_applicable = acct_profile != "financial"
        capex_applicable = acct_profile == "standard"

        loss_cnt = 0
        total_np = 0
        yoys: list[float] = []
        prev_yoys: list[float] = []
        rev_yoys: list[float] = []
        gm_chgs: list[float] = []
        capex_yoys: list[float] = []
        pos_np_cnt = 0
        prev_pos_np_cnt = 0
        tot_yoy_cnt = 0
        prev_tot_yoy_cnt = 0
        latest_period = ""
        pos_fc = 0
        neg_fc = 0
        tot_fc = 0
        sq_cnt = 0
        sq_tot = 0

        # V4.2 Aggregate sums (行业整体法) across comparable pairs
        agg_rev_c = 0.0
        agg_rev_p = 0.0
        agg_gp_c = 0.0
        agg_gp_p = 0.0
        agg_gp_rev_c = 0.0
        agg_gp_rev_p = 0.0
        agg_np_c = 0.0
        agg_np_p = 0.0
        agg_np_cnt = 0
        agg_cap_c = 0.0
        agg_cap_p = 0.0
        agg_cap_cnt = 0

        # V4.2 Core leader subset stats (核心中军口径)
        leader_set = {str(c).zfill(6) for c in (leader_codes or []) if str(c).strip()}
        ld_yoys: list[float] = []
        ld_rev_yoys: list[float] = []
        ld_gm_chgs: list[float] = []
        ld_np_c = 0.0
        ld_np_p = 0.0
        ld_np_cnt = 0

        for code in codes:
            c = str(code).zfill(6)
            is_ld = c in leader_set
            recs = self._by_code.get(c)
            if recs:
                visible = [r for r in recs if r["avail"] <= as_of_date]
                if visible:
                    cur = visible[-1]
                    if cur["period"] > latest_period:
                        latest_period = cur["period"]
                    sq_tot += 1
                    if cur.get("sq"):
                        sq_cnt += 1
                    if cur.get("np") is not None:
                        total_np += 1
                        if float(cur["np"]) < 0:
                            loss_cnt += 1
                    if cur.get("np_yoy") is not None:
                        v = max(-2.0, min(5.0, float(cur["np_yoy"])))
                        yoys.append(v)
                        if is_ld:
                            ld_yoys.append(v)
                        tot_yoy_cnt += 1
                        if v > 0:
                            pos_np_cnt += 1
                    if len(visible) >= 2 and visible[-2].get("np_yoy") is not None:
                        pv = max(-2.0, min(5.0, float(visible[-2]["np_yoy"])))
                        prev_yoys.append(pv)
                        prev_tot_yoy_cnt += 1
                        if pv > 0:
                            prev_pos_np_cnt += 1
                    if cur.get("rev_yoy") is not None:
                        rv = max(-1.0, min(5.0, float(cur["rev_yoy"])))
                        rev_yoys.append(rv)
                        if is_ld:
                            ld_rev_yoys.append(rv)
                    if gm_applicable and cur.get("gm_chg") is not None:
                        gv = max(-30.0, min(30.0, float(cur["gm_chg"])))
                        gm_chgs.append(gv)
                        if is_ld:
                            ld_gm_chgs.append(gv)

                    # Aggregate comparable sums
                    if cur.get("rev_c") is not None and cur.get("rev_p") is not None:
                        rc, rp = float(cur["rev_c"]), float(cur["rev_p"])
                        if rc > 0 and rp > 0:
                            agg_rev_c += rc
                            agg_rev_p += rp
                            if gm_applicable and cur.get("gp_c") is not None and cur.get("gp_p") is not None:
                                agg_gp_c += float(cur["gp_c"])
                                agg_gp_p += float(cur["gp_p"])
                                agg_gp_rev_c += rc
                                agg_gp_rev_p += rp
                    if cur.get("np_c") is not None and cur.get("np_p") is not None:
                        nc, np_v = float(cur["np_c"]), float(cur["np_p"])
                        agg_np_c += nc
                        agg_np_p += np_v
                        agg_np_cnt += 1
                        if is_ld:
                            ld_np_c += nc
                            ld_np_p += np_v
                            ld_np_cnt += 1

                    if capex_applicable:
                        cap_val = None
                        cap_pair = None
                        for back_rec in reversed(visible[-3:]):
                            if back_rec.get("capex_yoy") is not None:
                                cap_val = back_rec.get("capex_yoy")
                                if back_rec.get("cap_c") is not None and back_rec.get("cap_p") is not None:
                                    cap_pair = (float(back_rec["cap_c"]), float(back_rec["cap_p"]))
                                break
                        if cap_val is not None:
                            capex_yoys.append(max(-1.0, min(5.0, float(cap_val))))
                        if cap_pair and cap_pair[0] >= 0 and cap_pair[1] > 0:
                            agg_cap_c += cap_pair[0]
                            agg_cap_p += cap_pair[1]
                            agg_cap_cnt += 1

            if include_forecasts:
                fc_rows = [
                    r for r in self._forecasts_for(c)
                    if r["pub_date"] <= as_of_date and _days_apart_le(r["pub_date"], as_of_date, 120)
                ]
                if fc_rows:
                    tot_fc += 1
                    ft = fc_rows[-1]["type"]
                    if ft in {"预增", "略增", "扭亏", "续盈"}:
                        pos_fc += 1
                    elif ft in {"预减", "略减", "首亏", "续亏", "增亏"}:
                        neg_fc += 1

        # V4 D3: missing data stays None ("no data"), never a silent 0.0
        loss_ratio = loss_cnt / total_np if total_np > 0 else None
        med_yoy = float(np.median(yoys)) if yoys else None
        prev_med_yoy = float(np.median(prev_yoys)) if prev_yoys else None
        med_rev_yoy = float(np.median(rev_yoys)) if rev_yoys else None
        med_gm_chg = float(np.median(gm_chgs)) if (gm_applicable and gm_chgs) else None
        med_capex_yoy = float(np.median(capex_yoys)) if (capex_applicable and capex_yoys) else None
        profit_diff = pos_np_cnt / tot_yoy_cnt if tot_yoy_cnt > 0 else None
        prev_profit_diff = prev_pos_np_cnt / prev_tot_yoy_cnt if prev_tot_yoy_cnt > 0 else None
        diff_chg = (profit_diff - prev_profit_diff) if (profit_diff is not None and prev_profit_diff is not None) else None
        pos_fc_ratio = pos_fc / tot_fc if tot_fc > 0 else None

        # V4.2 Aggregate & Core Leader metrics
        agg_rev_yoy = max(-1.0, min(5.0, (agg_rev_c - agg_rev_p) / agg_rev_p)) if agg_rev_p > 1e6 else None
        agg_np_yoy = (
            max(-5.0, min(10.0, (agg_np_c - agg_np_p) / abs(agg_np_p)))
            if (agg_np_cnt >= 2 and abs(agg_np_p) > 1e6)
            else None
        )
        agg_gm_chg = (
            max(-30.0, min(30.0, (agg_gp_c / agg_gp_rev_c - agg_gp_p / agg_gp_rev_p) * 100.0))
            if (gm_applicable and agg_gp_rev_c > 1e6 and agg_gp_rev_p > 1e6)
            else None
        )
        agg_capex_yoy = (
            max(-1.0, min(5.0, (agg_cap_c - agg_cap_p) / agg_cap_p))
            if (capex_applicable and agg_cap_cnt >= 2 and agg_cap_p > 1e6)
            else None
        )
        ld_med_yoy = float(np.median(ld_yoys)) if len(ld_yoys) >= 2 else None
        ld_med_rev = float(np.median(ld_rev_yoys)) if len(ld_rev_yoys) >= 2 else None
        ld_med_gm = float(np.median(ld_gm_chgs)) if (gm_applicable and len(ld_gm_chgs) >= 2) else None
        ld_agg_yoy = (
            max(-5.0, min(10.0, (ld_np_c - ld_np_p) / abs(ld_np_p)))
            if (ld_np_cnt >= 2 and abs(ld_np_p) > 1e6)
            else None
        )

        # Effective primary metrics for role classification (prefer aggregate over tail-distorted median;
        # leader-only boom while sector aggregate shrinks is K-shaped EARLY_STABILIZING, not HIGH_REALIZATION!)
        eff_yoy = agg_np_yoy if agg_np_yoy is not None else med_yoy
        eff_gm = agg_gm_chg if agg_gm_chg is not None else med_gm_chg
        eff_capex = agg_capex_yoy if agg_capex_yoy is not None else med_capex_yoy

        is_secular = str(archetype or "").lower() == "secular"
        improving_margin = gm_applicable and eff_gm is not None and eff_gm > 0.0
        if capex_applicable and eff_capex is not None:
            capex_positive = (eff_capex >= 0.20) if is_secular else (eff_capex <= -0.10)
        else:
            capex_positive = False
        narrowing_loss = (
            med_yoy is not None and prev_med_yoy is not None
            and med_yoy > prev_med_yoy + 0.05 and med_yoy < 0.15
        )
        sector_agg_strong = (agg_np_yoy is not None and agg_np_yoy >= 0.20) or (
            agg_np_yoy is None and med_yoy is not None and med_yoy >= 0.25
        )

        if (
            sector_agg_strong
            and (eff_yoy is not None and eff_yoy >= 0.25)
            and ((loss_ratio is not None and loss_ratio <= 0.20) or (ld_med_yoy is not None and ld_med_yoy >= 0.35))
        ):
            role = "HIGH_REALIZATION_WARNING"
            role_label = "业绩明牌高增(警惕兑现)"
        elif (
            ((loss_ratio is not None and loss_ratio >= 0.35) or (med_yoy is not None and med_yoy <= -0.15))
            and not (ld_med_yoy is not None and ld_med_yoy >= 0.30 and (agg_np_yoy is None or agg_np_yoy >= 0.15))
            and not (ld_med_yoy is not None and ld_med_yoy >= 0.40)
        ):
            role = "BOTTOM_CLEARANCE_BACKING"
            role_label = "低谷出清背书(赔率充足)"
        elif (
            improving_margin or capex_positive or narrowing_loss
            or (diff_chg is not None and diff_chg >= 0.05)
            or (tot_fc >= 2 and (pos_fc_ratio or 0.0) >= 0.6)
            or (ld_med_yoy is not None and ld_med_yoy >= 0.25)
        ):
            role = "EARLY_STABILIZING"
            role_label = "基本面边际改善"
        elif total_np == 0:
            role = "NO_DATA"
            role_label = "无财报数据"
        else:
            role = "NEUTRAL"
            role_label = "基本面平稳"

        def _r(v: float | None, nd: int) -> float | None:
            return round(v, nd) if v is not None else None

        return {
            "f10_role": role,
            "f10_role_label": role_label,
            "accounting_profile": acct_profile,
            "gm_applicable": gm_applicable,
            "capex_applicable": capex_applicable,
            "data_source": self.data_source,
            "load_errors": list(self.load_errors),
            "latest_period": latest_period,
            "sample_count": total_np,
            "loss_ratio": _r(loss_ratio, 4),
            "median_np_yoy": _r(med_yoy, 4),
            "prev_median_np_yoy": _r(prev_med_yoy, 4),
            "median_rev_yoy": _r(med_rev_yoy, 4),
            "median_gm_change": _r(med_gm_chg, 2),
            "median_capex_yoy": _r(med_capex_yoy, 4),
            # V4.2 Aggregate (行业整体法) & Core Leaders (核心中军法)
            "agg_np_yoy": _r(agg_np_yoy, 4),
            "agg_rev_yoy": _r(agg_rev_yoy, 4),
            "agg_gm_change": _r(agg_gm_chg, 2),
            "agg_capex_yoy": _r(agg_capex_yoy, 4),
            "leader_median_np_yoy": _r(ld_med_yoy, 4),
            "leader_agg_np_yoy": _r(ld_agg_yoy, 4),
            "leader_median_rev_yoy": _r(ld_med_rev, 4),
            "leader_median_gm_change": _r(ld_med_gm, 2),
            "profit_diff": _r(profit_diff, 4),
            "prev_profit_diff": _r(prev_profit_diff, 4),
            "diff_chg": _r(diff_chg, 4),
            "has_capex_sample": bool(capex_applicable and capex_yoys),
            "has_gm_sample": bool(gm_applicable and gm_chgs),
            "sq_ratio": _r(sq_cnt / sq_tot, 4) if sq_tot else None,
            "forecast_count": tot_fc,
            "positive_forecast_ratio": _r(pos_fc_ratio, 4),
            "negative_forecast_count": neg_fc,
        }

    def bvps_pit_series(self, codes: list[str] | None = None) -> dict[str, list[tuple[str, float]]]:
        """Return strictly PIT [(available_date, bvps), ...] per stock for 5Y PB valuation calculation."""
        self._ensure_loaded()
        out: dict[str, list[tuple[str, float]]] = {}
        keys = [str(c).zfill(6) for c in codes] if codes is not None else list(self._by_code.keys())
        for c in keys:
            recs = self._by_code.get(c)
            if not recs:
                continue
            pts = [(str(r["avail"]), float(r["bvps"])) for r in recs if r.get("bvps") is not None and float(r["bvps"]) > 0]
            if pts:
                out[c] = pts
        return out

    def stock_latest_yoy(self, code: str, as_of_date: str) -> float | None:
        self._ensure_loaded()
        recs = self._by_code.get(str(code).zfill(6))
        if not recs:
            return None
        visible = [r for r in recs if r["avail"] <= as_of_date]
        if not visible:
            return None
        val = visible[-1].get("np_yoy")
        return round(float(val), 4) if val is not None else None


_Q_ORDER = {"Q1": 1, "Q2": 2, "Q3": 3, "annual": 4}
_PREV_Q = {"Q2": "Q1", "Q3": "Q2", "annual": "Q3"}


def _diff(cur: Any, prev: Any) -> float | None:
    if cur is None or prev is None:
        return None
    try:
        return float(cur) - float(prev)
    except (TypeError, ValueError):
        return None


def _single_quarter(r: dict[str, Any], by_pq: dict[str, dict[str, Any]], key: str) -> float | None:
    """Single-quarter value from YTD: Q1 = YTD; Qn = YTD(n) - YTD(n-1) of the same year."""
    q = r["quarter"]
    if q == "Q1":
        v = r.get(key)
        return float(v) if v is not None else None
    prev = by_pq.get(f"{r['year']}_{_PREV_Q[q]}")
    if not prev:
        return None
    return _diff(r.get(key), prev.get(key))


def _compile_single_quarter(recs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """V4 D4/D6: single-quarter YoY metrics with consistent net-profit basis.

    - np / rev / gross profit are differenced within the same fiscal year.
    - single-quarter GM = GP_q / Rev_q; discarded when Rev_q <= 0 or |GM_q| > 100%.
    - net-profit YoY only compares the same basis (parent vs parent, else total vs total),
      falling back to the reported YTD growth rate only when neither basis is comparable.
    - when a single-quarter value is not computable (missing previous quarter file), the YTD
      comparison is used and `sq` is marked False.
    - CapEx YoY stays on the YTD basis (same-length periods, less noisy).
    """
    by_pq = {r["period"]: r for r in recs}
    sq_cache: dict[str, dict[str, float | None]] = {}

    def _sq(r: dict[str, Any]) -> dict[str, float | None]:
        if r["period"] in sq_cache:
            return sq_cache[r["period"]]
        rev_q = _single_quarter(r, by_pq, "rev")
        gp_q = _single_quarter(r, by_pq, "gp")
        gm_q: float | None = None
        if rev_q is not None and gp_q is not None and rev_q > 0:
            gm_q = gp_q / rev_q * 100.0
            if abs(gm_q) > 100.0:
                gm_q = None
        out = {
            "rev_q": rev_q if (rev_q is None or rev_q > 0) else None,
            "gp_q": gp_q,
            "gm_q": gm_q,
            "np_parent_q": _single_quarter(r, by_pq, "np_parent"),
            "np_total_q": _single_quarter(r, by_pq, "np_total"),
        }
        sq_cache[r["period"]] = out
        return out

    enriched: list[dict[str, Any]] = []
    for r in recs:
        prev = by_pq.get(f"{r['year'] - 1}_{r['quarter']}")
        cur_sq = _sq(r)
        prev_sq = _sq(prev) if prev else {}

        # --- net profit (consistent basis) ---
        np_yoy = None
        np_basis = None
        np_q_val = None
        np_c_val = None
        np_p_val = None
        for basis in ("np_parent_q", "np_total_q"):
            cv, pv = cur_sq.get(basis), prev_sq.get(basis) if prev_sq else None
            if cv is not None and pv is not None:
                np_yoy = _calc_yoy(cv, pv)
                np_q_val = cv
                np_c_val, np_p_val = cv, pv
                np_basis = basis.replace("_q", "") + "_sq"
                break
        if np_yoy is None and prev:
            for basis in ("np_parent", "np_total"):
                cv, pv = r.get(basis), prev.get(basis)
                if cv is not None and pv is not None:
                    np_yoy = _calc_yoy(cv, pv)
                    np_c_val, np_p_val = cv, pv
                    np_basis = basis + "_ytd"
                    break
        if np_yoy is None and r.get("np_yoy_d") is not None:
            np_yoy = r["np_yoy_d"]
            np_basis = "reported_ytd_rate"
        if np_q_val is None:
            np_q_val = cur_sq.get("np_parent_q")
            if np_q_val is None:
                np_q_val = cur_sq.get("np_total_q")
        np_for_loss = np_q_val if np_q_val is not None else r.get("np")

        # --- revenue ---
        rev_yoy = _calc_yoy(cur_sq.get("rev_q"), prev_sq.get("rev_q") if prev_sq else None)
        rev_sq = rev_yoy is not None
        rev_c_val = cur_sq.get("rev_q") if rev_sq else None
        rev_p_val = prev_sq.get("rev_q") if (rev_sq and prev_sq) else None
        gp_c_val = cur_sq.get("gp_q") if rev_sq else None
        gp_p_val = prev_sq.get("gp_q") if (rev_sq and prev_sq) else None
        if rev_yoy is None and prev:
            rev_yoy = _calc_yoy(r.get("rev"), prev.get("rev"))
            if rev_yoy is not None:
                rev_c_val, rev_p_val = r.get("rev"), prev.get("rev")
                gp_c_val, gp_p_val = r.get("gp"), prev.get("gp")
        if rev_yoy is None and r.get("rev_yoy_d") is not None:
            rev_yoy = r["rev_yoy_d"]

        # --- gross margin ---
        gm_chg = _diff(cur_sq.get("gm_q"), prev_sq.get("gm_q") if prev_sq else None)
        gm_sq = gm_chg is not None
        if gm_chg is None and prev and r.get("gm") is not None and prev.get("gm") is not None:
            gm_chg = float(r["gm"]) - float(prev["gm"])

        capex_yoy = _calc_yoy(r.get("capex"), prev.get("capex") if prev else None)
        cap_c_val = r.get("capex") if (capex_yoy is not None and prev) else None
        cap_p_val = prev.get("capex") if (capex_yoy is not None and prev) else None
        enriched.append({
            "avail": r["avail"],
            "period": r["period"],
            "np": np_for_loss,
            "gm": cur_sq.get("gm_q") if cur_sq.get("gm_q") is not None else r.get("gm"),
            "bvps": r.get("bvps"),
            "rev_c": rev_c_val,
            "rev_p": rev_p_val,
            "gp_c": gp_c_val,
            "gp_p": gp_p_val,
            "np_c": np_c_val,
            "np_p": np_p_val,
            "cap_c": cap_c_val,
            "cap_p": cap_p_val,
            "np_yoy": round(max(-5.0, min(10.0, float(np_yoy))), 4) if np_yoy is not None else None,
            "np_basis": np_basis,
            "rev_yoy": round(max(-2.0, min(5.0, float(rev_yoy))), 4) if rev_yoy is not None else None,
            "gm_chg": round(max(-30.0, min(30.0, float(gm_chg))), 3) if gm_chg is not None else None,
            "capex_yoy": round(max(-2.0, min(5.0, float(capex_yoy))), 4) if capex_yoy is not None else None,
            "sq": bool(rev_sq or gm_sq or (np_basis or "").endswith("_sq")),
        })
    enriched.sort(key=lambda x: (x["avail"], x["period"]))
    return enriched


def _calc_yoy(cur: Any, prev: Any) -> float | None:
    if cur is None or prev is None:
        return None
    try:
        c_val = float(cur)
        p_val = float(prev)
    except (TypeError, ValueError):
        return None
    if abs(p_val) <= 1e6:
        return None
    return (c_val - p_val) / abs(p_val)


def _days_apart_le(d1: str, d2: str, max_days: int) -> bool:
    try:
        return 0 <= (date.fromisoformat(d2) - date.fromisoformat(d1)).days <= max_days
    except ValueError:
        return False
