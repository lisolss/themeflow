from __future__ import annotations

from pathlib import Path
from typing import Any

from themeflow.core.archive import append_jsonl, read_jsonl
from themeflow.opportunity.models import CanonicalEvent, EvidenceUnit, OpportunitySnapshot

# 文件签名 = (mtime_ns, size)。用于在外部进程追加后自动失效内存索引。
_Signature = tuple[int, int]


def _signature(path: Path) -> _Signature | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


class OpportunityStore:
    """Append-only evidence/event/snapshot store with point-in-time reads.

    性能说明（2026-10-22 改造）：
    原实现每个读写方法都 ``read_jsonl(整个文件)``。在 evidence_units.jsonl
    17 MB / snapshots 58 MB 的规模下，单次 ``evidence_for()`` 要约 198 ms；
    ``_verify_record`` 对每个待核验项调用一次，11,600 项 → 约 38 分钟。

    现在改为**进程内索引 + 文件签名失效**：
      - 首次读取按 ``(mtime_ns, size)`` 建索引并缓存；
      - 后续读取直接走内存（PIT 过滤仍逐条判断 ``available_at <= as_of``）；
      - 本实例追加记录时，同步更新内存索引并把签名刷新为落盘后的值；
      - 如果文件被**外部进程**改过（签名变化），下次读取自动重建索引。

    语义保持：结果集合、排序键、去重规则与改造前逐一相同。
    """

    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.evidence_path = self.root / "evidence_units.jsonl"
        self.events_path = self.root / "canonical_events.jsonl"
        self.snapshots_path = self.root / "opportunity_snapshots.jsonl"
        self.transitions_path = self.root / "opportunity_transitions.jsonl"

        # ---- evidence ----
        self._evidence_sig: _Signature | None = None
        self._evidence_by_id: dict[str, EvidenceUnit] = {}
        self._evidence_by_industry: dict[str, list[EvidenceUnit]] = {}

        # ---- events（同 id 多 revision；必须先按 as_of 过滤再去重，见 events_for）----
        self._events_sig: _Signature | None = None
        self._events_by_industry: dict[str, list[CanonicalEvent]] = {}

        # ---- snapshots ----
        self._snapshots_sig: _Signature | None = None
        self._snapshots_by_id: dict[str, OpportunitySnapshot] = {}
        self._snapshots_by_industry: dict[str, list[OpportunitySnapshot]] = {}

        # ---- transitions ----
        self._transitions_sig: _Signature | None = None
        self._transitions_by_id: dict[str, dict[str, Any]] = {}
        self._transitions_by_industry: dict[str, list[dict[str, Any]]] = {}

    # ------------------------------------------------------------------
    # 索引构建
    # ------------------------------------------------------------------
    def _ensure_evidence(self) -> None:
        sig = _signature(self.evidence_path)
        if sig == self._evidence_sig:
            return
        by_id: dict[str, EvidenceUnit] = {}
        by_industry: dict[str, list[EvidenceUnit]] = {}
        for row in read_jsonl(self.evidence_path):
            if not isinstance(row, dict):
                continue
            try:
                item = EvidenceUnit.from_dict(row)
            except (TypeError, ValueError):
                continue
            by_id[item.evidence_id] = item
            by_industry.setdefault(item.industry_id, []).append(item)
        self._evidence_by_id = by_id
        self._evidence_by_industry = by_industry
        self._evidence_sig = sig

    def _ensure_events(self) -> None:
        sig = _signature(self.events_path)
        if sig == self._events_sig:
            return
        by_industry: dict[str, list[CanonicalEvent]] = {}
        for row in read_jsonl(self.events_path):
            if not isinstance(row, dict):
                continue
            try:
                item = CanonicalEvent.from_dict(row)
            except (TypeError, ValueError):
                continue
            # 保存**全部 revision**：PIT 语义要求先按 available_at 过滤，
            # 再在可见集合内取最新 revision。若在此处先折叠成单条，
            # 查询历史 as_of 时会漏掉当时的旧 revision（曾因此导致
            # test_opportunity_tracker 的 as_of=09:10 用例失败）。
            by_industry.setdefault(item.industry_id, []).append(item)
        self._events_by_industry = by_industry
        self._events_sig = sig

    def _ensure_snapshots(self) -> None:
        sig = _signature(self.snapshots_path)
        if sig == self._snapshots_sig:
            return
        by_id: dict[str, OpportunitySnapshot] = {}
        by_industry: dict[str, list[OpportunitySnapshot]] = {}
        for row in read_jsonl(self.snapshots_path):
            if not isinstance(row, dict):
                continue
            try:
                item = OpportunitySnapshot.from_dict(row)
            except (TypeError, ValueError):
                continue
            by_id[item.snapshot_id] = item
            by_industry.setdefault(item.industry_id, []).append(item)
        self._snapshots_by_id = by_id
        self._snapshots_by_industry = by_industry
        self._snapshots_sig = sig

    def _ensure_transitions(self) -> None:
        sig = _signature(self.transitions_path)
        if sig == self._transitions_sig:
            return
        by_id: dict[str, dict[str, Any]] = {}
        by_industry: dict[str, list[dict[str, Any]]] = {}
        for row in read_jsonl(self.transitions_path):
            if not isinstance(row, dict):
                continue
            transition_id = str(row.get("transition_id") or "")
            if transition_id:
                by_id[transition_id] = dict(row)
            industry_id = str(row.get("industry_id") or "")
            by_industry.setdefault(industry_id, []).append(dict(row))
        self._transitions_by_id = by_id
        self._transitions_by_industry = by_industry
        self._transitions_sig = sig

    # ------------------------------------------------------------------
    # 追加（写入后同步内存索引，避免下一次全量重读）
    # ------------------------------------------------------------------
    def append_evidence(self, evidence: EvidenceUnit) -> bool:
        self._ensure_evidence()
        if evidence.evidence_id in self._evidence_by_id:
            return False
        append_jsonl(self.evidence_path, evidence.to_dict())
        self._evidence_by_id[evidence.evidence_id] = evidence
        self._evidence_by_industry.setdefault(evidence.industry_id, []).append(evidence)
        self._evidence_sig = _signature(self.evidence_path)
        return True

    def append_event(self, event: CanonicalEvent) -> bool:
        self._ensure_events()
        bucket = self._events_by_industry.setdefault(event.industry_id, [])
        # "最新"= 全部 revision 中 (revision, available_at) 最大者
        latest: CanonicalEvent | None = None
        for row in bucket:
            if row.event_id != event.event_id:
                continue
            if latest is None or (
                int(row.revision or 1), row.available_at
            ) > (
                int(latest.revision or 1), latest.available_at
            ):
                latest = row
        if latest is None:
            event.revision = max(1, int(event.revision or 1))
            append_jsonl(self.events_path, event.to_dict())
            bucket.append(event)
            self._events_sig = _signature(self.events_path)
            return True

        merged_source_families = list(dict.fromkeys([
            *latest.source_family_ids,
            *(str(value) for value in event.source_family_ids if str(value)),
        ]))
        merged_evidence_ids = list(dict.fromkeys([
            *latest.evidence_ids,
            *(str(value) for value in event.evidence_ids if str(value)),
        ]))
        if (
            merged_source_families == latest.source_family_ids
            and merged_evidence_ids == latest.evidence_ids
            and event.available_at <= latest.available_at
        ):
            return False
        merged = CanonicalEvent(
            event_id=latest.event_id,
            industry_id=latest.industry_id,
            fingerprint=latest.fingerprint,
            event_type=latest.event_type,
            source_family_ids=merged_source_families,
            evidence_ids=merged_evidence_ids,
            novelty=latest.novelty,
            occurred_at=min(latest.occurred_at, event.occurred_at),
            available_at=event.available_at,
            playbook_version=event.playbook_version or latest.playbook_version,
            supersedes_event_id=latest.event_id,
            revision=int(latest.revision or 1) + 1,
        )
        append_jsonl(self.events_path, merged.to_dict())
        bucket.append(merged)
        self._events_sig = _signature(self.events_path)
        return True

    def append_snapshot(self, snapshot: OpportunitySnapshot) -> bool:
        self._ensure_snapshots()
        if snapshot.snapshot_id in self._snapshots_by_id:
            return False
        append_jsonl(self.snapshots_path, snapshot.to_dict())
        self._snapshots_by_id[snapshot.snapshot_id] = snapshot
        self._snapshots_by_industry.setdefault(snapshot.industry_id, []).append(snapshot)
        self._snapshots_sig = _signature(self.snapshots_path)
        return True

    def append_transition(self, payload: dict[str, Any]) -> bool:
        transition_id = str(payload.get("transition_id") or "")
        if not transition_id:
            raise ValueError("transition_id is required")
        self._ensure_transitions()
        if transition_id in self._transitions_by_id:
            return False
        stored = dict(payload)
        append_jsonl(self.transitions_path, stored)
        self._transitions_by_id[transition_id] = stored
        industry_id = str(stored.get("industry_id") or "")
        self._transitions_by_industry.setdefault(industry_id, []).append(stored)
        self._transitions_sig = _signature(self.transitions_path)
        return True

    # ------------------------------------------------------------------
    # 读取（PIT 语义与排序键与改造前一致）
    # ------------------------------------------------------------------
    def evidence_for(self, industry_id: str, *, as_of: str | None = None) -> list[EvidenceUnit]:
        self._ensure_evidence()
        rows: list[EvidenceUnit] = [
            item
            for item in self._evidence_by_industry.get(industry_id, ())
            if as_of is None or item.available_at <= as_of
        ]
        return sorted(rows, key=lambda item: (item.available_at, item.evidence_id))

    def events_for(self, industry_id: str, *, as_of: str | None = None) -> list[CanonicalEvent]:
        """PIT 语义：**先**按 available_at 过滤，**再**在可见集合内取每个 event_id 的最新 revision。

        顺序不可颠倒。若先折叠 revision 再过滤，查询历史 as_of 时会丢掉当时可见的
        旧 revision（例如 event 在 09:00 为 r1、09:30 为 r2，查 as_of=09:10 应看到 r1）。
        """
        self._ensure_events()
        latest: dict[str, CanonicalEvent] = {}
        for item in self._events_by_industry.get(industry_id, ()):
            if as_of is not None and item.available_at > as_of:
                continue
            current = latest.get(item.event_id)
            if current is None or (
                int(item.revision or 1), item.available_at
            ) > (
                int(current.revision or 1), current.available_at
            ):
                latest[item.event_id] = item
        rows = list(latest.values())
        return sorted(rows, key=lambda item: (item.available_at, item.event_id))

    def snapshots_for(self, industry_id: str, *, as_of: str | None = None) -> list[OpportunitySnapshot]:
        self._ensure_snapshots()
        rows: list[OpportunitySnapshot] = [
            item
            for item in self._snapshots_by_industry.get(industry_id, ())
            if as_of is None or item.evaluation_as_of <= as_of
        ]
        return sorted(rows, key=lambda item: (item.evaluation_as_of, item.snapshot_id))

    def transitions_for(self, industry_id: str, *, as_of: str | None = None) -> list[dict[str, Any]]:
        self._ensure_transitions()
        rows: list[dict[str, Any]] = []
        for row in self._transitions_by_industry.get(industry_id, ()):
            changed_at = str(row.get("evaluation_as_of") or row.get("available_at") or "")
            if as_of is not None and changed_at > as_of:
                continue
            rows.append(dict(row))
        return sorted(rows, key=lambda row: (str(row.get("evaluation_as_of") or ""), str(row.get("transition_id") or "")))

    def latest_snapshot(self, industry_id: str, *, as_of: str | None = None) -> OpportunitySnapshot | None:
        rows = self.snapshots_for(industry_id, as_of=as_of)
        return rows[-1] if rows else None
