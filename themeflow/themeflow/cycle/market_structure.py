from __future__ import annotations

import bisect
import csv
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from themeflow.cycle.models import TrackDefinition
from themeflow.cycle.purity import (
    DEFAULT_PURITY_PARAMS,
    is_st_or_delisting_name,
    load_purity_config,
)

_INDEX_PREFIXES = ("399", "395", "880", "999", "899", "900", "200")


def _load_code_to_industry(market_root: Path) -> dict[str, str]:
    """Load standard industry membership {code: industry_name} from classified/big_table.csv."""
    fp = Path(market_root) / "classified" / "big_table.csv"
    if not fp.exists():
        return {}
    out: dict[str, str] = {}
    try:
        with fp.open("r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                if str(row.get("type") or "").strip() != "industry":
                    continue
                code = str(row.get("code") or "").strip().zfill(6)
                name = str(row.get("c_name") or "").strip()
                if len(code) == 6 and code.isdigit() and name and code not in out:
                    out[code] = name
    except OSError:
        return {}
    return out


def _rolling_corr_lagged(
    x_mat: np.ndarray,
    y_mat: np.ndarray,
    window: int = 120,
    min_obs: int = 45,
) -> np.ndarray:
    """Strictly PIT lagged rolling Pearson correlation on [max(0, t-window), t-1].

    For every index t, day t NEVER enters the window (only indices < t), preventing
    any contemporaneous or look-ahead leakage in both backtests and live runs.
    """
    n_rows, T = x_mat.shape
    out = np.full((n_rows, T), np.nan, dtype=np.float64)
    if n_rows == 0 or T <= 1:
        return out
    valid = (~np.isnan(x_mat)) & (~np.isnan(y_mat))
    x = np.where(valid, x_mat, 0.0)
    y = np.where(valid, y_mat, 0.0)
    vf = valid.astype(np.float64)
    lo = np.maximum(0, np.arange(T) - int(window))

    def _roll_sum(arr: np.ndarray) -> np.ndarray:
        cs = np.empty((n_rows, T + 1), dtype=np.float64)
        cs[:, 0] = 0.0
        np.cumsum(arr, axis=1, out=cs[:, 1:])
        return cs[:, :T] - cs[:, lo]

    n = _roll_sum(vf)
    sx = _roll_sum(x)
    sy = _roll_sum(y)
    sxx = _roll_sum(x * x)
    syy = _roll_sum(y * y)
    sxy = _roll_sum(x * y)

    n_safe = np.maximum(1.0, n)
    cov = sxy - (sx * sy) / n_safe
    vx = np.maximum(0.0, sxx - (sx * sx) / n_safe)
    vy = np.maximum(0.0, syy - (sy * sy) / n_safe)
    denom = np.sqrt(vx * vy)
    ok = (n >= float(min_obs)) & (denom > 1e-10)
    out[ok] = np.clip(cov[ok] / denom[ok], -1.0, 1.0)
    return out


def _pct_rank_1d(values: np.ndarray) -> np.ndarray:
    """Cross-sectional percentile rank in [0, 1] (higher value -> higher rank; NaNs -> 0.5)."""
    n = len(values)
    if n == 0:
        return np.array([], dtype=np.float64)
    if n == 1:
        return np.array([1.0 if not np.isnan(values[0]) else 0.5], dtype=np.float64)
    out = np.full(n, 0.5, dtype=np.float64)
    ok = ~np.isnan(values)
    cnt = int(ok.sum())
    if cnt <= 1:
        if cnt == 1:
            out[ok] = 1.0
        return out
    sub = values[ok]
    order = np.argsort(sub, kind="mergesort")
    sorted_vals = sub[order]
    ranks = np.empty(cnt, dtype=np.float64)
    i = 0
    while i < cnt:
        j = i + 1
        while j < cnt and sorted_vals[j] == sorted_vals[i]:
            j += 1
        avg_rank = 0.5 * (i + j - 1)
        ranks[order[i:j]] = avg_rank
        i = j
    out[ok] = ranks / float(cnt - 1)
    return out


def _load_scale_overrides(project_root: Path) -> dict[str, float]:
    """Manual turnover-unit overrides {code: 1 | 100} from configs/mcap_scale_overrides.json."""
    fp = Path(project_root) / "configs" / "mcap_scale_overrides.json"
    if not fp.exists():
        return {}
    try:
        import json as _json

        raw = _json.loads(fp.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    items = raw.get("overrides", raw) if isinstance(raw, dict) else {}
    out: dict[str, float] = {}
    for k, v in (items or {}).items():
        code = str(k).strip().zfill(6)
        val = v.get("scale") if isinstance(v, dict) else v
        try:
            fv = float(val)
        except (TypeError, ValueError):
            continue
        if fv in (1.0, 100.0):
            out[code] = fv
    return out



def _member_mask(
    idxs: list[int],
    tdef: TrackDefinition,
    code_to_row: dict[str, int],
    sub_mcap: np.ndarray,
    *,
    purity_weights: np.ndarray | None = None,
    peripheral_mask: np.ndarray | None = None,
) -> np.ndarray | None:
    """Return an (n_codes x T) boolean membership mask, or None when no cap applies.

    - Legacy / standard-industry mode (`purity_weights is None and peripheral_mask is None`):
      Core codes are always members; remaining slots go to the largest non-core constituents
      ranked by lagged float market cap (V4 D7 exact semantics).
    - V4.1 purity mode: peripheral stocks flagged by Layer 2 correlation attribution are
      excluded from the active member pool, and remaining slots are filled by lagged
      effective theme market cap (`lag_mcap * purity_weight`), never raw total market cap.
    """
    max_codes = int(getattr(tdef, "max_codes", 0) or 0)
    n = len(idxs)
    T = sub_mcap.shape[1]
    if purity_weights is None and peripheral_mask is None:
        if max_codes <= 0 or n <= max_codes:
            return None
        core_rows = {code_to_row[c] for c in (getattr(tdef, "core_codes", None) or []) if c in code_to_row}
        core_mask = np.array([r in core_rows for r in idxs], dtype=bool)
        k_extra = max(0, max_codes - int(core_mask.sum()))
        member = np.zeros((n, T), dtype=bool)
        member[core_mask, :] = True
        if k_extra == 0:
            return member
        lag = np.full_like(sub_mcap, np.nan)
        lag[:, 1:] = sub_mcap[:, :-1]
        key = np.where(np.isnan(lag) | core_mask[:, None], -np.inf, lag)
        order = np.argsort(-key, axis=0, kind="stable")[:k_extra, :]
        cols = np.broadcast_to(np.arange(T), order.shape)
        picked = np.zeros((n, T), dtype=bool)
        picked[order, cols] = True
        picked &= np.isfinite(key)
        member |= picked
        return member

    non_periph = (~peripheral_mask) if peripheral_mask is not None else np.ones((n, T), dtype=bool)
    if max_codes <= 0 or n <= max_codes:
        return non_periph

    core_rows = {code_to_row[c] for c in (getattr(tdef, "core_codes", None) or []) if c in code_to_row}
    core_mask = np.array([r in core_rows for r in idxs], dtype=bool)
    p_w = np.clip(purity_weights, 0.05, 1.0) if purity_weights is not None else np.ones(n, dtype=np.float64)

    core_active = core_mask[:, None] & non_periph
    member = core_active.copy()
    lag = np.full_like(sub_mcap, np.nan)
    lag[:, 1:] = sub_mcap[:, :-1]
    eff_lag = np.where(np.isnan(lag), np.nan, lag * p_w[:, None])
    cand_key = np.where((~non_periph) | core_active | np.isnan(eff_lag), -np.inf, eff_lag)
    # Fallback key when lagged mcap is missing (early history): use static purity
    fallback_key = np.where((~non_periph) | core_active, -np.inf, p_w[:, None])

    for t in range(T):
        k_need = max_codes - int(core_active[:, t].sum())
        if k_need <= 0:
            continue
        col_k = cand_key[:, t]
        avail = np.where(np.isfinite(col_k))[0]
        if len(avail) >= k_need:
            pick = avail[np.argsort(-col_k[avail], kind="stable")[:k_need]]
            member[pick, t] = True
        else:
            if len(avail) > 0:
                member[avail, t] = True
            rem = k_need - len(avail)
            if rem > 0:
                fb = fallback_key[:, t].copy()
                fb[member[:, t]] = -np.inf
                fb_avail = np.where(np.isfinite(fb))[0]
                if len(fb_avail) > 0:
                    pick2 = fb_avail[np.argsort(-fb[fb_avail], kind="stable")[:rem]]
                    member[pick2, t] = True
    return member


def _rank_leaders_at_day(
    *,
    t: int,
    tdef: TrackDefinition,
    ok_idx: np.ndarray,
    sub_mcap: np.ndarray,
    sub_amt20: np.ndarray,
    st_mask: np.ndarray,
    core_local: np.ndarray,
    use_core_leaders: bool,
    k_lead: int,
    purity_arr: np.ndarray | None,
    csi_wt_arr: np.ndarray | None,
    corr_self: np.ndarray | None,
    peripheral_mask: np.ndarray | None,
    params: dict[str, Any],
) -> tuple[np.ndarray, dict[int, float]]:
    """Rank leader candidates on day t using strictly lagged (t-1) features.

    Returns (ordered_local_indices, score_map_by_local_idx).
    """
    lag_t = max(0, t - 1)
    cand = ok_idx
    if len(cand) > k_lead:
        non_st = cand[~st_mask[cand]]
        if len(non_st) >= min(k_lead, len(cand)):
            cand = non_st

    if not getattr(tdef, "has_purity_model", False) or purity_arr is None:
        # Standard industry / legacy V4 path: lagged float market cap descending
        mc_prev = sub_mcap[cand, lag_t]
        has_mc = ~np.isnan(mc_prev) & (mc_prev > 0)
        if int(has_mc.sum()) >= min(k_lead, len(cand)):
            rank_key = np.where(has_mc, mc_prev, -1.0)
        else:
            rank_key = np.nan_to_num(sub_amt20[cand, lag_t], nan=0.0)
        order = cand[np.argsort(rank_key, kind="stable")[::-1]]
        if use_core_leaders:
            core_order = order[core_local[order]]
            if len(core_order) >= 2:
                order = core_order
        return order, {}

    # V4.1 Purity Mode: Layer 2 gate + positive-correlation leader floor + institutional liquidity + 4-factor score
    if peripheral_mask is not None and len(cand) > k_lead:
        non_periph = cand[~peripheral_mask[cand, t]]
        if len(non_periph) >= min(k_lead, len(cand)):
            cand = non_periph

    # Hard positive-correlation leader floor: negatively correlated stocks cannot be Top-5 leaders
    if corr_self is not None and len(cand) > k_lead:
        cs_cand = corr_self[cand, t]
        pos_corr_ok = np.isnan(cs_cand) | (cs_cand >= 0.15)
        if int(pos_corr_ok.sum()) >= min(k_lead, len(cand)):
            cand = cand[pos_corr_ok]

    mc_prev = sub_mcap[cand, lag_t]
    am_prev = sub_amt20[cand, lag_t]
    mc_safe = np.where(~np.isnan(mc_prev) & (mc_prev > 0), mc_prev, 0.0)
    am_safe = np.where(~np.isnan(am_prev) & (am_prev > 0), am_prev, 0.0)
    pur = purity_arr[cand]
    csi_wt = csi_wt_arr[cand] if csi_wt_arr is not None else np.zeros(len(cand), dtype=np.float64)

    min_pur = float(params.get("min_leader_purity", 0.25))
    min_mc_abs = float(params.get("min_leader_mcap_yi", 50.0)) * 1e8
    min_am_abs = float(params.get("min_leader_amt20_yi", 1.5)) * 1e8

    pos_mc = mc_safe[mc_safe > 0]
    pos_am = am_safe[am_safe > 0]
    mc_thr = min(min_mc_abs, float(np.percentile(pos_mc, 40))) if len(pos_mc) >= 3 else 0.0
    am_thr = min(min_am_abs, float(np.percentile(pos_am, 50))) if len(pos_am) >= 3 else 0.0

    pure_elig = (pur >= min_pur) | core_local[cand] | (csi_wt > 0.0)
    liq_elig = ((mc_safe >= mc_thr) if mc_thr > 0 else np.ones(len(cand), dtype=bool)) & (
        (am_safe >= am_thr) if am_thr > 0 else np.ones(len(cand), dtype=bool)
    )
    tier1 = pure_elig & liq_elig
    if int(tier1.sum()) >= min(k_lead, len(cand)):
        pool_mask = tier1
    elif int(pure_elig.sum()) >= min(k_lead, len(cand)):
        pool_mask = pure_elig
    else:
        pool_mask = np.ones(len(cand), dtype=bool)

    pool = cand[pool_mask]
    p_mc = mc_safe[pool_mask]
    p_am = am_safe[pool_mask]
    p_pur = pur[pool_mask]
    p_wt = csi_wt[pool_mask]
    max_wt = float(np.max(p_wt)) if len(p_wt) and float(np.max(p_wt)) > 0 else 1.0
    p_wt_norm = np.where(p_wt > 0, p_wt / max_wt, 0.0)

    p_emcap = np.where(p_mc > 0, p_mc, p_am * 20.0) * np.maximum(0.05, p_pur)
    p_corr = corr_self[pool, t] if corr_self is not None else np.full(len(pool), np.nan, dtype=np.float64)

    r_emcap = _pct_rank_1d(p_emcap)
    r_amt = _pct_rank_1d(p_am)
    r_corr = _pct_rank_1d(p_corr)
    r_pur = _pct_rank_1d(np.maximum(p_pur, p_wt_norm))

    w_cfg = params.get("score_weights") or DEFAULT_PURITY_PARAMS["score_weights"]
    w_em = float(w_cfg.get("effective_mcap", 0.35))
    w_am = float(w_cfg.get("amt20", 0.25))
    w_co = float(w_cfg.get("corr_self", 0.25))
    w_pu = float(w_cfg.get("purity_weight", 0.15))

    scores = 100.0 * (w_em * r_emcap + w_am * r_amt + w_co * r_corr + w_pu * r_pur)
    # Deterministic tie-break: score -> eff_mcap -> amt20
    lex = np.lexsort((-p_am, -p_emcap, -scores))
    ordered = pool[lex]
    score_map = {int(pool[idx]): float(scores[idx]) for idx in lex}
    return ordered, score_map

def load_benchmark_series(
    *,
    market_root: Path | str,
    as_of_date: str | None = None,
    min_date: str = "2016-06-01",
) -> tuple[list[str], np.ndarray, np.ndarray]:
    """Load CSI300 benchmark dates, close array, and daily return array (strictly PIT filtered).

    V3 change: default `min_date` expanded from '2022-06-01' to '2016-06-01' so full 3-year
    rolling percentiles and 2019-2026 OOS backtests work natively without truncation.
    """
    m_root = Path(market_root)
    mr_300 = m_root.parent / "market_regime" / "index_bars" / "daily" / "sh000300.csv"
    md_300 = m_root / "d" / "399300.csv"

    rows: list[tuple[str, float]] = []
    if mr_300.exists():
        rows = _read_date_close(mr_300, date_col="datetime", close_col="close")
    elif md_300.exists():
        rows = _read_date_close(md_300, date_col="datetime", close_col="close")

    if md_300.exists() and rows:
        by_date = dict(rows)
        for d, cl in _read_date_close(md_300, date_col="datetime", close_col="close"):
            if d not in by_date:
                by_date[d] = cl
        rows = sorted(by_date.items())

    filtered = [
        (d, cl)
        for d, cl in rows
        if (not min_date or d >= min_date) and (not as_of_date or d <= as_of_date) and cl > 0
    ]
    if not filtered:
        return [], np.array([], dtype=np.float64), np.array([], dtype=np.float64)
    dates = [d for d, _ in filtered]
    closes = np.array([cl for _, cl in filtered], dtype=np.float64)
    rets = np.zeros(len(closes), dtype=np.float64)
    rets[1:] = closes[1:] / closes[:-1] - 1.0
    return dates, closes, rets


def _read_date_close(path: Path, *, date_col: str, close_col: str) -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                d = str(row.get(date_col) or "")[:10]
                if len(d) != 10:
                    continue
                try:
                    cl = float(row.get(close_col) or 0)
                except ValueError:
                    continue
                if cl > 0:
                    out.append((d, cl))
    except OSError:
        return []
    return out


class MarketStructureEngine:
    """Three-source stitched PIT market structure engine (V3: Float Market-Cap Leaders + Dual Benchmarks)."""

    def __init__(
        self,
        *,
        project_root: Path | str,
        market_root: Path | str,
        f10_root: Path | str | None,
        stock_names: dict[str, str] | None = None,
        min_date: str = "2016-06-01",
        code_to_industry: dict[str, str] | None = None,
    ) -> None:
        self.project_root = Path(project_root)
        self.market_root = Path(market_root)
        self.f10_root = Path(f10_root) if f10_root else None
        self.supplement_dir = self.project_root / "data" / "cycle" / "supplement_bars"
        self.stock_names = dict(stock_names or {})
        self.min_date = min_date
        self._share_ref_cache: dict[str, float | None] = {}
        self._f10_periods: list[str] | None = None
        self.mcap_scale_flags: list[str] = []
        self.mcap_scale_methods: dict[str, int] = {}
        self._scale_lock = threading.Lock()
        self.mcap_scale_overrides: dict[str, float] = _load_scale_overrides(self.project_root)
        self.purity_params: dict[str, Any] = dict(load_purity_config(self.project_root).get("params") or DEFAULT_PURITY_PARAMS)
        self.code_to_industry: dict[str, str] = (
            dict(code_to_industry) if code_to_industry is not None else _load_code_to_industry(self.market_root)
        )

    def compute_all(
        self,
        tracks: dict[str, TrackDefinition],
        *,
        as_of_date: str | None = None,
        eval_dates: list[str] | None = None,
        use_playbook_priority: bool = False,
        bvps_pit: dict[str, list[tuple[str, float]]] | None = None,
    ) -> dict[str, Any]:
        """Load full stitched history once and compute dual-benchmark PIT metrics per track."""
        dates, bench_close, bench_ret = load_benchmark_series(
            market_root=self.market_root,
            as_of_date=as_of_date,
            min_date=self.min_date,
        )
        if len(dates) < 65:
            return {
                "dates": dates,
                "bench_close": bench_close,
                "bm_cap_lead_idx": np.array([], dtype=np.float64),
                "bm_ew_idx": np.array([], dtype=np.float64),
                "mkt_breadth60": 0.0,
                "stocks_loaded": 0,
                "eval_indices": [],
                "tracks": {},
            }
        date_to_idx = {d: i for i, d in enumerate(dates)}
        T = len(dates)

        d_dir = self.market_root / "d"
        market_codes = {
            p.stem
            for p in d_dir.glob("*.csv")
            if len(p.stem) == 6 and p.stem.isdigit() and not p.stem.startswith(_INDEX_PREFIXES)
        } if d_dir.exists() else set()
        supp_codes = {
            p.stem
            for p in self.supplement_dir.glob("*.csv")
            if len(p.stem) == 6 and p.stem.isdigit()
        } if self.supplement_dir.exists() else set()
        track_codes = {c for td in tracks.values() for c in td.codes}
        all_codes = sorted(market_codes | supp_codes | track_codes)

        def _load_one(code: str):
            ret_arr = np.full(T, np.nan, dtype=np.float64)
            amt_arr = np.zeros(T, dtype=np.float64)
            mcap_arr = np.full(T, np.nan, dtype=np.float64)
            raw_px_arr = np.full(T, np.nan, dtype=np.float64)
            has_bar = np.zeros(T, dtype=bool)
            last_f10_idx = -1

            # 1. Full QFQ price & float market cap history from f10/price (no 70KB truncation!)
            if self.f10_root:
                fp1 = self.f10_root / "price" / code / "price_history.csv"
                if fp1.exists():
                    last_f10_idx = self._overlay_f10_price(
                        fp1, date_to_idx, ret_arr, amt_arr, mcap_arr, has_bar,
                        code=code, raw_px_arr=raw_px_arr,
                    )

            # 2. Seam-free overlay from market/d (only for dates strictly after f10/price ends, or full if no f10)
            fp2 = d_dir / f"{code}.csv"
            if fp2.exists():
                self._overlay_tdx_csv(
                    fp2, date_to_idx, ret_arr, amt_arr, has_bar,
                    date_col_idx=0, close_idx=2, amt_idx=6, grow_idx=13,
                    min_idx=last_f10_idx + 1, raw_px_arr=raw_px_arr,
                )

            # 3. Private supplement bars (e.g. 688* STAR Market after 2026-05-06)
            fp3 = self.supplement_dir / f"{code}.csv"
            if fp3.exists():
                self._overlay_tdx_csv(
                    fp3, date_to_idx, ret_arr, amt_arr, has_bar,
                    date_col_idx=0, close_idx=4, amt_idx=6, grow_idx=7,
                    min_idx=last_f10_idx + 1, raw_px_arr=raw_px_arr,
                )

            if int(np.sum(has_bar)) < 30:
                return None
            r_clean = np.nan_to_num(ret_arr, nan=0.0)
            adj_px = np.cumprod(1.0 + r_clean)
            adj_px_masked = np.where(has_bar, adj_px, np.nan)
            # Smooth PIT float market cap (20d rolling median) and mark-to-market forward-fill after turnover ends
            mcap_med = pd.Series(mcap_arr).rolling(20, min_periods=3).median().to_numpy(dtype=np.float64, copy=True)
            last_mc = np.nan
            last_px = np.nan
            gap = 0
            for i in range(T):
                if not np.isnan(mcap_med[i]) and mcap_med[i] > 0:
                    last_mc = mcap_med[i]
                    last_px = adj_px[i]
                    gap = 0
                elif not np.isnan(last_mc) and gap < 220 and has_bar[i] and last_px > 0:
                    gap += 1
                    mcap_med[i] = last_mc * (adj_px[i] / last_px)
            return code, adj_px_masked, ret_arr, amt_arr, mcap_med, raw_px_arr

        with ThreadPoolExecutor(max_workers=12) as ex:
            loaded = [r for r in ex.map(_load_one, all_codes) if r is not None]

        if not loaded:
            return {
                "dates": dates,
                "bench_close": bench_close,
                "bm_cap_lead_idx": np.ones(T, dtype=np.float64),
                "bm_ew_idx": np.ones(T, dtype=np.float64),
                "mkt_breadth60": 0.0,
                "stocks_loaded": 0,
                "eval_indices": [],
                "tracks": {},
            }

        code_to_row = {r[0]: i for i, r in enumerate(loaded)}
        px_mat = np.vstack([r[1] for r in loaded])
        ret_mat = np.vstack([r[2] for r in loaded])
        amt_mat = np.vstack([r[3] for r in loaded])
        mcap_mat = np.vstack([r[4] for r in loaded])
        raw_px_mat = np.vstack([r[5] for r in loaded])

        px_ff = pd.DataFrame(px_mat.T).ffill(limit=10).to_numpy().T
        mcap_ff = pd.DataFrame(mcap_mat.T).ffill(limit=10).to_numpy().T
        raw_px_ff = pd.DataFrame(raw_px_mat.T).ffill(limit=10).to_numpy().T
        ma60_mat = pd.DataFrame(px_ff.T).rolling(60, min_periods=40).mean().to_numpy().T
        above_ma60_mat = (px_ff > ma60_mat) & (~np.isnan(px_mat))
        valid_mat = ~np.isnan(px_mat)
        amt20_mat = pd.DataFrame(amt_mat.T).rolling(20, min_periods=5).mean().to_numpy().T
        mkt_amt_20d = pd.Series(np.nansum(amt_mat, axis=0)).rolling(20, min_periods=5).sum().to_numpy()
        mkt_amt_5d = pd.Series(np.nansum(amt_mat, axis=0)).rolling(5, min_periods=3).sum().to_numpy()
        mkt_mcap_daily = np.nansum(mcap_ff, axis=0)
        mkt_mcap_20d = pd.Series(mkt_mcap_daily).rolling(20, min_periods=5).mean().to_numpy()
        mkt_mcap_5d = pd.Series(mkt_mcap_daily).rolling(5, min_periods=3).mean().to_numpy()
        mkt_breadth60 = np.divide(np.sum(above_ma60_mat, axis=0), np.maximum(1, np.sum(valid_mat, axis=0)))

        # V4.2: Strictly PIT PB matrix (unadjusted raw VWAP/close / PIT BVPS with avail_date <= dates[t])
        pb_mat: np.ndarray | None = None
        if bvps_pit:
            pb_mat = np.full((len(loaded), T), np.nan, dtype=np.float64)
            for row_i, rec in enumerate(loaded):
                series = bvps_pit.get(rec[0])
                if not series:
                    continue
                bv_row = np.full(T, np.nan, dtype=np.float64)
                n_ser = len(series)
                for k in range(n_ser):
                    av_d, bv_val = series[k]
                    if bv_val <= 0.05:
                        continue
                    s_t = bisect.bisect_left(dates, av_d)
                    e_t = bisect.bisect_left(dates, series[k + 1][0]) if (k + 1 < n_ser) else T
                    if s_t < e_t:
                        bv_row[s_t:e_t] = bv_val
                rp = raw_px_ff[row_i]
                ok = (~np.isnan(rp)) & (~np.isnan(bv_row)) & (rp > 0.0) & (bv_row > 0.05)
                if np.any(ok):
                    pb_v = np.divide(rp, bv_row, out=np.full(T, np.nan, dtype=np.float64), where=ok)
                    pb_mat[row_i] = np.where((pb_v >= 0.1) & (pb_v <= 100.0), pb_v, np.nan)

        # Pre-Pass (V4.1 Layer 2): market equal-weight return & per-industry return sums for LOO attribution
        mkt_ret_valid = ~np.isnan(ret_mat)
        mkt_ret_cnt = np.sum(mkt_ret_valid, axis=0)
        mkt_ew_ret = np.divide(
            np.nansum(ret_mat, axis=0),
            np.maximum(1, mkt_ret_cnt),
            out=np.zeros(T, dtype=np.float64),
            where=mkt_ret_cnt > 0,
        )
        ind_sum_map: dict[str, np.ndarray] = {}
        ind_cnt_map: dict[str, np.ndarray] = {}
        if self.code_to_industry:
            ind_rows: dict[str, list[int]] = {}
            for row_i, rec in enumerate(loaded):
                iname = self.code_to_industry.get(rec[0])
                if iname:
                    ind_rows.setdefault(iname, []).append(row_i)
            for iname, r_list in ind_rows.items():
                if len(r_list) < 3:
                    continue
                sub_ir = ret_mat[r_list, :]
                v_ir = ~np.isnan(sub_ir)
                ind_sum_map[iname] = np.sum(np.where(v_ir, sub_ir, 0.0), axis=0)
                ind_cnt_map[iname] = np.sum(v_ir, axis=0)

        if eval_dates:
            eval_indices = sorted({date_to_idx[d] for d in eval_dates if d in date_to_idx})
        else:
            eval_indices = [T - 1]
        eval_set = set(eval_indices)
        last_eval_t = eval_indices[-1] if eval_indices else (T - 1)

        # Pass 1: Build per-track CAP_LEAD (V4.1 purified 4-factor / industry mcap Top-5) and EW return series
        per_track_series: dict[str, dict[str, Any]] = {}
        p_params = self.purity_params
        corr_win = int(p_params.get("corr_window", 120))
        min_corr_obs = int(p_params.get("min_corr_obs", 45))
        min_corr_self = float(p_params.get("min_corr_self", 0.25))
        max_home_dom_gap = float(p_params.get("max_home_dom_gap", -0.15))
        home_dom_min_home = float(p_params.get("home_dom_min_home_corr", 0.35))
        core_demote_corr = float(p_params.get("core_demote_corr_self", 0.15))
        core_demote_gap = float(p_params.get("core_demote_gap", -0.25))

        for name, tdef in tracks.items():
            track_codes_loaded = [c for c in tdef.codes if c in code_to_row]
            idxs = [code_to_row[c] for c in track_codes_loaded]
            if len(idxs) < 3:
                continue
            n_tr = len(idxs)
            sub_ret = ret_mat[idxs, :]
            sub_amt = amt_mat[idxs, :]
            sub_amt20 = amt20_mat[idxs, :]
            sub_mcap = mcap_mat[idxs, :]
            sub_above60 = above_ma60_mat[idxs, :]
            sub_valid = valid_mat[idxs, :]

            core_set = set(getattr(tdef, "core_codes", None) or [])
            core_local = np.array([c in core_set for c in track_codes_loaded], dtype=bool)
            st_mask = np.array([is_st_or_delisting_name(self.stock_names.get(c)) for c in track_codes_loaded], dtype=bool)

            has_purity = bool(getattr(tdef, "has_purity_model", False))
            purity_arr: np.ndarray | None = None
            csi_wt_arr: np.ndarray | None = None
            corr_self: np.ndarray | None = None
            corr_home: np.ndarray | None = None
            peripheral_mask: np.ndarray | None = None

            if has_purity:
                p_map = getattr(tdef, "purity_scores", None) or {}
                w_map = getattr(tdef, "csi_weights", None) or {}
                z_map = getattr(tdef, "zygc_ratios", None) or {}
                purity_arr = np.array([float(p_map.get(c, 0.35)) for c in track_codes_loaded], dtype=np.float64)
                csi_wt_arr = np.array([float(w_map.get(c, 0.0)) for c in track_codes_loaded], dtype=np.float64)

                # Layer 2: Strictly PIT lagged 120D Leave-One-Out excess correlation attribution
                anchor_mask = core_local.copy()
                if int(anchor_mask.sum()) < 3:
                    top_a = np.argsort(-purity_arr, kind="stable")[: min(10, n_tr)]
                    anchor_mask = np.zeros(n_tr, dtype=bool)
                    anchor_mask[top_a] = True

                if int(anchor_mask.sum()) >= 3:
                    v_sub = ~np.isnan(sub_ret)
                    v_anc = v_sub & anchor_mask[:, None]
                    anc_sum = np.sum(np.where(v_anc, sub_ret, 0.0), axis=0)
                    anc_cnt = np.sum(v_anc, axis=0)
                    loo_sum = anc_sum[None, :] - np.where(v_anc, sub_ret, 0.0)
                    loo_cnt = anc_cnt[None, :] - v_anc.astype(np.int64)
                    anc_ret_loo = np.where(loo_cnt >= 2, loo_sum / np.maximum(1, loo_cnt), np.nan)

                    home_ret_loo = np.full((n_tr, T), np.nan, dtype=np.float64)
                    if ind_sum_map:
                        for li, code in enumerate(track_codes_loaded):
                            iname = self.code_to_industry.get(code)
                            if not iname or iname not in ind_sum_map:
                                continue
                            vi = v_sub[li, :]
                            hs = ind_sum_map[iname] - np.where(vi, sub_ret[li, :], 0.0)
                            hc = ind_cnt_map[iname] - vi.astype(np.int64)
                            home_ret_loo[li, :] = np.where(hc >= 2, hs / np.maximum(1, hc), np.nan)

                    exc_stock = sub_ret - mkt_ew_ret[None, :]
                    exc_anc = anc_ret_loo - mkt_ew_ret[None, :]
                    exc_home = home_ret_loo - mkt_ew_ret[None, :]
                    corr_self = _rolling_corr_lagged(exc_stock, exc_anc, window=corr_win, min_obs=min_corr_obs)
                    corr_home = _rolling_corr_lagged(exc_stock, exc_home, window=corr_win, min_obs=min_corr_obs)

                    has_s = ~np.isnan(corr_self)
                    has_h = ~np.isnan(corr_home)
                    gap = np.where(has_s & has_h, corr_self - corr_home, np.nan)
                    strong_zygc = np.array(
                        [
                            (z_map.get(c) is not None and float(z_map[c]) >= 0.25)
                            or (z_map.get(c) is None and float(p_map.get(c, 0.0)) >= 0.80)
                            for c in track_codes_loaded
                        ],
                        dtype=bool,
                    )

                    non_anc_periph = (
                        (~anchor_mask[:, None])
                        & (
                            (has_s & (corr_self < min_corr_self))
                            | (has_s & has_h & (corr_home > home_dom_min_home) & (gap < max_home_dom_gap))
                        )
                    )
                    anc_demote = (
                        anchor_mask[:, None]
                        & (~strong_zygc[:, None])
                        & has_s
                        & has_h
                        & (corr_self < core_demote_corr)
                        & (gap < core_demote_gap)
                    )
                    peripheral_mask = non_anc_periph | anc_demote

                    # Safety floor: never starve any day below min(5, valid_count) active stocks
                    for t_i in range(T):
                        v_day = sub_valid[:, t_i]
                        n_v = int(v_day.sum())
                        if n_v == 0:
                            continue
                        floor_k = min(5, n_v)
                        kept = v_day & (~peripheral_mask[:, t_i])
                        if int(kept.sum()) < floor_k:
                            v_idx = np.where(v_day)[0]
                            cs_v = np.nan_to_num(corr_self[v_idx, t_i], nan=-0.5)
                            key_v = cs_v + 0.5 * purity_arr[v_idx]
                            rescue = v_idx[np.argsort(-key_v, kind="stable")[:floor_k]]
                            peripheral_mask[rescue, t_i] = False

            # V4 / V4.1: per-day constituent cap (PIT)
            member = _member_mask(
                idxs,
                tdef,
                code_to_row,
                sub_mcap,
                purity_weights=purity_arr if has_purity else None,
                peripheral_mask=peripheral_mask if has_purity else None,
            )
            sub_mcap_ff = mcap_ff[idxs, :]
            sub_pb = pb_mat[idxs, :] if pb_mat is not None else None
            member_codes_by_t: dict[int, list[str]] = {}
            member_codes_latest: list[str] = []
            if member is not None:
                sub_ret = np.where(member, sub_ret, np.nan)
                sub_amt = np.where(member, sub_amt, 0.0)
                sub_amt20 = np.where(member, sub_amt20, np.nan)
                sub_mcap = np.where(member, sub_mcap, np.nan)
                sub_mcap_ff = np.where(member, sub_mcap_ff, np.nan)
                if sub_pb is not None:
                    sub_pb = np.where(member, sub_pb, np.nan)
                sub_above60 = sub_above60 & member
                sub_valid = sub_valid & member
                for te in eval_indices:
                    member_codes_by_t[te] = [track_codes_loaded[i] for i in np.where(member[:, te])[0]]
                member_codes_latest = member_codes_by_t.get(last_eval_t, [])
            else:
                for te in eval_indices:
                    member_codes_by_t[te] = list(track_codes_loaded)
                member_codes_latest = list(track_codes_loaded)

            # Safe nanmean without RuntimeWarning on all-NaN columns
            valid_counts = np.sum(~np.isnan(sub_ret), axis=0)
            ew_ret = np.divide(
                np.nansum(sub_ret, axis=0),
                np.maximum(1, valid_counts),
                out=np.zeros(T, dtype=np.float64),
                where=valid_counts > 0,
            )
            ew_idx = np.cumprod(1.0 + ew_ret)

            pb_idxs = [code_to_row[c] for c in tdef.priority_leader_codes if c in code_to_row] if use_playbook_priority else []
            k_lead = min(5, max(3, n_tr // 5))
            # Legacy V4 D7 watched leader clamp applies only when V4.1 purity model is not active
            use_core_leaders = (not has_purity) and tdef.source_kind == "watched" and int(core_local.sum()) >= 3
            lead_ret = np.zeros(T, dtype=np.float64)
            tail_ret = np.zeros(T, dtype=np.float64)
            latest_leader_codes: list[str] = []
            latest_leader_scores: dict[str, float] = {}
            leader_codes_by_t: dict[int, list[str]] = {}

            for t in range(1, T):
                r_t = sub_ret[:, t]
                ok = ~np.isnan(r_t)
                if int(ok.sum()) < 2:
                    continue
                ok_idx = np.where(ok)[0]
                lead_order, score_map = _rank_leaders_at_day(
                    t=t,
                    tdef=tdef,
                    ok_idx=ok_idx,
                    sub_mcap=sub_mcap,
                    sub_amt20=sub_amt20,
                    st_mask=st_mask,
                    core_local=core_local,
                    use_core_leaders=use_core_leaders,
                    k_lead=k_lead,
                    purity_arr=purity_arr,
                    csi_wt_arr=csi_wt_arr,
                    corr_self=corr_self,
                    peripheral_mask=peripheral_mask,
                    params=p_params,
                )
                if t in eval_set:
                    leader_codes_by_t[t] = [track_codes_loaded[i] for i in lead_order[:5]]

                # For tail return, keep a full size-ordered view across all ok_idx
                mc_prev_all = sub_mcap[ok_idx, t - 1]
                has_mc_all = ~np.isnan(mc_prev_all) & (mc_prev_all > 0)
                if int(has_mc_all.sum()) >= min(k_lead, len(ok_idx)):
                    rk_all = np.where(has_mc_all, mc_prev_all, -1.0)
                else:
                    rk_all = np.nan_to_num(sub_amt20[ok_idx, t - 1], nan=0.0)
                size_order = ok_idx[np.argsort(rk_all, kind="stable")[::-1]]

                if len(pb_idxs) >= 3:
                    pb_r = ret_mat[pb_idxs, t]
                    pb_ok = pb_r[~np.isnan(pb_r)]
                    lead_ret[t] = float(np.mean(pb_ok)) if len(pb_ok) >= 2 else float(np.mean(r_t[lead_order[:min(k_lead, len(lead_order))]]))
                else:
                    lead_ret[t] = float(np.mean(r_t[lead_order[:min(k_lead, len(lead_order))]]))
                tail_slice = size_order[len(size_order) // 2:] if len(size_order) >= 4 else size_order
                tail_ret[t] = float(np.mean(r_t[tail_slice]))

            # Compute exact latest-date leader ranking (allowing 1-day suspended leaders via px_ff)
            if last_eval_t >= 1:
                px_ok_last = ~np.isnan(px_ff[idxs, last_eval_t])
                if member is not None:
                    px_ok_last = px_ok_last & member[:, last_eval_t]
                ok_last = np.where(px_ok_last)[0]
                if has_purity and len(ok_last) >= 2:
                    lo_last, sm_last = _rank_leaders_at_day(
                        t=last_eval_t,
                        tdef=tdef,
                        ok_idx=ok_last,
                        sub_mcap=mcap_ff[idxs, :],
                        sub_amt20=amt20_mat[idxs, :],
                        st_mask=st_mask,
                        core_local=core_local,
                        use_core_leaders=False,
                        k_lead=5,
                        purity_arr=purity_arr,
                        csi_wt_arr=csi_wt_arr,
                        corr_self=corr_self,
                        peripheral_mask=peripheral_mask,
                        params=p_params,
                    )
                    latest_leader_codes = [track_codes_loaded[i] for i in lo_last[:5]]
                    latest_leader_scores = {track_codes_loaded[i]: round(sm_last.get(int(i), 0.0), 1) for i in lo_last[:5]}
                    if latest_leader_codes:
                        leader_codes_by_t[last_eval_t] = list(latest_leader_codes)
                elif (not has_purity) and (last_eval_t not in leader_codes_by_t) and len(ok_last) >= 2:
                    lo_last, _ = _rank_leaders_at_day(
                        t=last_eval_t,
                        tdef=tdef,
                        ok_idx=ok_last,
                        sub_mcap=mcap_ff[idxs, :],
                        sub_amt20=amt20_mat[idxs, :],
                        st_mask=st_mask,
                        core_local=core_local,
                        use_core_leaders=use_core_leaders,
                        k_lead=5,
                        purity_arr=None,
                        csi_wt_arr=None,
                        corr_self=None,
                        peripheral_mask=None,
                        params=p_params,
                    )
                    leader_codes_by_t[last_eval_t] = [track_codes_loaded[i] for i in lo_last[:5]]

            # Latest-date correlation lookup & blocked mega-cap audit summary
            corr_self_latest: dict[str, float] = {}
            corr_home_latest: dict[str, float] = {}
            blocked_items: list[dict[str, Any]] = []
            if has_purity:
                if corr_self is not None:
                    for li, c in enumerate(track_codes_loaded):
                        vs = corr_self[li, last_eval_t]
                        if not np.isnan(vs):
                            corr_self_latest[c] = round(float(vs), 3)
                if corr_home is not None:
                    for li, c in enumerate(track_codes_loaded):
                        vh = corr_home[li, last_eval_t]
                        if not np.isnan(vh):
                            corr_home_latest[c] = round(float(vh), 3)
                seen_bl: set[str] = set()
                for c in getattr(tdef, "excluded_codes", None) or []:
                    r_idx = code_to_row.get(c)
                    if r_idx is None or c in seen_bl:
                        continue
                    seen_bl.add(c)
                    mc_yi = float(mcap_ff[r_idx, last_eval_t]) / 1e8 if not np.isnan(mcap_ff[r_idx, last_eval_t]) else 0.0
                    blocked_items.append({
                        "code": c,
                        "name": self.stock_names.get(c, c),
                        "mcap_yi": round(mc_yi, 1),
                        "reason": "blacklist_or_zygc",
                    })
                if peripheral_mask is not None:
                    for li in np.where(peripheral_mask[:, last_eval_t])[0]:
                        c = track_codes_loaded[li]
                        if c in seen_bl:
                            continue
                        seen_bl.add(c)
                        r_idx = idxs[li]
                        mc_yi = float(mcap_ff[r_idx, last_eval_t]) / 1e8 if not np.isnan(mcap_ff[r_idx, last_eval_t]) else 0.0
                        blocked_items.append({
                            "code": c,
                            "name": self.stock_names.get(c, c),
                            "mcap_yi": round(mc_yi, 1),
                            "reason": "corr_gate",
                            "corr_self": corr_self_latest.get(c),
                            "corr_home": corr_home_latest.get(c),
                        })
                blocked_items.sort(key=lambda x: float(x.get("mcap_yi") or 0.0), reverse=True)

            purity_summary = {
                "mode": "purity_v41" if has_purity else "standard_industry",
                "raw_pool_count": int(getattr(tdef, "raw_pool_count", 0) or len(tdef.codes)),
                "candidate_count": n_tr,
                "purified_count": len(member_codes_latest),
                "peripheral_blocked_count": int(peripheral_mask[:, last_eval_t].sum()) if peripheral_mask is not None else 0,
                "static_excluded_count": len(getattr(tdef, "excluded_codes", None) or []),
                "zygc_covered_count": len(getattr(tdef, "zygc_ratios", None) or {}),
                "csi_covered_count": len(getattr(tdef, "csi_weights", None) or {}),
                "blocked_mega_caps": blocked_items[:5],
            }

            cap_lead_idx = np.cumprod(1.0 + lead_ret)
            sec_amt_20d = pd.Series(np.sum(sub_amt, axis=0)).rolling(20, min_periods=5).sum().to_numpy()
            sec_amt_5d = pd.Series(np.sum(sub_amt, axis=0)).rolling(5, min_periods=3).sum().to_numpy()
            share_20d = np.divide(sec_amt_20d, mkt_amt_20d, out=np.zeros(T), where=mkt_amt_20d > 0)
            share_5d = np.divide(sec_amt_5d, mkt_amt_5d, out=np.zeros(T), where=mkt_amt_5d > 0)
            # V4.2: Market-cap-adjusted relative turnover crowding (eliminates secular market-cap expansion bias)
            sec_mcap_20d = pd.Series(np.nansum(sub_mcap_ff, axis=0)).rolling(20, min_periods=5).mean().to_numpy()
            sec_mcap_5d = pd.Series(np.nansum(sub_mcap_ff, axis=0)).rolling(5, min_periods=3).mean().to_numpy()
            mcap_share_20d = np.divide(
                sec_mcap_20d, mkt_mcap_20d,
                out=np.full(T, np.nan, dtype=np.float64),
                where=(mkt_mcap_20d > 0) & (sec_mcap_20d > 0),
            )
            mcap_share_5d = np.divide(
                sec_mcap_5d, mkt_mcap_5d,
                out=np.full(T, np.nan, dtype=np.float64),
                where=(mkt_mcap_5d > 0) & (sec_mcap_5d > 0),
            )
            rel_turn_20d = np.divide(
                share_20d, mcap_share_20d,
                out=np.full(T, np.nan, dtype=np.float64),
                where=(~np.isnan(mcap_share_20d)) & (mcap_share_20d > 1e-6),
            )
            rel_turn_5d = np.divide(
                share_5d, mcap_share_5d,
                out=np.full(T, np.nan, dtype=np.float64),
                where=(~np.isnan(mcap_share_5d)) & (mcap_share_5d > 1e-6),
            )

            # V4.2: PIT sector median PB series
            pb_med: np.ndarray | None = None
            pb_cnt: np.ndarray | None = None
            if sub_pb is not None:
                pb_cnt = np.sum(~np.isnan(sub_pb), axis=0)
                pb_med = np.full(T, np.nan, dtype=np.float64)
                ok_pb_cols = pb_cnt >= 3
                if np.any(ok_pb_cols):
                    pb_med[ok_pb_cols] = np.nanmedian(sub_pb[:, ok_pb_cols], axis=0)

            breadth60 = np.divide(np.sum(sub_above60, axis=0), np.maximum(1, np.sum(sub_valid, axis=0)))

            per_track_series[name] = {
                "tdef": tdef,
                "ew_ret": ew_ret,
                "ew_idx": ew_idx,
                "lead_ret": lead_ret,
                "cap_lead_idx": cap_lead_idx,
                "tail_ret": tail_ret,
                "share_20d": share_20d,
                "share_5d": share_5d,
                "rel_turn_20d": rel_turn_20d,
                "rel_turn_5d": rel_turn_5d,
                "mcap_share_20d": mcap_share_20d,
                "pb_med": pb_med,
                "pb_cnt": pb_cnt,
                "breadth60": breadth60,
                "member_codes": member_codes_latest,
                "member_codes_by_t": member_codes_by_t,
                "leader_codes_by_t": leader_codes_by_t,
                "latest_leader_codes": latest_leader_codes,
                "latest_leader_scores": latest_leader_scores,
                "corr_self_latest": corr_self_latest,
                "corr_home_latest": corr_home_latest,
                "purity_summary": purity_summary,
            }

        # Pass 2 (V4.2): Build Cross-Sectional Benchmarks STRICTLY from mutually exclusive standard industries
        # (prevents overlapping thematic chains & watched tracks from double-counting tech/AI beta into benchmark)
        ind_series = [v for v in per_track_series.values() if v["tdef"].source_kind == "industry"]
        bm_pool = ind_series if len(ind_series) >= 5 else list(per_track_series.values())
        bm_mode = "standard_industries_only" if len(ind_series) >= 5 else "all_tracks_fallback"
        if bm_pool:
            all_ld_ret = np.vstack([v["lead_ret"] for v in bm_pool])
            all_ew_ret = np.vstack([v["ew_ret"] for v in bm_pool])
            bm_cap_lead_ret = np.nanmean(all_ld_ret, axis=0)
            bm_ew_ret = np.nanmean(all_ew_ret, axis=0)
        else:
            bm_cap_lead_ret = np.zeros(T, dtype=np.float64)
            bm_ew_ret = np.zeros(T, dtype=np.float64)
        bm_cap_lead_idx = np.cumprod(1.0 + np.nan_to_num(bm_cap_lead_ret, nan=0.0))
        bm_ew_idx = np.cumprod(1.0 + np.nan_to_num(bm_ew_ret, nan=0.0))

        # Pass 3: Compute snapshots for requested evaluation indices
        track_results: dict[str, dict[str, Any]] = {}
        for name, ser in per_track_series.items():
            tdef = ser["tdef"]
            rel_lead_idx = np.divide(ser["cap_lead_idx"], np.maximum(1e-9, bm_cap_lead_idx))
            snapshots_by_t: dict[int, dict[str, Any]] = {}
            for t in eval_indices:
                if t < 25:
                    continue
                m = _calc_metrics_at(
                    t=t,
                    dates=dates,
                    bench_close=bench_close,
                    bench_ret=bench_ret,
                    bm_cap_lead_idx=bm_cap_lead_idx,
                    bm_cap_lead_ret=bm_cap_lead_ret,
                    bm_ew_idx=bm_ew_idx,
                    ew_idx=ser["ew_idx"],
                    ew_ret=ser["ew_ret"],
                    cap_lead_idx=ser["cap_lead_idx"],
                    rel_lead_idx=rel_lead_idx,
                    lead_ret=ser["lead_ret"],
                    tail_ret=ser["tail_ret"],
                    share_20d=ser["share_20d"],
                    share_5d=ser["share_5d"],
                    rel_turn_20d=ser["rel_turn_20d"],
                    rel_turn_5d=ser["rel_turn_5d"],
                    mcap_share_20d=ser["mcap_share_20d"],
                    pb_med=ser["pb_med"],
                    pb_cnt=ser["pb_cnt"],
                    breadth60=ser["breadth60"],
                    mkt_breadth60=mkt_breadth60,
                )
                if t == eval_indices[-1]:
                    m["core_leaders"] = _build_leader_details(
                        t=t,
                        codes=ser.get("member_codes") or tdef.codes,
                        priority_codes=(list(getattr(tdef, "core_codes", None) or []) if (tdef.source_kind == "watched" and not getattr(tdef, "has_purity_model", False)) else (tdef.priority_leader_codes if use_playbook_priority else [])),
                        code_to_row=code_to_row,
                        px_ff=px_ff,
                        amt20_mat=amt20_mat,
                        mcap_mat=mcap_ff,
                        bm_cap_lead_idx=bm_cap_lead_idx,
                        stock_names=self.stock_names,
                        tdef=tdef,
                        pre_ranked_codes=ser.get("latest_leader_codes") or None,
                        leader_scores=ser.get("latest_leader_scores") or None,
                        corr_self_map=ser.get("corr_self_latest") or None,
                        corr_home_map=ser.get("corr_home_latest") or None,
                    )
                    m["purity_summary"] = ser.get("purity_summary") or {}
                snapshots_by_t[t] = m

            track_results[name] = {
                "member_codes": ser.get("member_codes") or [],
                "member_codes_by_t": ser.get("member_codes_by_t") or {},
                "leader_codes_by_t": ser.get("leader_codes_by_t") or {},
                "purity_summary": ser.get("purity_summary") or {},
                "cap_lead_idx": ser["cap_lead_idx"],
                "ew_idx": ser["ew_idx"],
                "snapshots": snapshots_by_t,
                "latest": snapshots_by_t.get(eval_indices[-1], {}) if eval_indices else {},
            }

        return {
            "dates": dates,
            "bench_close": bench_close,
            "bm_cap_lead_idx": bm_cap_lead_idx,
            "bm_ew_idx": bm_ew_idx,
            "benchmark_mode": bm_mode,
            "benchmark_track_count": len(bm_pool),
            "mkt_breadth60": float(mkt_breadth60[-1]) if T else 0.0,
            "stocks_loaded": len(loaded),
            "eval_indices": eval_indices,
            "tracks": track_results,
            "mcap_scale_flags": sorted(set(self.mcap_scale_flags)),
            "mcap_scale_methods": dict(self.mcap_scale_methods),
        }

    def _share_ref_for(self, code: str) -> float | None:
        """Latest available registered share capital (实收资本) for unit disambiguation only.

        Used solely to decide a per-file constant (turnover unit 1 vs 100); never used as a
        time-series value, so using the most recent balance sheet introduces no PIT leakage.
        """
        if code in self._share_ref_cache:
            return self._share_ref_cache[code]
        val: float | None = None
        if self.f10_root:
            for per in self._f10_periods_desc():
                fp = self.f10_root / per / code / "balance.csv"
                if not fp.exists():
                    continue
                try:
                    with fp.open("r", encoding="utf-8-sig", errors="ignore", newline="") as fh:
                        row = next(csv.DictReader(fh), None)
                except OSError:
                    row = None
                if not row:
                    continue
                for key in ("实收资本(或股本)", "股本", "实收资本"):
                    raw = row.get(key)
                    try:
                        num = float(raw) if raw not in (None, "") else None
                    except ValueError:
                        num = None
                    if num and num > 0:
                        val = num
                        break
                if val:
                    break
        self._share_ref_cache[code] = val
        return val

    def _f10_periods_desc(self) -> list[str]:
        if self._f10_periods is None:
            periods: list[str] = []
            if self.f10_root and self.f10_root.exists():
                for p in self.f10_root.iterdir():
                    name = p.name
                    if p.is_dir() and len(name) >= 7 and name[:4].isdigit() and name[4] == "_":
                        periods.append(name)
            order = {"Q1": 1, "Q2": 2, "Q3": 3, "annual": 4}
            periods.sort(key=lambda s: (int(s[:4]), order.get(s[5:], 0)), reverse=True)
            self._f10_periods = periods[:6]
        return self._f10_periods

    def _decide_turnover_scale(self, code: str, samples: list[tuple[int, float, float, float]], max_to: float) -> tuple[float, str]:
        """Return (scale, method). scale=100 means turnover is in percent, 1 means decimal ratio.

        Order (V4 D2):
          0. manual override (configs/mcap_scale_overrides.json)
          1. max(turnover) > 1.0 -> percent (a decimal ratio cannot exceed 1.0)
          2. compare both candidate caps with vwap x registered capital (ratio in [0.05, 2.0])
          3. median daily turnover plausibility ([0.05%, 8%])
          4. unresolved -> legacy rule, flagged
        """
        ov = self.mcap_scale_overrides.get(code)
        if ov in (1, 100, 1.0, 100.0):
            return float(ov), "override"
        if max_to > 1.0:
            return 100.0, "max_gt_1"
        recent = samples[-20:]
        share = self._share_ref_for(code)
        if share and len(recent) >= 5:
            r1: list[float] = []
            r100: list[float] = []
            for _, am, vol, to in recent:
                if vol <= 0 or to <= 0:
                    continue
                vwap = am / vol
                base = vwap * share
                if base <= 0:
                    continue
                r1.append((am / to) / base)
                r100.append((am / (to / 100.0)) / base)
            if r1:
                m1 = float(np.median(r1))
                m100 = float(np.median(r100))
                ok1 = 0.05 <= m1 <= 2.0
                ok100 = 0.05 <= m100 <= 2.0
                if ok1 != ok100:
                    return (1.0 if ok1 else 100.0), "share_ref"
        tail = [to for _, _, _, to in samples[-250:]]
        if tail:
            med = float(np.median(tail))
            ok1 = 0.05 <= med * 100.0 <= 8.0
            ok100 = 0.05 <= med <= 8.0
            if ok1 != ok100:
                return (1.0 if ok1 else 100.0), "turnover_median"
        with self._scale_lock:
            self.mcap_scale_flags.append(code)
        return 1.0, "unresolved"

    def _overlay_f10_price(
        self,
        fp: Path,
        date_to_idx: dict[str, int],
        ret_arr: np.ndarray,
        amt_arr: np.ndarray,
        mcap_arr: np.ndarray,
        has_bar: np.ndarray,
        code: str = "",
        raw_px_arr: np.ndarray | None = None,
    ) -> int:
        """Read full QFQ history and compute PIT float market cap (V4 D2).

        - Price for market cap uses the unadjusted daily VWAP (amount / volume), never the QFQ close.
        - 9-col files (with outstanding_share): mcap = vwap x outstanding_share.
        - 8-col files: mcap = amount / turnover_ratio, with the turnover unit decided once per file.
        """
        try:
            lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return -1
        if len(lines) < 2:
            return -1

        hdr = [h.strip() for h in lines[0].lstrip("\ufeff").split(",")]

        def _col_idx(names: tuple[str, ...], default: int) -> int:
            for nm in names:
                if nm in hdr:
                    return hdr.index(nm)
            return default

        d_col = _col_idx(("date", "datetime", "日期"), 0)
        cl_col = _col_idx(("close", "收盘"), 4)
        vol_col = _col_idx(("volume", "vol", "成交量"), 5)
        am_col = _col_idx(("amount", "成交额"), 6)
        os_col = _col_idx(("outstanding_share", "流通股本"), -1)
        to_col = _col_idx(("turnover", "换手率"), 7 if len(hdr) == 8 else -1)

        prev_c: float | None = None
        prev_idx: int | None = None
        last_idx = -1
        to_samples: list[tuple[int, float, float, float]] = []
        max_to = 0.0

        def _num(ps: list[str], col: int) -> float:
            if 0 <= col < len(ps) and ps[col]:
                return float(ps[col])
            return 0.0

        for ln in lines[1:]:
            ps = ln.split(",")
            if len(ps) <= max(d_col, cl_col, am_col):
                continue
            idx = date_to_idx.get(ps[d_col][:10])
            if idx is None:
                continue
            try:
                cl = float(ps[cl_col])
                am = _num(ps, am_col)
                vol = _num(ps, vol_col)
                to_raw = _num(ps, to_col)
                os_raw = _num(ps, os_col)
            except ValueError:
                continue
            if cl <= 0:
                continue
            has_bar[idx] = True
            amt_arr[idx] = max(0.0, am)
            if raw_px_arr is not None and am > 0.0 and vol > 0.0:
                raw_px_arr[idx] = am / vol
            if am > 0.0 and vol > 0.0 and os_raw > 0.0:
                mcap_arr[idx] = (am / vol) * os_raw
            elif to_raw > 0.0 and am > 0.0 and os_col < 0:
                to_samples.append((idx, am, vol, to_raw))
                if to_raw > max_to:
                    max_to = to_raw
            if prev_c is not None and prev_idx is not None and idx - prev_idx <= 10:
                r = cl / prev_c - 1.0
                if abs(r) <= 0.31:
                    ret_arr[idx] = r
            prev_c, prev_idx = cl, idx
            if idx > last_idx:
                last_idx = idx

        if to_samples:
            vol_samples = [s for s in to_samples if s[2] > 0.0]
            scale, method = self._decide_turnover_scale(code or fp.parent.name, vol_samples or to_samples, max_to)
            with self._scale_lock:
                self.mcap_scale_methods[method] = self.mcap_scale_methods.get(method, 0) + 1
            for idx, am, _vol, to_raw in to_samples:
                to_ratio = to_raw / scale
                if to_ratio >= 1e-5:
                    mcap_arr[idx] = am / to_ratio
        return last_idx

    @staticmethod
    def _overlay_tdx_csv(
        fp: Path,
        date_to_idx: dict[str, int],
        ret_arr: np.ndarray,
        amt_arr: np.ndarray,
        has_bar: np.ndarray,
        *,
        date_col_idx: int,
        close_idx: int,
        amt_idx: int,
        grow_idx: int,
        min_idx: int = 0,
        raw_px_arr: np.ndarray | None = None,
    ) -> None:
        try:
            lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return
        for ln in lines[1:]:
            ps = ln.split(",")
            if len(ps) <= max(date_col_idx, close_idx, amt_idx, grow_idx):
                continue
            idx = date_to_idx.get(ps[date_col_idx][:10])
            if idx is None or idx < min_idx:
                continue
            try:
                cl = float(ps[close_idx])
                am = float(ps[amt_idx]) if ps[amt_idx] else 0.0
                gr = float(ps[grow_idx]) if ps[grow_idx] else None
            except ValueError:
                continue
            if cl <= 0:
                continue
            has_bar[idx] = True
            amt_arr[idx] = max(0.0, am)
            if raw_px_arr is not None:
                raw_px_arr[idx] = cl
            if gr is not None and abs(gr) <= 0.31:
                ret_arr[idx] = gr


def _calc_metrics_at(
    *,
    t: int,
    dates: list[str],
    bench_close: np.ndarray,
    bench_ret: np.ndarray,
    bm_cap_lead_idx: np.ndarray,
    bm_cap_lead_ret: np.ndarray,
    bm_ew_idx: np.ndarray,
    ew_idx: np.ndarray,
    ew_ret: np.ndarray,
    cap_lead_idx: np.ndarray,
    lead_ret: np.ndarray,
    tail_ret: np.ndarray,
    share_20d: np.ndarray,
    share_5d: np.ndarray,
    breadth60: np.ndarray,
    mkt_breadth60: np.ndarray,
    rel_lead_idx: np.ndarray | None = None,
    rel_turn_20d: np.ndarray | None = None,
    rel_turn_5d: np.ndarray | None = None,
    mcap_share_20d: np.ndarray | None = None,
    pb_med: np.ndarray | None = None,
    pb_cnt: np.ndarray | None = None,
) -> dict[str, Any]:
    t10 = max(0, t - 10)
    t20 = max(0, t - 20)
    t60 = max(0, t - 60)
    t70 = max(0, t - 70)
    t120 = max(0, t - 120)

    # 3-year (~750d) & 5-year (~1250d) PIT absolute and relative price position
    px_win = cap_lead_idx[max(0, t - 750):t + 1]
    px_pct_3y = float(np.mean(px_win <= cap_lead_idx[t]))
    px_win_5y = cap_lead_idx[max(0, t - 1250):t + 1]
    abs_px_pct_5y = float(np.mean(px_win_5y <= cap_lead_idx[t]))
    if rel_lead_idx is None:
        rel_lead_idx = np.divide(cap_lead_idx, np.maximum(1e-9, bm_cap_lead_idx))
    rel_win_3y = rel_lead_idx[max(0, t - 750):t + 1]
    rel_px_pct_3y = float(np.mean(rel_win_3y <= rel_lead_idx[t]))
    rel_win_5y = rel_lead_idx[max(0, t - 1250):t + 1]
    rel_px_pct_5y = float(np.mean(rel_win_5y <= rel_lead_idx[t]))

    win_1y = cap_lead_idx[max(0, t - 250):t + 1]
    dd_1y = 1.0 - float(cap_lead_idx[t]) / float(np.max(win_1y))

    # Raw turnover share crowding + V4.2 market-cap-adjusted relative turnover crowding
    sh_win_3y = share_20d[max(0, t - 750):t + 1]
    raw_crowd_pct_3y = float(np.mean(sh_win_3y <= share_20d[t]))
    sh_win_250 = share_5d[max(0, t - 250):t + 1]
    raw_crowd_pct_250d = float(np.mean(sh_win_250 <= share_5d[t]))

    rel_crowd_pct_3y: float | None = None
    if rel_turn_20d is not None and not np.isnan(rel_turn_20d[t]):
        rt_w3 = rel_turn_20d[max(0, t - 750):t + 1]
        rt_w3 = rt_w3[~np.isnan(rt_w3)]
        if len(rt_w3) >= 30:
            rel_crowd_pct_3y = float(np.mean(rt_w3 <= rel_turn_20d[t]))
    crowd_pct_3y = rel_crowd_pct_3y if rel_crowd_pct_3y is not None else raw_crowd_pct_3y

    rel_crowd_pct_250d: float | None = None
    if rel_turn_5d is not None and not np.isnan(rel_turn_5d[t]):
        rt_w1 = rel_turn_5d[max(0, t - 250):t + 1]
        rt_w1 = rt_w1[~np.isnan(rt_w1)]
        if len(rt_w1) >= 20:
            rel_crowd_pct_250d = float(np.mean(rt_w1 <= rel_turn_5d[t]))
    crowd_pct_250d = rel_crowd_pct_250d if rel_crowd_pct_250d is not None else raw_crowd_pct_250d

    med_sh = float(np.median(sh_win_250)) if len(sh_win_250) else 1e-6
    vol_wakeup = float(share_5d[t]) / max(1e-6, med_sh)
    rel_turnover_ratio = (
        round(float(rel_turn_20d[t]), 3)
        if (rel_turn_20d is not None and not np.isnan(rel_turn_20d[t]))
        else None
    )
    mcap_share_pct = (
        round(float(mcap_share_20d[t]) * 100.0, 3)
        if (mcap_share_20d is not None and not np.isnan(mcap_share_20d[t]))
        else None
    )

    # V4.2 PIT 5-year PB valuation percentile
    pb_median: float | None = None
    pb_pct_5y: float | None = None
    pb_sample_count = 0
    if pb_med is not None and not np.isnan(pb_med[t]):
        pb_median = round(float(pb_med[t]), 2)
        pb_sample_count = int(pb_cnt[t]) if pb_cnt is not None else 0
        pb_w5 = pb_med[max(0, t - 1250):t + 1]
        pb_w5 = pb_w5[~np.isnan(pb_w5)]
        if len(pb_w5) >= 60:
            pb_pct_5y = round(float(np.mean(pb_w5 <= pb_med[t])), 4)

    # Dual-benchmark relative strength:
    # 1) Primary: Top-5 Float Market-Cap Leaders vs Cross-Sectional Top-5 Cap Leaders Benchmark (style-neutral)
    rs20_vs_lead = (cap_lead_idx[t] / cap_lead_idx[t20] - 1.0) - (bm_cap_lead_idx[t] / bm_cap_lead_idx[t20] - 1.0)
    rs60_vs_lead = (cap_lead_idx[t] / cap_lead_idx[t60] - 1.0) - (bm_cap_lead_idx[t] / bm_cap_lead_idx[t60] - 1.0)
    rs120_vs_lead = (cap_lead_idx[t] / cap_lead_idx[t120] - 1.0) - (bm_cap_lead_idx[t] / bm_cap_lead_idx[t120] - 1.0)
    rs60_prev = (cap_lead_idx[t10] / cap_lead_idx[t70] - 1.0) - (bm_cap_lead_idx[t10] / bm_cap_lead_idx[t70] - 1.0)
    rs60_slope = rs60_vs_lead - rs60_prev

    # 2) Equal-Weight vs Cross-Sectional EW Benchmark
    rs20_vs_ew = (ew_idx[t] / ew_idx[t20] - 1.0) - (bm_ew_idx[t] / bm_ew_idx[t20] - 1.0)
    rs60_vs_ew = (ew_idx[t] / ew_idx[t60] - 1.0) - (bm_ew_idx[t] / bm_ew_idx[t60] - 1.0)

    # 3) CSI300 Reference Excess
    rs20_vs_csi300 = (cap_lead_idx[t] / cap_lead_idx[t20] - 1.0) - (bench_close[t] / bench_close[t20] - 1.0)
    rs60_vs_csi300 = (cap_lead_idx[t] / cap_lead_idx[t60] - 1.0) - (bench_close[t] / bench_close[t60] - 1.0)

    tail_rs20 = float(np.sum(tail_ret[max(0, t - 19):t + 1]) - np.sum(bm_cap_lead_ret[max(0, t - 19):t + 1]))

    # Telemetry only (NOT used as entry score in V3!)
    b20 = bench_ret[max(0, t - 19):t + 1]
    s20 = lead_ret[max(0, t - 19):t + 1]
    down_mask = b20 < -0.003
    down_win = float(np.mean(s20[down_mask] > b20[down_mask])) if int(np.sum(down_mask)) >= 3 else 0.5

    # Win weeks over trailing 8 weeks strictly vs style-neutral cross-sectional leader benchmark
    win_weeks = 0
    for w in range(8):
        ei = t - w * 5
        si = ei - 5
        if si >= 0 and (cap_lead_idx[ei] / cap_lead_idx[si] - 1.0) > (bm_cap_lead_idx[ei] / bm_cap_lead_idx[si] - 1.0):
            win_weeks += 1

    b60 = float(breadth60[t])
    rel_b60 = b60 - float(mkt_breadth60[t])

    return {
        "date": dates[t],
        "px_pct_3y": round(px_pct_3y, 4),
        "abs_px_pct_5y": round(abs_px_pct_5y, 4),
        "rel_px_pct_3y": round(rel_px_pct_3y, 4),
        "rel_px_pct_5y": round(rel_px_pct_5y, 4),
        "pb_median": pb_median,
        "pb_pct_5y": pb_pct_5y,
        "pb_sample_count": pb_sample_count,
        "dd_1y": round(dd_1y, 4),
        "crowd_pct_3y": round(crowd_pct_3y, 4),
        "raw_crowd_pct_3y": round(raw_crowd_pct_3y, 4),
        "rel_crowd_pct_3y": round(rel_crowd_pct_3y, 4) if rel_crowd_pct_3y is not None else None,
        "crowd_pct_250d": round(crowd_pct_250d, 4),
        "raw_crowd_pct_250d": round(raw_crowd_pct_250d, 4),
        "rel_turnover_ratio": rel_turnover_ratio,
        "mcap_share_pct": mcap_share_pct,
        "vol_wakeup_ratio": round(vol_wakeup, 3),
        "turnover_share_pct": round(float(share_20d[t]) * 100.0, 3),
        # Primary style-neutral RS (Top-5 Market-Cap Leaders vs all tracks' Top-5 Leaders)
        "rs20_vs_lead": round(float(rs20_vs_lead), 4),
        "rs60_vs_lead": round(float(rs60_vs_lead), 4),
        "rs120_vs_lead": round(float(rs120_vs_lead), 4),
        "rs20_vs_ew": round(float(rs20_vs_ew), 4),
        "rs60_vs_ew": round(float(rs60_vs_ew), 4),
        "rs20_vs_csi300": round(float(rs20_vs_csi300), 4),
        "rs60_vs_csi300": round(float(rs60_vs_csi300), 4),
        # Backward-compatible aliases (anchored to style-neutral cap_lead excess)
        "rs20": round(float(rs20_vs_lead), 4),
        "rs60": round(float(rs60_vs_lead), 4),
        "rs60_slope": round(float(rs60_slope), 4),
        "leader_rs20": round(float(rs20_vs_lead), 4),
        "leader_rs60": round(float(rs60_vs_lead), 4),
        "tail_rs20": round(float(tail_rs20), 4),
        "down_day_win_rate_20d": round(down_win, 4),
        "win_weeks_8w": win_weeks,
        "breadth_ma60": round(b60, 4),
        "rel_breadth_ma60": round(rel_b60, 4),
        "ew_val": round(float(ew_idx[t]), 6),
        "ld_val": round(float(cap_lead_idx[t]), 6),
        "bm_ld_val": round(float(bm_cap_lead_idx[t]), 6),
        "base_low_60d": round(float(np.min(ew_idx[t60:t + 1])), 6),
        "leader_low_60d": round(float(np.min(cap_lead_idx[t60:t + 1])), 6),
    }


def _build_leader_details(
    *,
    t: int,
    codes: list[str],
    priority_codes: list[str],
    code_to_row: dict[str, int],
    px_ff: np.ndarray,
    amt20_mat: np.ndarray,
    mcap_mat: np.ndarray,
    bm_cap_lead_idx: np.ndarray,
    stock_names: dict[str, str],
    limit: int = 5,
    tdef: TrackDefinition | None = None,
    pre_ranked_codes: list[str] | None = None,
    leader_scores: dict[str, float] | None = None,
    corr_self_map: dict[str, float] | None = None,
    corr_home_map: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    t20 = max(0, t - 20)
    t60 = max(0, t - 60)
    b20 = bm_cap_lead_idx[t] / bm_cap_lead_idx[t20] - 1.0
    b60 = bm_cap_lead_idx[t] / bm_cap_lead_idx[t60] - 1.0

    ordered_codes: list[str] = []
    if pre_ranked_codes:
        ordered_codes = [c for c in dict.fromkeys(pre_ranked_codes) if c in code_to_row][:limit]

    if len(ordered_codes) < limit:
        pool_codes = [c for c in dict.fromkeys(priority_codes) if c in code_to_row]
        if len(pool_codes) < 3:
            pool_codes = list(codes)
        # Filter out ST stocks when enough non-ST stocks are available
        non_st_pool = [c for c in pool_codes if not is_st_or_delisting_name(stock_names.get(c))]
        if len(non_st_pool) >= min(limit, len(pool_codes)):
            pool_codes = non_st_pool
        if pool_codes:
            scored = []
            for c in pool_codes:
                if c in ordered_codes:
                    continue
                idx = code_to_row.get(c)
                if idx is None:
                    continue
                mc = float(mcap_mat[idx, t]) if not np.isnan(mcap_mat[idx, t]) else 0.0
                am = float(amt20_mat[idx, t]) if not np.isnan(amt20_mat[idx, t]) else 0.0
                scored.append((mc if mc > 0 else am, mc, c))
            scored.sort(reverse=True)
            ordered_codes.extend(c for _, _, c in scored[: max(0, limit - len(ordered_codes))])

    has_purity = bool(tdef and getattr(tdef, "has_purity_model", False))
    p_map = (getattr(tdef, "purity_scores", None) or {}) if tdef else {}
    z_map = (getattr(tdef, "zygc_ratios", None) or {}) if tdef else {}
    w_map = (getattr(tdef, "csi_weights", None) or {}) if tdef else {}
    tag_map = (getattr(tdef, "purity_tags", None) or {}) if tdef else {}
    cs_map = corr_self_map or {}
    ch_map = corr_home_map or {}
    sc_map = leader_scores or {}

    details: list[dict[str, Any]] = []
    for c in ordered_codes[:limit]:
        idx = code_to_row.get(c)
        if idx is None:
            continue
        p_now = float(px_ff[idx, t])
        p_20 = float(px_ff[idx, t20])
        p_60 = float(px_ff[idx, t60])
        if np.isnan(p_now) or np.isnan(p_20) or p_20 <= 0:
            continue
        rs20 = (p_now / p_20 - 1.0) - b20
        rs60 = ((p_now / p_60 - 1.0) - b60) if (not np.isnan(p_60) and p_60 > 0) else 0.0
        amt_yi = float(amt20_mat[idx, t]) / 1e8 if not np.isnan(amt20_mat[idx, t]) else 0.0
        mcap_yi = float(mcap_mat[idx, t]) / 1e8 if not np.isnan(mcap_mat[idx, t]) else 0.0
        zygc_val = z_map.get(c)
        csi_val = w_map.get(c)
        pur_val = p_map.get(c)
        details.append({
            "code": c,
            "name": stock_names.get(c, c),
            "mcap_yi": round(mcap_yi, 1),
            "amt20_yi": round(amt_yi, 2),
            "rs20": round(float(rs20), 4),
            "rs60": round(float(rs60), 4),
            "purity_pct": round(float(pur_val) * 100.0, 1) if (has_purity and pur_val is not None) else None,
            "zygc_pct": round(float(zygc_val) * 100.0, 1) if (has_purity and zygc_val is not None) else None,
            "csi_weight_pct": round(float(csi_val), 2) if (has_purity and csi_val is not None and float(csi_val) > 0) else None,
            "corr_self": cs_map.get(c),
            "corr_home": ch_map.get(c),
            "leader_score": sc_map.get(c),
            "purity_tag": tag_map.get(c, "行业龙头" if not has_purity else "概念"),
        })
    return details
