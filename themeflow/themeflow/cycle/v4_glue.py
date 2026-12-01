"""ThemeFlow Cycle V4 P1 glue: step dispatcher (V3 seed before E1 is ready), track cards, boards."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from themeflow.core.archive import atomic_write_json
from themeflow.cycle.evidence import ExpectationEvidence, derive_unified_rung, market_acceptance
from themeflow.cycle.models import CYCLE_STAGE_LABELS, CycleStage, TrackDefinition, TrackStateRecord
from themeflow.cycle.state_machine import evaluate_cycle_step
from themeflow.cycle.state_v4 import evaluate_cycle_step_v4, frozen_state_constants

STATE_SCHEMA = "cycle_track_states_v4p2"
FROZEN_CONFIG_FILES = (
    "track_purity_anchors.json",
    "cycle_archetypes.json",
    "cycle_indicators.json",
    "mcap_scale_overrides.json",
)
REVERSAL_STAGES = {
    CycleStage.EARLY_INFLECTION.value,
    CycleStage.EXPECTATION_EXPANSION.value,
    CycleStage.TREND_SUSTAINING.value,
    CycleStage.TREND_COOLING.value,
}
# A-share periodic report / forecast disclosure deadlines (month, day, label)
_CHECKPOINTS = (
    (1, 31, "年报业绩预告截止"),
    (4, 30, "年报+一季报披露截止"),
    (7, 15, "中报业绩预告窗口"),
    (8, 31, "中报披露截止"),
    (10, 15, "三季报预告窗口"),
    (10, 31, "三季报披露截止"),
)


def next_checkpoints(as_of: str, n: int = 2) -> list[dict[str, str]]:
    d0 = date.fromisoformat(as_of)
    out: list[dict[str, str]] = []
    for year in (d0.year, d0.year + 1):
        for m, d, label in _CHECKPOINTS:
            dt = date(year, m, d)
            if dt > d0:
                out.append({"date": dt.isoformat(), "label": label})
    return out[:n]


def step_track(
    rec: TrackStateRecord,
    *,
    tdef: TrackDefinition,
    market: dict[str, Any],
    f10: dict[str, Any],
    info: dict[str, Any],
    member_codes: list[str],
    as_of_date: str,
    week_key: str,
    evidence: ExpectationEvidence,
    v4_ready: str | None,
    weekly_delta: dict[str, Any] | None = None,
    industry: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Run V4 once E1 has a baseline; before that seed the state with the V3 rules (flagged)."""
    if not v4_ready:
        # no news/report data at all -> legacy V3 rules as a degraded fallback (flagged)
        res = evaluate_cycle_step(
            rec, archetype=tdef.archetype, market=market, f10=f10, info=info,
            week_key=week_key, as_of_date=as_of_date, weekly_delta=weekly_delta,
        )
        res["engine"] = "v3_fallback"
        res.setdefault("changes", [])
        return res, None
    if as_of_date < v4_ready:
        # E1 baseline not ready: no judgement, record untouched
        return {
            "name": rec.name, "archetype": tdef.archetype.value, "stage": rec.stage.value,
            "stage_label": CYCLE_STAGE_LABELS[rec.stage.value], "prev_stage": rec.stage.value,
            "stage_changed": False, "weeks_in_stage": rec.weeks_in_stage,
            "reason": f"新闻基线未就绪（{v4_ready} 起判断）", "changes": [],
            "falsification_reason": None, "expectation_rung": str(info.get("expectation_rung") or "L0_none"),
            "is_true_overheat": False, "is_bottom_awakening": False, "junk_pulse_only": False,
            "sort_score": 0.0, "engine": "v4_pending",
        }, None
    if not (rec.memo or {}).get("v4_since"):
        # clean start: V2/V3 stages are not inherited (they were set without news evidence)
        rec.stage = CycleStage.BOTTOM_CLEARANCE
        rec.prev_stage = None
        rec.weeks_in_stage = 0
        rec.falsification_reason = None
        rec.early_triggered_at = None
        rec.stage_anchor_low = None
        rec.leader_anchor_low = None
        rec.memo = {"v4_since": as_of_date}
    aliases = list(tdef.aliases or [])
    e1 = evidence.evaluate(name=tdef.name, aliases=aliases, codes=member_codes, as_of=as_of_date)
    e2 = evidence.belief_persistent(aliases or [tdef.name], as_of_date)
    e1["unified_rung"] = derive_unified_rung(
        e1,
        f10,
        belief_persistent=bool(e2.get("persistent")),
        hf_up=bool((industry or {}).get("up")),
    )
    m_state = market_acceptance(market, e1)
    res = evaluate_cycle_step_v4(
        rec, archetype=tdef.archetype, market=market, f10=f10, info=info,
        e1=e1, e2=e2, m_state=m_state, week_key=week_key, as_of_date=as_of_date,
        heat_pct=e1.get("heat_own_pct"), weekly_delta=weekly_delta, industry=industry,
    )
    return res, e1


