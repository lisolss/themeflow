"""ThemeFlow Cycle V4.1: Track Purity Resolver & Offline CSI/ZYGC Cache Sync.

Design invariants:
- Zero network calls during engine evaluation; network access exists ONLY inside
  `sync_csi_constituents()` and `sync_zygc_cache()`.
- All caches live strictly inside `<project_root>/data/cycle/` (`csi_cons/` and
  `zygc_cache.json`), never writing to external shared directories.
- Strict Point-in-Time (PIT) discipline:
  - Eastmoney main-business composition (ZYGC) reports are filtered by statutory
    disclosure date (`available_date <= as_of_date`).
  - When `is_backtest=True`, current-snapshot CSI thematic index weights are
    disabled to prevent future index composition look-ahead leakage; backtests
    rely on PIT ZYGC + strictly lagged Layer 2 return attribution.
"""
from __future__ import annotations

import json
import math
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import atomic_write_json

DEFAULT_PURITY_PARAMS: dict[str, Any] = {
    "corr_window": 120,
    "min_corr_obs": 45,
    "min_corr_self": 0.25,
    "max_home_dom_gap": -0.15,
    "home_dom_min_home_corr": 0.35,
    "core_demote_corr_self": 0.15,
    "core_demote_gap": -0.25,
    "min_leader_mcap_yi": 50.0,
    "min_leader_amt20_yi": 1.5,
    "min_leader_purity": 0.25,
    "default_max_codes": 50,
    "score_weights": {
        "effective_mcap": 0.35,
        "amt20": 0.25,
        "corr_self": 0.25,
        "purity_weight": 0.15,
    },
}

_INDEX_PREFIXES = ("399", "395", "880", "999", "899", "900", "200")
_ST_MARKERS = ("ST", "*ST", "退")


def is_a_share_code(code: str) -> bool:
    text = str(code or "").strip().zfill(6)
    return len(text) == 6 and text.isdigit() and not text.startswith(_INDEX_PREFIXES)


def is_st_or_delisting_name(name: str | None) -> bool:
    """Return True if stock name indicates ST / *ST / delisting risk."""
    if not name:
        return False
    upper = str(name).strip().upper().replace(" ", "")
    return any(tok in upper for tok in _ST_MARKERS)


def to_em_symbol(code: str) -> str:
    """Convert 6-digit A-share code to Eastmoney prefix format (SH/SZ/BJ)."""
    c = str(code or "").strip().zfill(6)
    if c.startswith(("4", "8", "92")):
        return f"BJ{c}"
    if c.startswith("6"):
        return f"SH{c}"
    return f"SZ{c}"


def zygc_available_date(report_date: str) -> str:
    """Statutory PIT visibility date for an A-share periodic report date."""
    raw = str(report_date or "").strip()[:10]
    if len(raw) != 10:
        return "9999-12-31"
    try:
        dt = date.fromisoformat(raw)
    except ValueError:
        return "9999-12-31"
    mmdd = (dt.month, dt.day)
    if mmdd == (3, 31):
        return f"{dt.year}-05-01"
    if mmdd == (6, 30):
        return f"{dt.year}-09-01"
    if mmdd == (9, 30):
        return f"{dt.year}-11-01"
    if mmdd == (12, 31):
        return f"{dt.year + 1}-05-01"
    return (dt + timedelta(days=120)).isoformat()


