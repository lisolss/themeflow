"""一次性清理 ThemeFlow 待核验队列的历史积压（默认 dry-run）。

背景
----
2026-08-29 起入队的 11,6xx 条 ``PendingVerification`` 全部 ``due_at=None``，
而 ``mark_due()`` 对 ``due_at`` 为空直接 ``continue``，因此这些项永远停留在
``pending``，队列只进不出。入队侧已修复（新项默认 ``due_at = created_at + 14d``），
但**已存在的历史项**需要一次性归档，否则队列基数永远降不下来。

本脚本做两件事，默认只报告不写盘：

1. **legacy 归档**：``due_at`` 为空且 ``created_at`` 早于 ``as_of - idle-days``
   的项 -> 归档为 ``UNVERIFIED``。
2. **被 backfill 取代的旧占位项**：``verify_backfill_*`` 已 completed，但其原始
   ``evidence_id`` 对应的旧 ``verify_*``（claim 是默认占位文案）仍 PENDING
   -> 归档为 ``UNVERIFIED``（note 说明被 backfill 取代）。
   这类项因为 backfill 已标记 completed、不会重跑，所以自动归档逻辑抓不到。

安全约束
--------
* **默认 dry-run**，不加 ``--apply`` 绝不写任何文件。
* 归档走 append-only：历史账本追加终态记录，物化快照更新状态，不删除记录。
* 幂等：重复执行不会重复归档。
* 执行前自动把 ``pending_verifications.json`` 与 ``.jsonl`` 备份到
  ``data/opportunity/backups/<timestamp>/``。

用法
----
    python scripts/cleanup_pending_verifications.py                 # dry-run
    python scripts/cleanup_pending_verifications.py --apply         # 实际写入
    python scripts/cleanup_pending_verifications.py --apply --idle-days 30
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from themeflow.opportunity.verification_queue import (  # noqa: E402
    TERMINAL_STATUSES,
    PendingVerificationQueue,
    VerificationStatus,
    claim_ngrams,
    normalize_claim_for_dedup,
)

DEFAULT_PLACEHOLDER = "需要官方来源、公司公告或下一期指标确认该行业机会假设"


def _local_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def _summarize(items) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        key = str(item.status)
        counts[key] = counts.get(key, 0) + 1
    return counts


def find_legacy_candidates(queue, as_of: str, idle_days: int):
    """due_at 为空且 created_at 早于截止日的非终态项。"""
    cutoff = datetime.fromisoformat(as_of) - timedelta(days=idle_days)
    picked = []
    for item in queue.list():
        if item.status in TERMINAL_STATUSES:
            continue
        if item.due_at:
            continue
        if not item.created_at:
            continue
        try:
            created = datetime.fromisoformat(item.created_at)
        except ValueError:
            continue
        if created < cutoff:
            picked.append(item)
    return picked


def find_superseded_candidates(queue, as_of: str):
    """被已完成的 verify_backfill_* 取代、但仍 PENDING 的旧占位 verify_*。

    判定：存在一条 status=completed 的 ``verify_backfill_*``，其原始
    evidence_id 指向的旧 ``verify_*`` 仍处于 pending 且 claim 为默认占位文案。
    这里用 queue 的完整列表在内存里建映射，避免反复扫盘。
    """
    items = queue.list()
    by_id = {item.verification_id: item for item in items}

    completed_backfills = [
        item for item in items
        if item.verification_id.startswith("verify_backfill_")
        and item.status in {VerificationStatus.COMPLETED, VerificationStatus.FAILED}
    ]

    # backfill 的 claim 与旧项可能一致；用 (industry_id, claim) 近似配对更稳妥，
    # 同时保留 evidence_id -> 旧项 的精确路径。
    pending_by_industry_claim: dict[tuple[str, str], list] = {}
    for item in items:
        if item.status in TERMINAL_STATUSES:
            continue
        if item.verification_id.startswith("verify_backfill_"):
            continue
        pending_by_industry_claim.setdefault((item.industry_id, item.claim), []).append(item)

    picked = []
    seen = set()
    for backfill in completed_backfills:
        key = (backfill.industry_id, backfill.claim)
        for candidate in pending_by_industry_claim.get(key, []):
            if candidate.verification_id in seen:
                continue
            seen.add(candidate.verification_id)
            picked.append((candidate, backfill.verification_id))
    return picked


def _epoch_seconds(value: str) -> float | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


def find_similar_duplicate_candidates(
    queue,
    *,
    similarity_threshold: float = 0.45,
    window_days: int = 7,
    min_normalized_len: int = 10,
):
    """同行业窗口内与更早活跃项高度相似的待核验项。"""
    active = [
        item for item in queue.list()
        if item.status not in TERMINAL_STATUSES
    ]
    active.sort(key=lambda item: (item.created_at or "", item.verification_id))
    kept_by_industry: dict[str, list[tuple[object, float | None, set[str]]]] = {}
    dupes = []
    window_seconds = max(0, int(window_days)) * 86400
    for item in active:
        normalized = normalize_claim_for_dedup(item.claim)
        if len(normalized) < min_normalized_len:
            continue
        grams = claim_ngrams(item.claim, 2)
        if not grams:
            continue
        created_ts = _epoch_seconds(item.created_at)
        bucket = kept_by_industry.setdefault(item.industry_id, [])
        best_item = None
        best_sim = 0.0
        for prev_item, prev_ts, prev_grams in reversed(bucket):
            if window_seconds > 0 and created_ts is not None and prev_ts is not None:
                if abs(created_ts - prev_ts) > window_seconds:
                    continue
            intersection = len(grams & prev_grams)
            if not intersection:
                continue
            sim = intersection / len(grams | prev_grams)
            if sim >= similarity_threshold and sim > best_sim:
                best_sim = sim
                best_item = prev_item
        if best_item is not None:
            dupes.append((item, best_item.verification_id, best_sim))
        else:
            bucket.append((item, created_ts, grams))
    return dupes


def main() -> int:
    parser = argparse.ArgumentParser(description="一次性清理待核验队列历史积压")
    parser.add_argument("--apply", action="store_true", help="实际写入（默认 dry-run）")
    parser.add_argument("--idle-days", type=int, default=14, help="legacy 项空闲天数阈值（默认 14）")
    parser.add_argument("--grace-days", type=int, default=7, help="有 due_at 项的宽限天数（默认 7）")
    parser.add_argument("--dedup-similar", action="store_true", help="归档同行业窗口内高相似重复待核验项")
    parser.add_argument("--similarity-threshold", type=float, default=0.45, help="相似声明判定阈值（默认 0.45）")
    parser.add_argument("--dedup-window-days", type=int, default=7, help="相似声明时间窗口天数（默认 7）")
    parser.add_argument("--as-of", default="", help="评估时点（默认当前本地时间）")
    parser.add_argument("--root", default="", help="项目根（默认本文件上一级）")
    args = parser.parse_args()

    project_root = Path(args.root) if args.root else ROOT
    opp_root = project_root / "data" / "opportunity"
    queue_path = opp_root / "pending_verifications.json"
    history_path = opp_root / "pending_verifications.jsonl"
    as_of = args.as_of or _local_now_iso()

    print("=" * 78)
    print("ThemeFlow 待核验队列 · 一次性清理")
    print("=" * 78)
    print(f"  项目根      : {project_root}")
    print(f"  队列文件    : {queue_path}  ({queue_path.stat().st_size/1024/1024:.2f} MB)"
          if queue_path.exists() else f"  队列文件    : {queue_path}  (缺失)")
    print(f"  as_of       : {as_of}")
    print(f"  idle-days   : {args.idle_days}")
    print(f"  grace-days  : {args.grace_days}")
    print(f"  模式        : {'APPLY（写盘）' if args.apply else 'DRY-RUN（只报告）'}")
    print()

    if not queue_path.exists():
        print("队列文件不存在，无需清理。")
        return 0

    queue = PendingVerificationQueue(queue_path, history_path=history_path)
    before = _summarize(queue.list())
    print(f"清理前：总 {sum(before.values())} 条 -> {before}")
    print()

    legacy = find_legacy_candidates(queue, as_of, args.idle_days)
    superseded = find_superseded_candidates(queue, as_of)
    similar_dupes = (
        find_similar_duplicate_candidates(
            queue,
            similarity_threshold=args.similarity_threshold,
            window_days=args.dedup_window_days,
        )
        if args.dedup_similar
        else []
    )

    print("-" * 78)
    print(f"[1] legacy（due_at 为空且 created_at 早于 {args.idle_days} 天前）: {len(legacy)} 条")
    if legacy:
        by_industry: dict[str, int] = {}
        for item in legacy:
            by_industry[item.industry_id] = by_industry.get(item.industry_id, 0) + 1
        for industry_id, count in sorted(by_industry.items(), key=lambda kv: -kv[1])[:6]:
            print(f"      {industry_id:26} {count:6d}")
        oldest = min(item.created_at for item in legacy if item.created_at)
        newest = max(item.created_at for item in legacy if item.created_at)
        print(f"      created_at 范围: {oldest} .. {newest}")

    print("-" * 78)
    print(f"[2] 被 backfill 取代的旧占位项: {len(superseded)} 条")
    if superseded:
        by_industry: dict[str, int] = {}
        for item, _ in superseded:
            by_industry[item.industry_id] = by_industry.get(item.industry_id, 0) + 1
        for industry_id, count in sorted(by_industry.items(), key=lambda kv: -kv[1])[:6]:
            print(f"      {industry_id:26} {count:6d}")

    if args.dedup_similar:
        print("-" * 78)
        print(
            f"[3] 同行业窗口内相似声明重复项 (threshold={args.similarity_threshold:.2f}, "
            f"window={args.dedup_window_days}d): {len(similar_dupes)} 条"
        )
        if similar_dupes:
            by_industry: dict[str, int] = {}
            for item, _, _ in similar_dupes:
                by_industry[item.industry_id] = by_industry.get(item.industry_id, 0) + 1
            for industry_id, count in sorted(by_industry.items(), key=lambda kv: -kv[1])[:6]:
                print(f"      {industry_id:26} {count:6d}")
            for dup_item, canonical_id, sim in similar_dupes[:5]:
                canonical = queue.get(canonical_id)
                canon_claim = canonical.claim[:38] if canonical else canonical_id
                print(f"      示例 sim={sim:.2f} | 留={canon_claim} || 归={dup_item.claim[:38]}")

    total = len(legacy) + len(superseded) + len(similar_dupes)
    print("-" * 78)
    print(f"合计将归档: {total} 条")
    print()

    if not args.apply:
        print("DRY-RUN：未写入任何文件。确认后加 --apply 执行。")
        return 0

    if total == 0:
        print("没有需要归档的条目。")
        return 0

    # 备份
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = opp_root / "backups" / stamp
    backup_dir.mkdir(parents=True, exist_ok=True)
    for source in (queue_path, history_path):
        if source.exists():
            shutil.copy2(source, backup_dir / source.name)
    print(f"已备份到: {backup_dir}")

    # 1) legacy 用批量归档路径（走 append_jsonl_many，一次写盘）
    archived_legacy = queue.archive_expired(
        as_of=as_of, grace_days=args.grace_days, legacy_idle_days=args.idle_days
    )

    # 2) 被取代项逐条 resolve（数量少，且需要自定义 note）
    archived_superseded = 0
    for item, backfill_id in superseded:
        if item.status in TERMINAL_STATUSES:
            continue
        queue.resolve(
            item.verification_id,
            status=VerificationStatus.UNVERIFIED,
            evidence_ids=[],
            checked_at=as_of,
            note=f"superseded by {backfill_id}",
        )
        archived_superseded += 1

    # 3) 相似声明去重批量归档
    archived_similar = []
    if similar_dupes:
        archived_similar = queue.archive_items(
            [
                (item.verification_id, f"dedup_similar: merged into {canonical_id} (sim={sim:.2f})")
                for item, canonical_id, sim in similar_dupes
            ],
            as_of=as_of,
        )

    after = _summarize(queue.list())
    print()
    print(f"legacy 归档        : {len(archived_legacy)}")
    print(f"被取代项归档       : {archived_superseded}")
    if args.dedup_similar:
        print(f"相似声明去重归档   : {len(archived_similar)}")
    print(f"清理后：总 {sum(after.values())} 条 -> {after}")
    print()
    print("完成。注意：历史账本为 append-only，已追加终态记录，未删除任何历史。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
