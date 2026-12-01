from __future__ import annotations

import json
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import atomic_write_json
from themeflow.cycle.models import CYCLE_STAGE_LABELS
from themeflow.cycle.weekly_delta import load_playbook_for_industry
from themeflow.opportunity.models import WatchStatus
from themeflow.opportunity.verification_queue import (
    TERMINAL_STATUSES,
    PendingVerification,
    PendingVerificationQueue,
)
from themeflow.opportunity.watch_registry import WatchRegistry


_DEFAULT_MILESTONES: tuple[dict[str, str], ...] = (
    {
        "title": "行业需求/价格/排产高频指标边际转正并连续2周维持",
        "pass_cond": "主力渠道价止跌反弹、排产或订单增速转正且情绪不再恶化",
        "fail_cond": "价格继续创年内新低且库存被动累库",
    },
    {
        "title": "板块超额收益与跌幅日抗跌率同步抬升(核心中军领先)",
        "pass_cond": "RS20 >= +1% 且跌市抗跌率 >= 65% 且核心中军领先尾部题材",
        "fail_cond": "60日相对强度转负且小票脉冲后核心中军破位",
    },
    {
        "title": "卖方研报与机构一致预期出现上修拐点(L2->L3兑现)",
        "pass_cond": "单周机构信念/研报边际转多且出现CapEx或业绩预告预增印证",
        "fail_cond": "核心客户砍单或主流券商下调全年盈利预测",
    },
)


def _derive_core_milestones(
    *,
    industry_id: str,
    industry_name: str,
    playbook: dict[str, Any],
    playbook_version: str,
    as_of_date: str,
) -> list[PendingVerification]:
    """Generate 3-5 clean, mid-term core milestones anchored to Cycle V2."""
    now_iso = datetime.now(timezone.utc).astimezone().isoformat()
    today = date.fromisoformat(as_of_date)

    items_spec: list[dict[str, str]] = []
    # 1. Derive from playbook drivers + invalidators
    drivers = [d for d in (playbook.get("drivers") or []) if isinstance(d, dict)]
    invalidators = [
        str(inv.get("condition") or inv.get("description") or inv) if isinstance(inv, dict) else str(inv)
        for inv in (playbook.get("invalidators") or [])
    ]
    fail_default = invalidators[0][:140] if invalidators else "核心景气指标连续两月不及预期或核心龙头跌破60日结构低点"

    for drv in drivers[:2]:
        dname = str(drv.get("name") or "").strip()
        ddesc = str(drv.get("description") or "").strip()
        if not dname:
            continue
        items_spec.append({
            "title": f"[{industry_name}] 核心驱动验证: {dname}"[:120],
            "pass_cond": (ddesc or f"{dname} 边际向上强化")[:160],
            "fail_cond": fail_default,
        })

    for tmpl in _DEFAULT_MILESTONES:
        if len(items_spec) >= 4:
            break
        items_spec.append({
            "title": f"[{industry_name}] {tmpl['title']}",
            "pass_cond": tmpl["pass_cond"],
            "fail_cond": fail_default if invalidators else tmpl["fail_cond"],
        })

    results: list[PendingVerification] = []
    pb_ver = playbook_version or "v2_cycle"
    for idx, spec in enumerate(items_spec[:4], start=1):
        due_day = (today + timedelta(days=30 * min(idx, 3))).isoformat()
        results.append(
            PendingVerification(
                verification_id=f"mv2_{industry_id}_{idx}",
                industry_id=industry_id,
                claim_id=f"cycle_v2_milestone_{idx}",
                claim=spec["title"],
                expected_at=due_day,
                due_at=due_day,
                source_refs=[f"cycle_v2:playbook:{industry_id}"],
                pass_conditions=[spec["pass_cond"]],
                fail_conditions=[spec["fail_cond"]],
                playbook_version=pb_ver,
                created_at=now_iso,
                available_at=now_iso,
            )
        )
    return results


def archive_legacy_verifications_and_seed_milestones(
    *,
    project_root: Path | str,
    as_of_date: str,
) -> dict[str, Any]:
    """One-time / idempotent cleanup of noisy pending_verifications backlog -> 3-4 milestones per active industry."""
    proj = Path(project_root)
    reg_path = proj / "data" / "opportunity" / "watch_registry.json"
    pv_path = proj / "data" / "opportunity" / "pending_verifications.json"
    registry = WatchRegistry(reg_path)
    queue = PendingVerificationQueue(pv_path)

    now_iso = datetime.now(timezone.utc).astimezone().isoformat()
    legacy_to_archive: list[tuple[str, str]] = []
    for item in queue.list(limit=None):
        if item.status in TERMINAL_STATUSES:
            continue
        if str(item.claim_id).startswith("cycle_v2_milestone_"):
            continue
        legacy_to_archive.append(
            (item.verification_id, "archived by cycle_v2_maintenance: purged legacy noisy backlog")
        )

    archived_rows = []
    if legacy_to_archive:
        archived_rows = queue.archive_items(legacy_to_archive, as_of=now_iso)

    seeded_count = 0
    active_counts: dict[str, int] = {}
    for rec in registry.list(include_archived=False):
        if rec.status != WatchStatus.ACTIVE:
            continue
        existing_milestones = [
            it
            for it in queue.list(industry_id=rec.industry_id, limit=None)
            if str(it.claim_id).startswith("cycle_v2_milestone_") and it.status not in TERMINAL_STATUSES
        ]
        if not existing_milestones:
            playbook = load_playbook_for_industry(proj, rec.industry_id, rec.playbook_version)
            milestones = _derive_core_milestones(
                industry_id=rec.industry_id,
                industry_name=rec.industry_name,
                playbook=playbook,
                playbook_version=str(rec.playbook_version or "v2_cycle"),
                as_of_date=as_of_date,
            )
            for ms in milestones:
                if queue.get(ms.verification_id) is None:
                    queue.enqueue(ms, dedup_similar=False)
                    seeded_count += 1
            existing_milestones = [
                it
                for it in queue.list(industry_id=rec.industry_id, limit=None)
                if str(it.claim_id).startswith("cycle_v2_milestone_") and it.status not in TERMINAL_STATUSES
            ]
        rec.pending_verification_ids = [it.verification_id for it in existing_milestones]
        rec.updated_at = now_iso
        registry.save_record(rec)
        active_counts[rec.industry_name] = len(existing_milestones)

    return {
        "archived_legacy_count": len(archived_rows),
        "seeded_milestone_count": seeded_count,
        "active_milestones_by_industry": active_counts,
    }