def e1_brief(e1: dict[str, Any] | None) -> dict[str, Any] | None:
    if not e1:
        return None
    bull = e1.get("bull") or {}
    bear = e1.get("bear") or {}
    return {
        "corroborated": e1.get("corroborated"),
        "persistent": e1.get("persistent"),
        "corroborated_hist": e1.get("corroborated_hist"),
        "neg_corroborated": e1.get("neg_corroborated"),
        "neg_corroborated_2w": e1.get("neg_corroborated_2w"),
        "events_14d": bull.get("events"),
        "industry_events_14d": bull.get("industry_events"),
        "neg_events_14d": bear.get("events"),
        "families": bull.get("families"),
        "categories": bull.get("categories"),
        "heat_ratio": bull.get("heat_ratio"),
        "bull_4w": e1.get("bull_4w"),
        "bear_4w": e1.get("bear_4w"),
        "bull_share_4w": e1.get("bull_share_4w"),
        "unified_rung": e1.get("unified_rung"),
        "expansion": e1.get("expansion"),
        "key_events": (e1.get("key_events") or [])[:8],
        "params_version": e1.get("params_version"),
    }


def exit_conditions(row: dict[str, Any]) -> list[str]:
    st = row.get("stage")
    out = [
        "负面消息连续2周互证 且 市场拒绝 → 剔除",
        "相对龙头基准自高点回撤≥12% 且连续2周无利好互证 → 剔除",
    ]
    if st == CycleStage.EARLY_INFLECTION.value:
        out.append("利好互证连续3周消失且热度回落，或12周未确认 → 回观察池")
    if st in {CycleStage.EXPECTATION_EXPANSION.value, CycleStage.TREND_SUSTAINING.value}:
        out.append("市场连续2周不认可 → 休整")
    out.append("位置≥65%或拥挤≥75% 且 6项过热症状中满足3项 → 过热预警")
    return out


def _safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_") or "track"


