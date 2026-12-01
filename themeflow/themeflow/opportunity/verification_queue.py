from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
import re
from typing import Any

from themeflow.core.archive import append_jsonl, append_jsonl_many, atomic_write_json, read_jsonl


class VerificationStatus(str, Enum):
    PENDING = "pending"
    DUE = "due"
    COMPLETED = "completed"
    FAILED = "failed"
    OVERDUE = "overdue"
    UNVERIFIED = "unverified"


TERMINAL_STATUSES = {
    VerificationStatus.COMPLETED,
    VerificationStatus.FAILED,
    VerificationStatus.UNVERIFIED,
}


@dataclass(slots=True)
class PendingVerification:
    verification_id: str
    industry_id: str
    claim_id: str
    claim: str
    expected_at: str | None
    due_at: str | None
    source_refs: list[str]
    pass_conditions: list[str]
    fail_conditions: list[str]
    playbook_version: str
    created_at: str
    available_at: str
    status: VerificationStatus = VerificationStatus.PENDING
    last_checked_at: str | None = None
    result_evidence_ids: list[str] = field(default_factory=list)
    note: str = ""
    revision: int = 1
    updated_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["status"] = self.status.value
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "PendingVerification":
        required = (
            "verification_id", "industry_id", "claim_id", "claim", "expected_at", "due_at",
            "source_refs", "pass_conditions", "fail_conditions", "playbook_version", "created_at",
            "available_at", "status", "revision",
        )
        missing = [key for key in required if key not in payload]
        if missing:
            raise ValueError(f"PendingVerification missing required fields: {', '.join(missing)}")
        values = dict(payload)
        values["status"] = VerificationStatus(values["status"])
        return cls(**{key: values.get(key) for key in cls.__dataclass_fields__})