def load_purity_config(project_root: Path | str | None) -> dict[str, Any]:
    """Load configs/track_purity_anchors.json with safe defaults."""
    base: dict[str, Any] = {
        "_version": "fallback",
        "params": dict(DEFAULT_PURITY_PARAMS),
        "tracks": {},
    }
    if not project_root:
        return base
    fp = Path(project_root) / "configs" / "track_purity_anchors.json"
    if not fp.exists():
        return base
    try:
        raw = json.loads(fp.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return base
    if not isinstance(raw, dict):
        return base
    params = dict(DEFAULT_PURITY_PARAMS)
    if isinstance(raw.get("params"), dict):
        params.update(raw["params"])
        if isinstance(raw["params"].get("score_weights"), dict):
            w = dict(DEFAULT_PURITY_PARAMS["score_weights"])
            w.update(raw["params"]["score_weights"])
            params["score_weights"] = w
    tracks = raw.get("tracks") if isinstance(raw.get("tracks"), dict) else {}
    return {
        "_version": str(raw.get("_version") or "unknown"),
        "params": params,
        "tracks": {str(k): v for k, v in tracks.items() if isinstance(v, dict) and not str(k).startswith("_")},
    }


def csi_cache_dir(project_root: Path | str) -> Path:
    return Path(project_root) / "data" / "cycle" / "csi_cons"


def zygc_cache_path(project_root: Path | str) -> Path:
    return Path(project_root) / "data" / "cycle" / "zygc_cache.json"


def _call_with_timeout(fn, timeout_s: float):
    box: dict[str, Any] = {}

    def _run() -> None:
        try:
            box["v"] = fn()
        except Exception as exc:  # noqa: BLE001
            box["e"] = exc

    th = threading.Thread(target=_run, daemon=True)
    th.start()
    th.join(timeout_s)
    if th.is_alive():
        raise TimeoutError(f"timeout after {timeout_s:.0f}s")
    if "e" in box:
        raise box["e"]
    return box.get("v")


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return None
    if math.isnan(fv) or math.isinf(fv):
        return None
    return fv


def sync_csi_constituents(
    project_root: Path | str,
    *,
    index_codes: list[str] | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Fetch official CSI thematic index constituents & weights via akshare into data/cycle/csi_cons/."""
    cfg = load_purity_config(project_root)
    if index_codes is None:
        idx_set: list[str] = []
        for tcfg in (cfg.get("tracks") or {}).values():
            for ic in tcfg.get("csi_indices") or []:
                s = str(ic or "").strip()
                if s and s not in idx_set:
                    idx_set.append(s)
        index_codes = idx_set

    out_dir = csi_cache_dir(project_root)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {"ok": [], "errors": {}, "total": len(index_codes)}

    try:
        import akshare as ak  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        summary["errors"]["akshare"] = repr(exc)
        return summary

    now_iso = datetime.now(timezone.utc).astimezone().isoformat()
    for sym in index_codes:
        try:
            df = _call_with_timeout(lambda s=sym: ak.index_stock_cons_weight_csindex(symbol=s), timeout_s)
            has_weight = True
            if df is None or getattr(df, "empty", True):
                df = _call_with_timeout(lambda s=sym: ak.index_stock_cons_csindex(symbol=s), timeout_s)
                has_weight = False
            if df is None or getattr(df, "empty", True):
                summary["errors"][sym] = "empty_dataframe"
                continue
            cols = list(df.columns)
            c_code = "成分券代码" if "成分券代码" in cols else cols[4]
            c_name = "成分券名称" if "成分券名称" in cols else (cols[5] if len(cols) > 5 else c_code)
            c_date = "日期" if "日期" in cols else cols[0]
            c_iname = "指数名称" if "指数名称" in cols else (cols[2] if len(cols) > 2 else None)
            c_wt = "权重" if (has_weight and "权重" in cols) else None

            eff_date = ""
            idx_name = sym
            rows: list[dict[str, Any]] = []
            seen: set[str] = set()
            for rec in df.to_dict("records"):
                code = str(rec.get(c_code) or "").strip().zfill(6)
                if not is_a_share_code(code) or code in seen:
                    continue
                seen.add(code)
                if not eff_date and rec.get(c_date):
                    eff_date = str(rec.get(c_date))[:10]
                if c_iname and rec.get(c_iname):
                    idx_name = str(rec.get(c_iname)).strip()
                wt = _safe_float(rec.get(c_wt)) if c_wt else None
                rows.append({
                    "code": code,
                    "name": str(rec.get(c_name) or code).strip(),
                    "weight": round(wt, 4) if wt is not None else None,
                })
            rows.sort(key=lambda r: float(r["weight"] or 0.0), reverse=True)
            payload = {
                "schema_version": "cycle_csi_cons_v1",
                "index_code": sym,
                "index_name": idx_name,
                "effective_date": eff_date,
                "updated_at": now_iso,
                "count": len(rows),
                "constituents": rows,
            }
            atomic_write_json(out_dir / f"{sym}.json", payload)
            summary["ok"].append({"code": sym, "name": idx_name, "count": len(rows), "date": eff_date})
        except Exception as exc:  # noqa: BLE001
            summary["errors"][sym] = repr(exc)[:200]
    return summary


def sync_zygc_cache(
    project_root: Path | str,
    codes: list[str],
    *,
    max_age_days: int = 45,
    min_report_year: int = 2018,
    timeout_s: float = 15.0,
    max_workers: int = 6,
    max_fetch: int | None = None,
) -> dict[str, Any]:
    """Incrementally fetch Eastmoney main-business composition (stock_zygc_em) into data/cycle/zygc_cache.json."""
    cache_fp = zygc_cache_path(project_root)
    existing: dict[str, Any] = {}
    if cache_fp.exists():
        try:
            raw = json.loads(cache_fp.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict) and isinstance(raw.get("stocks"), dict):
                existing = dict(raw["stocks"])
        except (OSError, ValueError):
            existing = {}

    today = date.today()
    cutoff = (today - timedelta(days=max_age_days)).isoformat()
    clean_codes = [str(c).strip().zfill(6) for c in dict.fromkeys(codes) if is_a_share_code(str(c))]
    to_fetch: list[str] = []
    skipped = 0
    for c in clean_codes:
        rec = existing.get(c)
        if isinstance(rec, dict) and str(rec.get("updated_at") or "")[:10] >= cutoff and rec.get("reports"):
            skipped += 1
        else:
            to_fetch.append(c)
    if max_fetch is not None and max_fetch >= 0:
        to_fetch = to_fetch[:max_fetch]

    summary: dict[str, Any] = {
        "requested": len(clean_codes),
        "skipped_fresh": skipped,
        "attempted": len(to_fetch),
        "fetched": 0,
        "failed": 0,
        "cache_total": len(existing),
        "errors_sample": {},
    }
    if not to_fetch:
        return summary

    try:
        import akshare as ak  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        summary["errors_sample"]["akshare"] = repr(exc)
        return summary

    now_iso = datetime.now(timezone.utc).astimezone().isoformat()

    def _fetch_one(code: str) -> tuple[str, dict[str, Any] | None, str | None]:
        em_sym = to_em_symbol(code)
        try:
            df = _call_with_timeout(lambda s=em_sym: ak.stock_zygc_em(symbol=s), timeout_s)
            if df is None or getattr(df, "empty", True):
                return code, None, "empty"
            by_date: dict[str, list[dict[str, Any]]] = {}
            for rec in df.to_dict("records"):
                cat = str(rec.get("分类类型") or "").strip()
                if "地区" in cat or not cat:
                    continue
                rdate = str(rec.get("报告日期") or "").strip()[:10]
                if len(rdate) != 10:
                    continue
                try:
                    yr = int(rdate[:4])
                except ValueError:
                    continue
                if yr < min_report_year:
                    continue
                item_name = str(rec.get("主营构成") or "").strip()
                if not item_name:
                    continue
                rev_r = _safe_float(rec.get("收入比例"))
                prof_r = _safe_float(rec.get("利润比例"))
                if rev_r is None and prof_r is None:
                    continue
                by_date.setdefault(rdate, []).append({
                    "cat": cat,
                    "name": item_name,
                    "rev": round(rev_r, 4) if rev_r is not None else None,
                    "profit": round(prof_r, 4) if prof_r is not None else None,
                })
            reports = [
                {
                    "report_date": rd,
                    "available_date": zygc_available_date(rd),
                    "items": by_date[rd],
                }
                for rd in sorted(by_date.keys())
            ]
            return code, {"updated_at": now_iso, "reports": reports}, None
        except Exception as exc:  # noqa: BLE001
            return code, None, repr(exc)[:160]

    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
        futs = [pool.submit(_fetch_one, c) for c in to_fetch]
        for fut in as_completed(futs):
            code, payload, err = fut.result()
            if payload is not None:
                existing[code] = payload
                summary["fetched"] += 1
            else:
                summary["failed"] += 1
                if len(summary["errors_sample"]) < 10:
                    summary["errors_sample"][code] = err or "unknown"

    summary["cache_total"] = len(existing)
    atomic_write_json(
        cache_fp,
        {
            "schema_version": "cycle_zygc_cache_v1",
            "updated_at": now_iso,
            "count": len(existing),
            "stocks": existing,
        },
    )
    return summary


def score_zygc_report(
    items: list[dict[str, Any]],
    *,
    business_keywords: list[str],
    exclude_business_keywords: list[str],
) -> tuple[float, float, bool]:
    """Score a single periodic report's items against track keywords.

    Returns (purity_ratio, excluded_ratio, is_zygc_excluded).
    Evaluates each classification type (按产品分类 / 按行业分类) independently and
    takes the maximum matched share across types to prevent double counting.
    Exclude keywords override positive keywords on the same line item.
    """
    pos_kws = [str(k).strip().casefold() for k in business_keywords if str(k).strip()]
    neg_kws = [str(k).strip().casefold() for k in exclude_business_keywords if str(k).strip()]
    if not items or not pos_kws:
        return 0.0, 0.0, False

    by_cat: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        cat = str(it.get("cat") or "default")
        if "地区" in cat:
            continue
        by_cat.setdefault(cat, []).append(it)
    if not by_cat:
        return 0.0, 0.0, False

    best_purity = 0.0
    max_excl = 0.0
    for cat_items in by_cat.values():
        pos_rev = 0.0
        pos_prof = 0.0
        neg_rev = 0.0
        for it in cat_items:
            nm = str(it.get("name") or "").casefold()
            if not nm:
                continue
            rev = float(it["rev"]) if it.get("rev") is not None else 0.0
            prof = float(it["profit"]) if it.get("profit") is not None else 0.0
            rev_c = max(0.0, min(1.0, rev))
            prof_c = max(0.0, min(1.0, prof))
            is_neg = any(nk in nm for nk in neg_kws)
            is_pos = any(pk in nm for pk in pos_kws)
            if is_neg:
                neg_rev += rev_c
            elif is_pos:
                pos_rev += rev_c
                pos_prof += prof_c
        cat_purity = min(1.0, max(pos_rev, pos_prof))
        if cat_purity > best_purity:
            best_purity = cat_purity
        if neg_rev > max_excl:
            max_excl = min(1.0, neg_rev)

    is_excluded = max_excl >= 0.60 and best_purity < 0.15
    if is_excluded:
        return 0.0, round(max_excl, 4), True
    return round(best_purity, 4), round(max_excl, 4), False


class TrackPurityResolver:
    """Offline resolver combining CSI index weights, PIT ZYGC ratios, and whitelist/blacklist rules."""

    def __init__(self, project_root: Path | str | None) -> None:
        self.project_root = Path(project_root) if project_root else None
        self.cfg = load_purity_config(self.project_root)
        self.params: dict[str, Any] = dict(self.cfg.get("params") or DEFAULT_PURITY_PARAMS)
        self.track_cfgs: dict[str, dict[str, Any]] = dict(self.cfg.get("tracks") or {})
        self._csi_cache: dict[str, dict[str, Any]] = {}
        self._zygc_stocks: dict[str, Any] = {}
        self._load_caches()

    def _load_caches(self) -> None:
        if not self.project_root:
            return
        cdir = csi_cache_dir(self.project_root)
        if cdir.exists():
            for fp in sorted(cdir.glob("*.json")):
                try:
                    raw = json.loads(fp.read_text(encoding="utf-8-sig"))
                    if isinstance(raw, dict) and raw.get("index_code"):
                        self._csi_cache[str(raw["index_code"])] = raw
                except (OSError, ValueError):
                    continue
        zfp = zygc_cache_path(self.project_root)
        if zfp.exists():
            try:
                raw = json.loads(zfp.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict) and isinstance(raw.get("stocks"), dict):
                    self._zygc_stocks = raw["stocks"]
            except (OSError, ValueError):
                self._zygc_stocks = {}

    def has_track(self, track_name: str) -> bool:
        return track_name in self.track_cfgs

    def get_csi_weights(self, index_codes: list[str]) -> tuple[dict[str, float], list[dict[str, Any]]]:
        """Merge constituent weights across one or more cached CSI indices (max weight wins)."""
        weights: dict[str, float] = {}
        top_ranked: dict[str, dict[str, Any]] = {}
        for idx in index_codes:
            data = self._csi_cache.get(str(idx))
            if not data:
                continue
            for item in data.get("constituents") or []:
                code = str(item.get("code") or "").strip().zfill(6)
                if not is_a_share_code(code):
                    continue
                wt = _safe_float(item.get("weight"))
                wval = wt if wt is not None else 1.0
                if code not in weights or wval > weights[code]:
                    weights[code] = wval
                    top_ranked[code] = {
                        "code": code,
                        "name": str(item.get("name") or code),
                        "weight": wval,
                        "index_code": str(idx),
                    }
        ranked_list = sorted(top_ranked.values(), key=lambda x: float(x["weight"]), reverse=True)
        return weights, ranked_list

    def get_zygc_purity_pit(
        self,
        code: str,
        track_cfg: dict[str, Any],
        as_of_date: str | None,
    ) -> tuple[float | None, bool]:
        """Return (zygc_purity_or_None, is_zygc_excluded) using strictly available_date <= as_of_date."""
        rec = self._zygc_stocks.get(code)
        if not isinstance(rec, dict):
            return None, False
        reports = rec.get("reports") or []
        if not reports:
            return None, False
        chosen = None
        for rep in reports:
            avail = str(rep.get("available_date") or "9999-12-31")
            if as_of_date is None or avail <= as_of_date:
                chosen = rep
        if chosen is None:
            return None, False
        ratio, _excl, is_excl = score_zygc_report(
            chosen.get("items") or [],
            business_keywords=list(track_cfg.get("business_keywords") or []),
            exclude_business_keywords=list(track_cfg.get("exclude_business_keywords") or []),
        )
        return ratio, is_excl

    def resolve_track(
        self,
        track_name: str,
        *,
        raw_codes: list[str],
        playbook_codes: list[str] | None = None,
        concept_counts: dict[str, int] | None = None,
        as_of_date: str | None = None,
        is_backtest: bool = False,
    ) -> dict[str, Any]:
        """Build purified constituent metadata for a thematic or watched track."""
        tcfg = self.track_cfgs.get(track_name) or {}
        pb_list = [str(c).zfill(6) for c in (playbook_codes or []) if is_a_share_code(str(c))]
        wl_list = [str(c).zfill(6) for c in (tcfg.get("core_whitelist") or []) if is_a_share_code(str(c))]
        bl_set = {str(c).zfill(6) for c in (tcfg.get("exclude_blacklist") or []) if is_a_share_code(str(c))}
        wl_set = set(wl_list) - bl_set
        pb_clean = [c for c in pb_list if c not in bl_set]

        csi_indices = list(tcfg.get("csi_indices") or [])
        use_csi_pool = bool(tcfg.get("use_csi_pool", False))
        # PIT guard: never inject 2026 CSI snapshot weights into historical multi-year backtests
        if is_backtest:
            csi_weights: dict[str, float] = {}
            csi_ranked: list[dict[str, Any]] = []
        else:
            csi_weights, csi_ranked = self.get_csi_weights(csi_indices)
            for b in list(bl_set):
                csi_weights.pop(b, None)
            csi_ranked = [r for r in csi_ranked if r["code"] not in bl_set]

        raw_clean = [str(c).zfill(6) for c in raw_codes if is_a_share_code(str(c))]
        excluded_present = sorted({c for c in (raw_clean + pb_list) if c in bl_set})

        merged_order: list[str] = []
        merged_order.extend(c for c in wl_list if c not in bl_set)
        merged_order.extend(pb_clean)
        if use_csi_pool and csi_ranked:
            merged_order.extend(r["code"] for r in csi_ranked)
        merged_order.extend(c for c in raw_clean if c not in bl_set)
        candidate_codes = list(dict.fromkeys(merged_order))

        csi_top12 = {r["code"] for r in csi_ranked[:12]}
        max_csi_wt = max(csi_weights.values()) if csi_weights else 0.0
        gn_cnt = concept_counts or {}

        purity_scores: dict[str, float] = {}
        zygc_ratios: dict[str, float] = {}
        purity_tags: dict[str, str] = {}
        anchor_cores: list[str] = []
        zygc_excluded_codes: list[str] = []

        for c in candidate_codes:
            in_wl = c in wl_set
            in_pb = c in pb_clean
            wt = csi_weights.get(c, 0.0)
            zygc_r, zygc_excl = self.get_zygc_purity_pit(c, tcfg, as_of_date)
            if zygc_r is not None:
                zygc_ratios[c] = zygc_r
            if zygc_excl and not in_wl:
                zygc_excluded_codes.append(c)

            # Unified static purity score in [0.05, 1.0]
            parts: list[float] = []
            if zygc_r is not None:
                parts.append(max(0.05, zygc_r))
            if wt > 0.0 and max_csi_wt > 0.0:
                # Top-weighted CSI constituents reflect institutional purity anchor
                csi_norm = min(1.0, 0.45 + 0.55 * (wt / max_csi_wt))
                if zygc_excl:
                    csi_norm *= 0.25
                parts.append(csi_norm)
            if in_wl:
                # Whitelisted verified core retains floor >= 0.70 even if ZYGC naming differs
                parts.append(max(0.75, zygc_r if zygc_r is not None else 0.85))
            elif in_pb and not zygc_excl:
                parts.append(max(0.55, zygc_r if zygc_r is not None else 0.65))

            if parts:
                if zygc_r is not None and not in_wl and wt <= 0.0:
                    # Pure concept-pool stock with ZYGC available: trust financial purity directly
                    p_score = max(0.05, zygc_r)
                elif zygc_r is not None and zygc_r < 0.10 and not in_wl:
                    # CSI/Playbook member with near-zero matched revenue: cap purity tightly
                    p_score = min(0.30, max(parts) * 0.40)
                else:
                    p_score = max(parts)
            else:
                # Fallback when no ZYGC/CSI/whitelist: concept dilution penalty
                n_gn = max(1, int(gn_cnt.get(c, 8)))
                p_score = round(min(0.45, 1.0 / math.sqrt(float(n_gn) + 2.0)), 4)

            purity_scores[c] = round(max(0.05, min(1.0, p_score)), 4)

            # Human-readable provenance tag
            tags: list[str] = []
            if wt > 0.0:
                tags.append("CSI")
            if zygc_r is not None and zygc_r >= 0.30:
                tags.append("财报")
            elif in_wl:
                tags.append("核心")
            elif in_pb:
                tags.append("PB")
            purity_tags[c] = "+".join(tags) if tags else "概念"

            # Anchor core set for Layer 2 pure-theme return reference
            if in_wl or (c in csi_top12 and not zygc_excl and (zygc_r is None or zygc_r >= 0.20)) or (in_pb and not zygc_excl):
                anchor_cores.append(c)

        # Remove non-whitelisted stocks explicitly disqualified by ZYGC main-business composition
        if zygc_excluded_codes:
            z_excl_set = set(zygc_excluded_codes)
            candidate_codes = [c for c in candidate_codes if c not in z_excl_set]
            excluded_present = sorted(set(excluded_present) | z_excl_set)

        # Playbook drift warning: CSI top-10 members missing from Playbook
        drift_missing: list[dict[str, Any]] = []
        if pb_list and csi_ranked:
            pb_set_all = set(pb_list)
            for item in csi_ranked[:10]:
                if item["code"] not in pb_set_all:
                    drift_missing.append({
                        "code": item["code"],
                        "name": item["name"],
                        "csi_weight": item["weight"],
                        "index_code": item["index_code"],
                    })

        max_codes = int(tcfg.get("max_codes") or self.params.get("default_max_codes", 50))
        return {
            "candidate_codes": candidate_codes,
            "anchor_core_codes": list(dict.fromkeys(anchor_cores)),
            "excluded_codes": excluded_present,
            "purity_scores": purity_scores,
            "csi_weights": csi_weights,
            "zygc_ratios": zygc_ratios,
            "purity_tags": purity_tags,
            "playbook_drift": drift_missing,
            "max_codes": max_codes,
            "csi_indices_loaded": [i for i in csi_indices if i in self._csi_cache],
        }


def collect_purity_sync_codes(
    project_root: Path | str,
    market_root: Path | str,
    *,
    priority_only: bool = False,
) -> list[str]:
    """Collect deduplicated candidate codes across all configured thematic/watched tracks for ZYGC sync."""
    from themeflow.cycle.universe import WATCHED_PURITY_MAP, load_classified_maps  # noqa: PLC0415

    cfg = load_purity_config(project_root)
    resolver = TrackPurityResolver(project_root)
    ind_map, con_map = load_classified_maps(market_root)

    priority_codes: list[str] = []
    extra_codes: list[str] = []
    for tname, tcfg in (cfg.get("tracks") or {}).items():
        bl = {str(c).zfill(6) for c in (tcfg.get("exclude_blacklist") or [])}
        for c in tcfg.get("core_whitelist") or []:
            c6 = str(c).zfill(6)
            if is_a_share_code(c6) and c6 not in bl:
                priority_codes.append(c6)
        weights, ranked = resolver.get_csi_weights(list(tcfg.get("csi_indices") or []))
        for item in ranked:
            if item["code"] not in bl:
                priority_codes.append(item["code"])
        if not priority_only:
            # Concept pool for chains & watched tracks
            for c in con_map.get(tname, []):
                if c not in bl:
                    extra_codes.append(c)
            for typ, key in WATCHED_PURITY_MAP.get(tname, ()):
                pool = ind_map.get(key, []) if typ == "industry" else con_map.get(key, [])
                for c in pool:
                    if c not in bl:
                        extra_codes.append(c)
    return list(dict.fromkeys(priority_codes + extra_codes))