def write_track_cards(
    cards_dir: Path,
    rows: list[dict[str, Any]],
    *,
    as_of_date: str,
    week_key: str,
    history_logs: dict[str, list[dict[str, Any]]] | None = None,
    reset_log: bool = False,
) -> int:
    cards_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    for row in rows:
        name = str(row.get("name") or "")
        if not name:
            continue
        fp = cards_dir / f"{_safe(name)}.json"
        old: dict[str, Any] = {}
        if fp.exists():
            try:
                old = json.loads(fp.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                old = {}
        schema_changed = str(old.get("state_schema") or "") != STATE_SCHEMA
        if reset_log or schema_changed:
            log = list((history_logs or {}).get(name) or [])
        else:
            log = list(old.get("weekly_log") or [])
            if not log and history_logs and history_logs.get(name):
                log = list(history_logs[name])
        entry = {
            "week": week_key,
            "date": as_of_date,
            "stage": row.get("stage"),
            "stage_label": row.get("stage_label"),
            "tier": row.get("tier"),
            "market_state": row.get("market_state"),
            "changes": row.get("changes") or [],
        }
        if log and log[-1].get("week") == week_key:
            log[-1] = entry
        else:
            log.append(entry)
        card = {
            "schema_version": "cycle_track_card_v4",
            "state_schema": STATE_SCHEMA,
            "name": name,
            "industry_id": row.get("industry_id"),
            "is_watched": row.get("is_watched"),
            "archetype": row.get("archetype"),
            "as_of_date": as_of_date,
            "stage": row.get("stage"),
            "stage_label": row.get("stage_label"),
            "weeks_in_stage": row.get("weeks_in_stage"),
            "tier": row.get("tier"),
            "entered_at": row.get("early_triggered_at"),
            "market_state": row.get("market_state"),
            "e1": row.get("e1"),
            "e2_persistent": row.get("e2_persistent"),
            "expectation_rung": row.get("expectation_rung_label"),
            "f10_endorse": row.get("f10_endorse"),
            "positioning": row.get("positioning"),
            "industry_data": row.get("industry_data"),
            "overheat": row.get("overheat"),
            "exit_conditions": exit_conditions(row),
            "next_checkpoints": next_checkpoints(as_of_date),
            "weekly_log": log[-60:],
        }
        atomic_write_json(fp, card)
        n += 1
    return n


def build_v4_boards(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def _key(r: dict[str, Any]) -> tuple:
        return (float(r.get("sort_score") or 0), float((r.get("market") or {}).get("rs20_vs_lead") or 0))

    tier_rank = {"A": 0, "B": 1, "C": 2}
    reversal = [r for r in rows if r.get("stage") in REVERSAL_STAGES]
    reversal.sort(key=lambda r: (tier_rank.get(str(r.get("tier")), 3), -_key(r)[0], -_key(r)[1]))
    groups: dict[str, list[dict[str, Any]]] = {}
    for st in (CycleStage.EARLY_INFLECTION.value, CycleStage.EXPECTATION_EXPANSION.value,
               CycleStage.TREND_SUSTAINING.value, CycleStage.TREND_COOLING.value):
        groups[st] = [r for r in reversal if r["stage"] == st]
    strength = sorted([r for r in rows if r.get("is_strength")], key=_key, reverse=True)
    overheat = sorted(
        [r for r in rows if r.get("stage") == CycleStage.EXPECTATION_PRICED_IN.value or (r.get("overheat") or {}).get("triggered")],
        key=_key, reverse=True,
    )
    removed = sorted([r for r in rows if r.get("stage") == CycleStage.FALSIFIED.value], key=_key, reverse=True)
    changes = [
        {"name": r["name"], "stage_label": r.get("stage_label"), "changes": r.get("changes") or [], "stage_changed": r.get("stage_changed")}
        for r in rows if r.get("changes")
    ]
    changes.sort(key=lambda c: (not c["stage_changed"], c["name"]))
    return {
        "reversal": groups,
        "reversal_labels": {k: CYCLE_STAGE_LABELS[k] for k in groups},
        "strength": strength,
        "overheat": overheat,
        "removed": removed,
        "weekly_changes": changes,
    }


def _file_sha256(path: Path) -> str | None:
    if not path.exists():
        return None
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def build_frozen_params(
    project_root: Path | str,
    evidence_params: dict[str, Any],
    hf_cfg: dict[str, Any],
) -> dict[str, Any]:
    """Build complete freeze payload covering E1, all state/gate/overheat constants, HF, and config hashes."""
    cfg_dir = Path(project_root) / "configs"
    cfg_hashes = {fname: _file_sha256(cfg_dir / fname) for fname in FROZEN_CONFIG_FILES}
    return {
        "state_schema": STATE_SCHEMA,
        "e1": dict(evidence_params),
        "state": frozen_state_constants(),
        "hf": {"futures": hf_cfg.get("futures"), "event": hf_cfg.get("event")},
        "config_files_sha256": cfg_hashes,
    }


def params_hash(*parts: Any) -> str:
    """Stable short hash of the frozen rule parameters (E1 params, state constants, indicator config)."""
    blob = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def write_forward_log(
    cycle_dir: Path,
    rows: list[dict[str, Any]],
    *,
    as_of_date: str,
    week_key: str,
    p_hash: str,
    params: dict[str, Any],
    now_date: str | None = None,
) -> dict[str, Any]:
    """V4 forward tracking (plan 6.V4): one immutable snapshot per ISO week, written on Fri or later.

    Never overwrites an existing week file. If Friday is a holiday and no later run happens in that
    week, the week is missing from the log (the evaluation counts it as missing, not as a signal).
    `now_date` (wall clock) covers the case where Friday's run still sees Thursday's bars as latest:
    the snapshot is then taken with the latest available data and labelled with that as_of date.
    """
    out_dir = cycle_dir / "forward_log"
    fp = out_dir / f"{week_key}.json"
    d_asof = date.fromisoformat(as_of_date)
    friday = d_asof + timedelta(days=4 - d_asof.weekday()) if d_asof.weekday() < 4 else d_asof
    if d_asof.weekday() < 4 and not (now_date and now_date >= friday.isoformat()):
        return {"written": False, "reason": "not_friday", "path": str(fp)}
    if fp.exists():
        return {"written": False, "reason": "exists", "path": str(fp)}
    members = []
    for r in rows:
        m = r.get("market") or {}
        e = r.get("e1") or {}
        members.append({
            "name": r.get("name"),
            "archetype": r.get("archetype"),
            "is_watched": r.get("is_watched"),
            "stage": r.get("stage"),
            "tier": r.get("tier"),
            "weeks_in_stage": r.get("weeks_in_stage"),
            "entered_at": r.get("early_triggered_at"),
            "market_state": r.get("market_state"),
            "is_strength": r.get("is_strength"),
            "overheat": bool((r.get("overheat") or {}).get("triggered")),
            "e1_corroborated": e.get("corroborated"),
            "e1_persistent": e.get("persistent"),
            "e1_neg_2w": e.get("neg_corroborated_2w"),
            "families": e.get("families"),
            "px_pct_3y": m.get("px_pct_3y"),
            "crowd_pct_3y": m.get("crowd_pct_3y"),
            "ld_val": m.get("ld_val"),
            "bm_ld_val": m.get("bm_ld_val"),
            "ew_val": m.get("ew_val"),
            "changes": r.get("changes") or [],
        })
    payload = {
        "schema_version": "cycle_forward_log_v4",
        "week": week_key,
        "as_of_date": as_of_date,
        "params_hash": p_hash,
        "params": params,
        "count": len(members),
        "tracks": members,
    }
    atomic_write_json(fp, payload)
    return {"written": True, "path": str(fp), "params_hash": p_hash}