class PendingVerificationQueue:
    """Materialized queue plus append-only revision history."""

    SCHEMA_VERSION = "pending_verifications_v1"

    def __init__(self, path: Path | str, *, history_path: Path | str | None = None):
        self.path = Path(path)
        self.history_path = Path(history_path) if history_path else self.path.with_name(f"{self.path.stem}_history.jsonl")
        self._current: dict[str, PendingVerification] = {}
        self._history: list[dict[str, Any]] = []
        # 过期扫描下界缓存：(最老 created_at, 最老 due_at)。None = 需重算。
        self._expiry_bounds: tuple[str, str] | None = None
        # 非终态声明 bigram 索引缓存：verification_id -> (industry_id, created_at, grams)。
        self._active_claim_grams: dict[str, tuple[str, str, set[str]]] | None = None
        self._load()

    def enqueue(
        self,
        item: PendingVerification,
        *,
        dedup_similar: bool = False,
        similarity_threshold: float = 0.45,
        window_days: int = 7,
    ) -> PendingVerification:
        self._validate_new(item)
        existing = self._current.get(item.verification_id)
        if existing is not None:
            if self._identity(existing) != self._identity(item):
                raise ValueError(f"conflicting verification payload: {item.verification_id}")
            return self._merge_source_refs(existing, item)
        if dedup_similar:
            match = self.find_similar_active(
                item.industry_id,
                item.claim,
                as_of=item.created_at,
                similarity_threshold=similarity_threshold,
                window_days=window_days,
            )
            if match is not None:
                existing_similar = self._current[match[0].verification_id]
                return self._merge_source_refs(existing_similar, item)
        item.status = VerificationStatus.PENDING
        item.revision = 1
        item.updated_at = item.available_at or item.created_at
        return self._record(item)

    def _merge_source_refs(self, existing: PendingVerification, item: PendingVerification) -> PendingVerification:
        merged_source_refs = list(dict.fromkeys([
            *existing.source_refs,
            *(str(value).strip() for value in item.source_refs if str(value).strip()),
        ]))
        if merged_source_refs == existing.source_refs:
            return self._copy(existing)
        payload = existing.to_dict()
        payload["source_refs"] = merged_source_refs
        payload["revision"] = existing.revision + 1
        payload["available_at"] = item.available_at or existing.available_at
        payload["updated_at"] = item.available_at or item.created_at or existing.updated_at
        return self._record(PendingVerification.from_dict(payload))

    def _ensure_active_claim_grams(self) -> dict[str, tuple[str, str, set[str]]]:
        if self._active_claim_grams is None:
            cache: dict[str, tuple[str, str, set[str]]] = {}
            for verification_id, item in self._current.items():
                if item.status in TERMINAL_STATUSES:
                    continue
                grams = claim_ngrams(item.claim, 2)
                if grams:
                    cache[verification_id] = (item.industry_id, item.created_at, grams)
            self._active_claim_grams = cache
        return self._active_claim_grams

    def find_similar_active(
        self,
        industry_id: str,
        claim: str,
        *,
        as_of: str | None = None,
        similarity_threshold: float = 0.45,
        window_days: int = 7,
        min_normalized_len: int = 10,
    ) -> tuple[PendingVerification, float] | None:
        normalized = normalize_claim_for_dedup(claim)
        if len(normalized) < min_normalized_len:
            return None
        grams = claim_ngrams(claim, 2)
        if not grams:
            return None
        best_id = ""
        best_sim = 0.0
        for verification_id, (item_ind, created_at, prev_grams) in self._ensure_active_claim_grams().items():
            if item_ind != industry_id:
                continue
            if not _within_window_days(created_at, as_of, window_days):
                continue
            intersection = len(grams & prev_grams)
            if not intersection:
                continue
            sim = intersection / len(grams | prev_grams)
            if sim >= similarity_threshold and sim > best_sim:
                best_sim = sim
                best_id = verification_id
        if not best_id:
            return None
        matched = self._current.get(best_id)
        if matched is None:
            return None
        return self._copy(matched), best_sim

    def get(self, verification_id: str, *, as_of: str | None = None) -> PendingVerification | None:
        if as_of is None:
            value = self._current.get(verification_id)
            return self._copy(value) if value else None
        candidates = [
            row for row in self._history
            if row.get("verification_id") == verification_id and _at_or_before(str(row.get("available_at") or row.get("updated_at") or ""), as_of)
        ]
        if not candidates:
            return None
        row = max(candidates, key=lambda value: (int(value.get("revision") or 0), str(value.get("available_at") or value.get("updated_at") or "")))
        return PendingVerification.from_dict(row)

    def list(
        self,
        *,
        industry_id: str | None = None,
        statuses: set[VerificationStatus] | None = None,
        as_of: str | None = None,
        limit: int | None = None,
    ) -> list[PendingVerification]:
        if as_of is None:
            rows = [self._copy(item) for item in self._current.values()]
        else:
            ids = sorted({str(row.get("verification_id")) for row in self._history if row.get("verification_id")})
            rows = [item for item in (self.get(verification_id, as_of=as_of) for verification_id in ids) if item is not None]
        if industry_id is not None:
            rows = [item for item in rows if item.industry_id == industry_id]
        if statuses is not None:
            rows = [item for item in rows if item.status in statuses]
        rows = sorted(rows, key=lambda item: (item.due_at or "9999", item.created_at, item.verification_id))
        # limit 在排序之后应用，保证「前 N 条」语义稳定（GUI 只需展示最近若干条）。
        if limit is not None and limit >= 0:
            rows = rows[:limit]
        return rows

    def count(self, *, industry_id: str | None = None, statuses: set[VerificationStatus] | None = None) -> int:
        """只计数不构造对象，避免为了一个数字反序列化上千条记录。"""
        if industry_id is None and statuses is None:
            return len(self._current)
        rows = self._current.values()
        if industry_id is not None:
            rows = [item for item in rows if item.industry_id == industry_id]
        if statuses is not None:
            rows = [item for item in rows if item.status in statuses]
        return len(list(rows))

    def history(self, verification_id: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self._history if row.get("verification_id") == verification_id]

    # -- 过期扫描下界缓存 -------------------------------------------------
    def _invalidate_expiry_bounds(self) -> None:
        self._expiry_bounds = None

    def _compute_expiry_bounds(self) -> tuple[str, str]:
        """返回 (全部非终态项的最老 created_at, 全部非终态项的最老 due_at)。"""
        oldest_created = ""
        oldest_due = ""
        for item in self._current.values():
            if item.status in TERMINAL_STATUSES:
                continue
            if item.created_at and (not oldest_created or item.created_at < oldest_created):
                oldest_created = item.created_at
            if item.due_at and (not oldest_due or item.due_at < oldest_due):
                oldest_due = item.due_at
        return oldest_created, oldest_due

    def _expiry_candidate_possible(
        self,
        current_time: datetime,
        grace_days: int,
        idle_cutoff: datetime | None,
    ) -> bool:
        """O(1) 快速否定：本轮是否**不可能**存在需要归档的条目。

        归档有两类判据，各用对应下界判断：
          - 有 due_at：需 ``current_time > due_at + grace_days``。
            最老 due_at 都不满足 -> 全部不满足。
          - 无 due_at（历史遗留，仅当 ``idle_cutoff`` 非 None 时启用）：
            需 ``created_at < idle_cutoff``。用全部非终态项的最老 created_at
            作为下界即可（有 due_at 的项 created_at 可能更早，但那只会造成
            "多扫一遍"，不会漏归档）。
        缓存会在入队/状态变更时失效。
        """
        if self._expiry_bounds is None:
            self._expiry_bounds = self._compute_expiry_bounds()
        oldest_created, oldest_due = self._expiry_bounds
        if oldest_due:
            try:
                if current_time > datetime.fromisoformat(oldest_due) + timedelta(days=grace_days):
                    return True
            except ValueError:
                return True
        if idle_cutoff is not None and oldest_created:
            try:
                if datetime.fromisoformat(oldest_created) < idle_cutoff:
                    return True
            except ValueError:
                return True
        return False

    def mark_due(self, *, as_of: str, overdue_after_minutes: int = 0) -> list[PendingVerification]:
        if overdue_after_minutes < 0:
            raise ValueError("overdue_after_minutes must be non-negative")
        changed: list[PendingVerification] = []
        current_time = datetime.fromisoformat(as_of)
        for item in list(self._current.values()):
            if item.status in TERMINAL_STATUSES or not item.due_at:
                continue
            due_time = datetime.fromisoformat(item.due_at)
            if current_time < due_time:
                continue
            target = VerificationStatus.OVERDUE if current_time > due_time + timedelta(minutes=overdue_after_minutes) else VerificationStatus.DUE
            if item.status == target or item.status == VerificationStatus.OVERDUE:
                continue
            # 批量路径：这里不逐条落盘，循环结束后统一写一次物化快照。
            # 每条都全量重写 pending_verifications.json（生产 14.9 MB）会把
            # 一次 mark_due 放大成 N 次原子写（N=1 万时是上百 GB 写放大）。
            changed.append(
                self._transition(item, target, changed_at=as_of, checked_at=item.last_checked_at, save=False)
            )
        if changed:
            self._save_current()
        return changed

    def archive_expired(
        self,
        *,
        as_of: str,
        grace_days: int = 7,
        legacy_idle_days: int | None = None,
    ) -> list[PendingVerification]:
        """把长期悬而未决的待核验项归档为 ``UNVERIFIED``，让队列能够收敛。

        两类会被归档：

        1. **有 due_at 且超期** —— ``as_of > due_at + grace_days``。
           这是**常规不变量**，每次运行都应执行（新入队项已默认带
           ``due_at = created_at + 14d``），保证队列长期不膨胀。
        2. **历史遗留项（due_at 为空）** —— ``legacy_idle_days`` 为 None 时**不处理**。
           早期入队未设 ``due_at``，``mark_due`` 会永久跳过，需要一次性清理；
           但那是一次性的历史数据修复，不应作为每轮自动行为（会把上万条
           生产记录改状态）。请用 ``scripts/cleanup_pending_verifications.py``
           显式执行，或在调用处显式传入 ``legacy_idle_days``。

        归档不删除任何记录：``append-only`` 历史账本仍然逐条追加一条终态记录，
        只是物化快照中的状态从 pending 变为 unverified。幂等。

        Args:
            as_of: 评估时点。
            grace_days: 有 due_at 的项超期多少天后归档。
            legacy_idle_days: 兼容历史遗留项（due_at 为空）的空闲天数；
                None = 跳过该分支。

        Returns:
            本次被归档的条目（按 verification_id 排序，便于稳定比较）。
        """
        if grace_days < 0 or (legacy_idle_days is not None and legacy_idle_days < 0):
            raise ValueError("grace_days and legacy_idle_days must be non-negative")
        current_time = datetime.fromisoformat(as_of)
        scan_legacy = legacy_idle_days is not None
        idle_cutoff = current_time - timedelta(days=legacy_idle_days) if scan_legacy else None
        # 快路径：维护"最老待处理项"的下界。若连最老的都没到阈值，本轮无需扫描，
        # 避免每轮 run_once 都为归档遍历上万条（实测 3.6 s/轮）。
        if not self._expiry_candidate_possible(current_time, grace_days, idle_cutoff):
            return []
        archived: list[PendingVerification] = []
        history_rows: list[dict[str, Any]] = []
        for item in list(self._current.values()):
            if item.status in TERMINAL_STATUSES:
                continue
            reason = ""
            if item.due_at:
                try:
                    due_time = datetime.fromisoformat(item.due_at)
                except ValueError:
                    due_time = None
                if due_time is not None and current_time > due_time + timedelta(days=grace_days):
                    reason = f"expired: due_at={item.due_at} exceeded grace_days={grace_days}"
            elif scan_legacy and item.created_at:
                try:
                    created_time = datetime.fromisoformat(item.created_at)
                except ValueError:
                    created_time = None
                if created_time is not None and idle_cutoff is not None and created_time < idle_cutoff:
                    reason = (
                        f"expired: legacy pending without due_at, created_at={item.created_at} "
                        f"older than idle_days={legacy_idle_days}"
                    )
            if not reason:
                continue
            # 批量路径内联 _transition 的逻辑，但不逐条 deepcopy / 逐条写盘：
            # 8,800 条逐条 _record 会产生 8,800 次 dataclasses.asdict + deepcopy
            # + 8,800 次 open/mkdir（实测 3.6 s）。
            payload = item.to_dict()
            payload["status"] = VerificationStatus.UNVERIFIED.value
            payload["revision"] = item.revision + 1
            payload["updated_at"] = as_of
            payload["available_at"] = as_of
            payload["last_checked_at"] = as_of
            payload["result_evidence_ids"] = []
            payload["note"] = reason
            updated = PendingVerification.from_dict(payload)
            history_rows.append(payload)
            self._current[item.verification_id] = updated
            archived.append(updated)
        if archived:
            append_jsonl_many(self.history_path, history_rows)
            self._history.extend(dict(row) for row in history_rows)
            self._save_current()
            self._invalidate_expiry_bounds()
            self._active_claim_grams = None
        archived.sort(key=lambda entry: entry.verification_id)
        return archived

    def archive_items(
        self,
        entries: list[tuple[str, str]],
        *,
        as_of: str,
    ) -> list[PendingVerification]:
        """批量把指定条目归档为 ``UNVERIFIED``，一次写历史账本与物化快照。"""
        archived: list[PendingVerification] = []
        history_rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for verification_id, note in entries:
            if verification_id in seen:
                continue
            seen.add(verification_id)
            item = self._current.get(verification_id)
            if item is None or item.status in TERMINAL_STATUSES:
                continue
            payload = item.to_dict()
            payload["status"] = VerificationStatus.UNVERIFIED.value
            payload["revision"] = item.revision + 1
            payload["updated_at"] = as_of
            payload["available_at"] = as_of
            payload["last_checked_at"] = as_of
            payload["result_evidence_ids"] = []
            payload["note"] = note
            updated = PendingVerification.from_dict(payload)
            history_rows.append(payload)
            self._current[verification_id] = updated
            archived.append(updated)
        if archived:
            append_jsonl_many(self.history_path, history_rows)
            self._history.extend(dict(row) for row in history_rows)
            self._save_current()
            self._invalidate_expiry_bounds()
            self._active_claim_grams = None
        archived.sort(key=lambda entry: entry.verification_id)
        return archived

    def resolve(
        self,
        verification_id: str,
        *,
        status: VerificationStatus,
        evidence_ids: list[str],
        checked_at: str,
        note: str = "",
        save: bool = True,
    ) -> PendingVerification:
        """把一条待核验项推到终态。

        ``save`` 仅为批量调用方提供（keyword-only，默认 True）：传 False 时只更新内存
        与历史账本，不改写物化快照；批量循环结束后调用方必须自己调用一次
        :meth:`flush`，否则 ``pending_verifications.json`` 会落后于历史账本。
        """
        status = VerificationStatus(status)
        if status not in TERMINAL_STATUSES:
            raise ValueError("resolve status must be completed, failed, or unverified")
        item = self._require(verification_id)
        if item.status in TERMINAL_STATUSES:
            if item.status == status and item.result_evidence_ids == list(evidence_ids) and item.note == note:
                return self._copy(item)
            raise ValueError(f"verification already resolved: {verification_id}")
        if status in {VerificationStatus.COMPLETED, VerificationStatus.FAILED} and not evidence_ids:
            raise ValueError(f"{status.value} verification requires evidence_ids")
        return self._transition(
            item,
            status,
            changed_at=checked_at,
            checked_at=checked_at,
            evidence_ids=evidence_ids,
            note=note,
            save=save,
        )

    def flush(self) -> None:
        """把内存状态写回物化快照文件（批量调用 save=False 后使用）。"""
        self._save_current()

    def _transition(
        self,
        current: PendingVerification,
        status: VerificationStatus,
        *,
        changed_at: str,
        checked_at: str | None,
        evidence_ids: list[str] | None = None,
        note: str | None = None,
        save: bool = True,
    ) -> PendingVerification:
        payload = current.to_dict()
        payload["status"] = status.value
        payload["revision"] = current.revision + 1
        payload["updated_at"] = changed_at
        payload["available_at"] = changed_at
        payload["last_checked_at"] = checked_at
        if evidence_ids is not None:
            payload["result_evidence_ids"] = list(dict.fromkeys(str(item) for item in evidence_ids if str(item)))
        if note is not None:
            payload["note"] = note
        return self._record(PendingVerification.from_dict(payload), save=save)

    def _record(self, item: PendingVerification, *, save: bool = True) -> PendingVerification:
        row = item.to_dict()
        append_jsonl(self.history_path, row)
        self._history.append(dict(row))
        self._current[item.verification_id] = self._copy(item)
        # 状态或集合变了，过期扫描下界必须重算，否则会漏归档。
        self._invalidate_expiry_bounds()
        if self._active_claim_grams is not None:
            if item.status in TERMINAL_STATUSES:
                self._active_claim_grams.pop(item.verification_id, None)
            else:
                grams = claim_ngrams(item.claim, 2)
                if grams:
                    self._active_claim_grams[item.verification_id] = (item.industry_id, item.created_at, grams)
        if save:
            self._save_current()
        return self._copy(item)

    def _load(self) -> None:
        history_rows = [row for row in read_jsonl(self.history_path) if isinstance(row, dict)]
        valid_history: list[dict[str, Any]] = []
        for row in history_rows:
            try:
                item = PendingVerification.from_dict(row)
            except (TypeError, ValueError):
                continue
            valid_history.append(item.to_dict())
        self._history = valid_history
        if self._history:
            for row in self._history:
                item = PendingVerification.from_dict(row)
                existing = self._current.get(item.verification_id)
                if existing is None or item.revision > existing.revision:
                    self._current[item.verification_id] = item
            return
        if not self.path.exists():
            return
        try:
            import json
            payload = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return
        rows = payload.get("records", []) if isinstance(payload, dict) else []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            try:
                item = PendingVerification.from_dict(row)
            except (TypeError, ValueError):
                continue
            self._current[item.verification_id] = item

    def _save_current(self) -> None:
        # 排序键与 list() 完全一致，但直接序列化 _current，避免为一次落盘把
        # 上千条记录先深拷贝两遍（生产 11,600 条时单次可达 0.1s 级）。
        rows = sorted(
            self._current.values(),
            key=lambda item: (item.due_at or "9999", item.created_at, item.verification_id),
        )
        atomic_write_json(
            self.path,
            {
                "schema_version": self.SCHEMA_VERSION,
                "records": [item.to_dict() for item in rows],
            },
        )

    def _require(self, verification_id: str) -> PendingVerification:
        item = self._current.get(verification_id)
        if item is None:
            raise KeyError(f"unknown verification: {verification_id}")
        return item

    @staticmethod
    def _copy(item: PendingVerification) -> PendingVerification:
        return PendingVerification.from_dict(item.to_dict())

    @staticmethod
    def _identity(item: PendingVerification) -> tuple[Any, ...]:
        """用于幂等去重的"假设身份"。

        **不含 ``due_at``**：它只是调度期限，不是假设本身。入队方（tracker /
        telegram_tracker / backfill）现在会按各自 ``as_of`` 算出 ``due_at``，
        同一个假设在不同时点被再次观察到会得到不同的 ``due_at``；若把它计入
        身份，重复入队会被误判为 "conflicting verification payload" 直接抛错
        （2026-10 加 ``due_at`` 时正是这样打断了 tracker 的正常流程）。
        同一身份重复入队时保留**首次**的 ``due_at``，不覆盖。
        """
        return (
            item.verification_id, item.industry_id, item.claim_id, item.claim, item.expected_at,
            tuple(item.pass_conditions), tuple(item.fail_conditions),
            item.playbook_version,
        )

    @staticmethod
    def _validate_new(item: PendingVerification) -> None:
        for key in ("verification_id", "industry_id", "claim_id", "claim", "playbook_version", "created_at", "available_at"):
            if not str(getattr(item, key) or "").strip():
                raise ValueError(f"{key} cannot be empty")
        if not item.pass_conditions or not any(str(value).strip() for value in item.pass_conditions):
            raise ValueError("pass_conditions cannot be empty")
        if item.status != VerificationStatus.PENDING:
            raise ValueError("new verification must be pending")
        if item.due_at:
            datetime.fromisoformat(item.due_at)
        if item.expected_at:
            datetime.fromisoformat(item.expected_at)
        datetime.fromisoformat(item.created_at)
        datetime.fromisoformat(item.available_at)