def fast_forward_tg_watermarks(
    *,
    project_root: Path | str,
    as_of_date: str,
    lookback_days: int = 14,
) -> dict[str, Any]:
    """Fast-forward lagged Telegram watermarks to recent lookback window to prevent replay stalls."""
    proj = Path(project_root)
    reg_path = proj / "data" / "opportunity" / "watch_registry.json"
    registry = WatchRegistry(reg_path)
    cutoff = (date.fromisoformat(as_of_date) - timedelta(days=lookback_days)).isoformat()
    now_iso = datetime.now(timezone.utc).astimezone().isoformat()
    updated: dict[str, str] = {}

    for rec in registry.list(include_archived=False):
        if rec.status != WatchStatus.ACTIVE:
            continue
        wm = dict(rec.source_watermarks or {})
        changed = False
        for key, val in list(wm.items()):
            if "telegram" not in key.lower():
                continue
            if isinstance(val, dict):
                ts = str(val.get("last_event_time") or val.get("last_published_at") or val.get("cursor") or "")
                day = ts[:10]
                if not day or day < cutoff:
                    val_copy = dict(val)
                    val_copy["last_event_time"] = f"{cutoff}T00:00:00+08:00"
                    val_copy["note"] = f"fast_forwarded_by_cycle_v2_to_{cutoff}"
                    wm[key] = val_copy
                    changed = True
                    updated[rec.industry_name] = f"{day or 'empty'} -> {cutoff}"
        if changed:
            rec.source_watermarks = wm
            rec.updated_at = now_iso
            registry.save_record(rec)

    return {"fast_forwarded_count": len(updated), "updated": updated}


def compact_themes_current(
    *,
    project_root: Path | str,
    l1_rows: list[dict[str, Any]],
    as_of_date: str,
) -> dict[str, Any]:
    """Compact noisy 6,727-row themes_current.json down to clean ~110 L1 Cycle V2 tracks."""
    proj = Path(project_root)
    state_dir = proj / "data" / "state"
    themes_path = state_dir / "themes_current.json"
    backup_path = state_dir / "themes_current.legacy_backup.json"

    if themes_path.exists() and not backup_path.exists():
        try:
            raw = json.loads(themes_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict) and len(raw) > 500:
                shutil.copy2(themes_path, backup_path)
        except (OSError, json.JSONDecodeError):
            pass

    stage_to_legacy_theme_state = {
        "bottom_clearance": "dormant",
        "early_inflection": "ignition",
        "expectation_expansion": "main_wave",
        "trend_sustaining": "main_wave",
        "trend_cooling": "divergence",
        "expectation_priced_in": "fading",
        "falsified": "fading",
    }

    compacted: dict[str, Any] = {}
    for row in l1_rows:
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        stage = str(row.get("stage") or "bottom_clearance")
        leaders = [str(ld.get("code")) for ld in (row.get("core_leaders") or []) if ld.get("code")]
        compacted[name] = {
            "theme_id": name,
            "name": name,
            "state": stage_to_legacy_theme_state.get(stage, "dormant"),
            "state_since": str(row.get("early_triggered_at") or as_of_date),
            "last_seen_at": as_of_date,
            "dormancy_days": 0 if stage in {"early_inflection", "expectation_expansion", "trend_sustaining"} else 5,
            "core_pool": leaders[:3],
            "leader_pool": leaders[:5],
            "watch_pool": list(row.get("sample_codes") or leaders)[:10],
            "cycle_stage": stage,
            "cycle_stage_label": CYCLE_STAGE_LABELS.get(stage, stage),
            "expectation_rung": row.get("expectation_rung"),
            "archetype": row.get("archetype"),
            "sort_score": row.get("sort_score"),
            "is_watched": bool(row.get("is_watched")),
        }

    atomic_write_json(themes_path, compacted)
    return {"compacted_count": len(compacted), "path": str(themes_path)}


def run_initial_maintenance(
    *,
    project_root: Path | str,
    as_of_date: str | None = None,
) -> dict[str, Any]:
    day = as_of_date or date.today().isoformat()
    pv_res = archive_legacy_verifications_and_seed_milestones(project_root=project_root, as_of_date=day)
    wm_res = fast_forward_tg_watermarks(project_root=project_root, as_of_date=day)
    return {"as_of_date": day, "verifications": pv_res, "watermarks": wm_res}