def normalize_claim_for_dedup(text: str) -> str:
    cleaned = str(text or "").casefold().replace("人工智能", "ai")
    return re.sub(r"[\s\W_]+", "", cleaned)


def claim_ngrams(text: str, n: int = 2) -> set[str]:
    normalized = normalize_claim_for_dedup(text)
    if not normalized:
        return set()
    if len(normalized) < n:
        return {normalized}
    return {normalized[index : index + n] for index in range(len(normalized) - n + 1)}


def claim_similarity(a: str, b: str, n: int = 2) -> float:
    grams_a = claim_ngrams(a, n)
    grams_b = claim_ngrams(b, n)
    if not grams_a or not grams_b:
        return 0.0
    intersection = len(grams_a & grams_b)
    if not intersection:
        return 0.0
    return intersection / len(grams_a | grams_b)


def _within_window_days(created_at: str, reference_time: str | None, window_days: int) -> bool:
    if window_days <= 0 or not reference_time or not created_at:
        return True
    try:
        t1 = datetime.fromisoformat(created_at)
        t2 = datetime.fromisoformat(reference_time)
    except ValueError:
        return True
    if (t1.tzinfo is None) != (t2.tzinfo is None):
        t1 = t1.replace(tzinfo=None)
        t2 = t2.replace(tzinfo=None)
    return abs((t2 - t1).total_seconds()) <= window_days * 86400


def _at_or_before(value: str, as_of: str) -> bool:
    if not value:
        return False
    return datetime.fromisoformat(value) <= datetime.fromisoformat(as_of)
