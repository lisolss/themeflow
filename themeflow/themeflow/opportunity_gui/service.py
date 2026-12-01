from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from themeflow.core.archive import atomic_write_json, read_jsonl
from themeflow.llm.config_loader import load_llm_router, summarize_llm_config
from themeflow.opportunity.models import IndustryPlaybookDraft, WatchStatus
from themeflow.opportunity.playbook_gate import validate_draft_payload
from themeflow.opportunity.playbook_generator import generate_playbook_draft
from themeflow.opportunity.playbook_versions import PlaybookVersionStore
from themeflow.opportunity.stage_shadow import StageShadowLedger
from themeflow.opportunity.verification_queue import PendingVerificationQueue
from themeflow.opportunity.watch_registry import WatchRecord, WatchRegistry

COUNTER_DIRECTIONS = {"negative", "counter", "bearish", "refutation"}


def _is_counter_direction(value: Any) -> bool:
    return str(value or "").strip().casefold() in COUNTER_DIRECTIONS


def _bump(counts: dict[str, int], key: Any) -> None:
    label = str(key or "unknown").strip() or "unknown"
    counts[label] = counts.get(label, 0) + 1


def _top(counts: dict[str, int], limit: int | None = 10) -> dict[str, int]:
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return dict(ordered if limit is None else ordered[:limit])


class OpportunityGuiService:
    """Sidecar application service for the industry opportunity GUI."""

    # 详情页只需最近若干条做展示；完整历史留在账本里按需读取。
    DETAIL_OBSERVATION_LIMIT = 60
    DETAIL_SNAPSHOT_LIMIT = 60
    DETAIL_EVIDENCE_LIMIT = 120
    DETAIL_VERIFICATION_LIMIT = 60

    def __init__(self, project_root: Path | str, routes_config: Path | str | None = None):
        self.project_root = Path(project_root)
        self.opportunity_root = self.project_root / "data" / "opportunity"
        self.registry_path = self.opportunity_root / "watch_registry.json"
        self.registry = WatchRegistry(self.registry_path)
        self.routes_config = Path(routes_config) if routes_config else self.project_root / "configs" / "llm_routes.json"
        self._draft_generation_lock = threading.Lock()
        self._draft_generation_inflight: set[str] = set()
        self.shadow_ledger = StageShadowLedger(self.opportunity_root)

    def list_industries(self, *, include_archived: bool = False) -> dict[str, Any]:
        self._reload_registry()
        records = [self._record_summary(record) for record in self.registry.list(include_archived=include_archived)]
        return {
            "records": records,
            "include_archived": include_archived,
            "active_count": sum(1 for row in records if row["status"] == WatchStatus.ACTIVE.value),
            "archived_count": sum(1 for row in records if row["status"] == WatchStatus.ARCHIVED.value),
        }

    def get_industry(self, industry_id_or_name: str) -> dict[str, Any]:
        record = self._require_record(industry_id_or_name)
        observations = self._industry_rows("industry_observations.jsonl", record.industry_id)
        snapshots = self._industry_rows("industry_snapshots.jsonl", record.industry_id)
        evidence = self._industry_rows("evidence_units.jsonl", record.industry_id)
        queue = self._verification_queue()
        pending = queue.list(industry_id=record.industry_id, limit=self.DETAIL_VERIFICATION_LIMIT)
        cycle_item = self._cycle_l2_item(record.industry_id)
        weekly_delta = self._cycle_weekly_delta(record.industry_id) or (cycle_item.get("weekly_delta") if cycle_item else None)
        return {
            "record": self._record_summary(record),
            "draft": self._latest_draft(record, required=False),
            "observations": list(reversed(observations[-self.DETAIL_OBSERVATION_LIMIT:])),
            "snapshots": list(reversed(snapshots[-self.DETAIL_SNAPSHOT_LIMIT:])),
            "evidence": list(reversed(evidence[-self.DETAIL_EVIDENCE_LIMIT:])),
            "pending_verifications": [item.to_dict() for item in pending],
            "cycle": cycle_item,
            "weekly_delta": weekly_delta,
            "tracking": self._tracking_summary(
                record,
                observations=observations,
                snapshots=snapshots,
                evidence=evidence,
                queue=queue,
            ),
        }

    def shadow_stages(self) -> dict[str, Any]:
        """阶段二影子推导的汇总视图（只读，不改变任何交易状态）。"""
        payload = self.shadow_ledger.read_latest()
        return {
            "generated_at": payload.get("generated_at"),
            "stage_counts": payload.get("stage_counts") or {},
            "observed_stage_counts": payload.get("observed_stage_counts") or {},
            "would_change_count": payload.get("would_change_count") or 0,
            "industries": payload.get("industries") or {},
            "mode": "shadow",
            "note": "影子模式：结论仅供参考，尚未写入 registry 的 opportunity_stage。",
        }

    def _tracking_summary(self, record, *, observations, snapshots, evidence, queue) -> dict[str, Any]:
        """把「持续跟踪」真正需要的聚合量算好交给前端。

        生产路径长期把 stage 写死为 baseline，因此这里显式对比
        「registry 中的真实 stage」与「影子推导 stage」，让跟踪进展可被观察。
        """
        shadow = (self.shadow_ledger.read_latest().get("industries") or {}).get(record.industry_id) or {}

        analyzed = sum(1 for row in observations if str(row.get("analysis_status")) == "analyzed")
        unavailable = sum(1 for row in observations if str(row.get("analysis_status")) in {"unavailable", "dry_run"})
        counter_evidence = [row for row in evidence if _is_counter_direction(row.get("direction"))]

        families: dict[str, int] = {}
        tiers: dict[str, int] = {}
        classes: dict[str, int] = {}
        directions: dict[str, int] = {}
        for row in evidence:
            _bump(families, row.get("source_family"))
            _bump(tiers, row.get("source_tier"))
            _bump(classes, row.get("evidence_class"))
            _bump(directions, row.get("direction"))

        stage_history = []
        for row in snapshots:
            stage_history.append({
                "evaluation_as_of": row.get("evaluation_as_of"),
                "opportunity_stage": row.get("opportunity_stage"),
                "shadow_stage": row.get("shadow_stage"),
                "change_reason": row.get("change_reason"),
                "evidence_count": len(row.get("evidence_ids") or []),
                "counter_evidence_count": len(row.get("counter_evidence_ids") or []),
                "pending_verification_count": len(row.get("pending_verification_ids") or []),
            })
        stage_history.reverse()

        return {
            "observation_counts": {
                "total": len(observations),
                "analyzed": analyzed,
                "unavailable": unavailable,
            },
            "evidence_counts": {
                "total": len(evidence),
                "counter": len(counter_evidence),
                "distinct_source_families": len([key for key in families if key and key != "unknown"]),
            },
            "evidence_by_family": _top(families),
            "evidence_by_tier": _top(tiers, limit=None),
            "evidence_by_class": _top(classes, limit=None),
            "evidence_by_direction": _top(directions, limit=None),
            "shadow": {
                "stage": shadow.get("shadow_stage"),
                "reason": shadow.get("shadow_reason"),
                "scores": shadow.get("shadow_scores") or {},
                "would_change_stage": shadow.get("would_change_stage"),
                "source_families": shadow.get("source_families") or [],
                "evaluation_as_of": shadow.get("evaluation_as_of"),
                "mode": "shadow",
            },
            "registry_stage": record.opportunity_stage.value,
            "stage_history": stage_history[-self.DETAIL_SNAPSHOT_LIMIT:],
            "verification_status_counts": self._verification_status_counts(queue, record.industry_id),
            "watermarks": record.source_watermarks,
        }

    @staticmethod
    def _verification_status_counts(queue, industry_id: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in queue.list(industry_id=industry_id):
            key = item.status.value if hasattr(item.status, "value") else str(item.status)
            counts[key] = counts.get(key, 0) + 1
        return dict(sorted(counts.items(), key=lambda entry: (-entry[1], entry[0])))

    def _verification_queue(self) -> PendingVerificationQueue:
        return PendingVerificationQueue(
            self.opportunity_root / "pending_verifications.json",
            history_path=self.opportunity_root / "pending_verifications.jsonl",
        )

    def health(self) -> dict[str, Any]:
        self._reload_registry()
        telegram = self._read_json(self.project_root / "data" / "telegram" / "last_run_info.json") or {}
        backfill = self._read_json(self.project_root / "data" / "telegram" / "telegram_backfill_last_run.json") or {}
        observations = [row for row in read_jsonl(self.opportunity_root / "industry_observations.jsonl") if isinstance(row, dict)]
        corrected = {str(row.get("backfill_of_observation_id")) for row in observations if str(row.get("backfill_of_observation_id") or "").strip()}
        remaining_backfill = sum(
            1 for row in observations
            if str(row.get("analysis_status") or "").casefold() in {"unavailable", "dry_run"}
            and str(row.get("observation_id") or "") not in corrected
        )
        records = self.registry.list(include_archived=True)
        return {
            "api": "ready",
            "project_root": str(self.project_root),
            "watch_registry": {
                "active": sum(1 for row in records if row.status == WatchStatus.ACTIVE),
                "archived": sum(1 for row in records if row.status == WatchStatus.ARCHIVED),
                "total": len(records),
            },
            "telegram": {"status": telegram.get("status", "unknown"), "last_run_at": telegram.get("last_run_at"), "error": telegram.get("error", "")},
            "backfill": {
                "status": backfill.get("status", "not_started"),
                "completed_count": backfill.get("completed_count", 0),
                "failed_count": backfill.get("failed_count", 0),
                "deferred_count": backfill.get("deferred_count", remaining_backfill),
                "remaining_unique_failed_targets": remaining_backfill,
                "updated_at": backfill.get("updated_at"),
            },
            "llm": summarize_llm_config(self.routes_config),
            "observations": {
                "total": len(observations),
                "analyzed": sum(1 for row in observations if row.get("analysis_status") == "analyzed"),
                "unavailable": sum(1 for row in observations if row.get("analysis_status") == "unavailable"),
            },
        }

    def add_industry(self, industry_name: str, *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        self._reload_registry()
        if extra:
            raise ValueError("industry creation accepts only industry_name")
        return self._record_summary(self.registry.add(industry_name))

    def update_industry(self, industry_id_or_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        raise ValueError("industry rename and manual playbook updates are not supported")

    def archive_industry(self, industry_id_or_name: str) -> dict[str, Any]:
        return self._record_summary(self.registry.archive(self._require_record(industry_id_or_name).industry_id))

    def resume_industry(self, industry_id_or_name: str) -> dict[str, Any]:
        return self._record_summary(self.registry.resume(self._require_record(industry_id_or_name).industry_id))

    def generate_draft(self, industry_id_or_name: str) -> dict[str, Any]:
        record = self._require_record(industry_id_or_name)
        with self._draft_generation_lock:
            if record.industry_id in self._draft_generation_inflight:
                raise ValueError("draft generation already in progress")
            self._draft_generation_inflight.add(record.industry_id)
        try:
            routes = self.routes_config
            if not routes.exists():
                fallback = self.project_root / "configs" / "industry_playbook_llm_routes.json"
                if fallback.exists():
                    routes = fallback
            if not routes.exists():
                raise FileNotFoundError(f"LLM routes config not found: {routes}")
            draft = generate_playbook_draft(record.industry_name, router=load_llm_router(routes), industry_id=record.industry_id)
            draft_id = f"draft_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{uuid4().hex[:8]}_{record.industry_id}"
            draft.draft_id = draft_id
            envelope = draft.to_dict()
            envelope["draft_id"] = draft_id
            atomic_write_json(self.opportunity_root / "drafts" / record.industry_id / f"{draft_id}.json", envelope)
            if draft.draft_payload:
                record.draft_id = draft_id
                record.status = WatchStatus.DRAFT_READY
                self.registry.save_record(record)
            return envelope
        finally:
            with self._draft_generation_lock:
                self._draft_generation_inflight.discard(record.industry_id)

    def validate_draft(self, industry_id_or_name: str) -> dict[str, Any]:
        record = self._require_record(industry_id_or_name)
        envelope = self._latest_draft(record)
        payload = envelope.get("draft_payload")
        if not isinstance(payload, dict):
            return {"ok": False, "errors": ["draft has no publishable payload"], "warnings": [], "counts": {}}
        result = validate_draft_payload(payload, input_industry_name=record.industry_name, expected_industry_id=record.industry_id, company_resolver=self._company_resolver())
        return {"ok": result.ok, "errors": result.errors, "warnings": result.warnings, "counts": result.counts, "draft_id": envelope.get("draft_id") or record.draft_id}

    def publish_draft(self, industry_id_or_name: str, confirmation: dict[str, Any]) -> dict[str, Any]:
        record = self._require_record(industry_id_or_name)
        if not isinstance(confirmation, dict) or confirmation.get("confirmed") is not True:
            raise ValueError("publish requires explicit confirmation")
        operator = str(confirmation.get("operator") or "").strip()
        if not operator:
            raise ValueError("publish requires a non-empty operator")
        envelope = self._latest_draft(record)
        payload = envelope.get("draft_payload")
        if not isinstance(payload, dict):
            raise ValueError("draft has no publishable payload")
        validation = validate_draft_payload(payload, input_industry_name=record.industry_name, expected_industry_id=record.industry_id, company_resolver=self._company_resolver())
        if not validation.ok:
            raise ValueError("draft failed Gate: " + "; ".join(validation.errors))
        version = PlaybookVersionStore(self.opportunity_root).publish(IndustryPlaybookDraft.from_dict(envelope), confirmation={"operator": operator, "confirmed": True})
        record.playbook_version = version["version_id"]
        record.playbook_version_hash = version["version_hash"]
        record.status = WatchStatus.ACTIVE
        self.registry.save_record(record)
        return {"status": record.status.value, "industry_id": record.industry_id, "playbook_version": record.playbook_version, "version_hash": record.playbook_version_hash}

    def _record_summary(self, record: WatchRecord) -> dict[str, Any]:
        payload = record.to_dict()
        # 列表接口不再回传完整的 pending_verification_ids 数组：
        # 单个行业可达 4,400+ 条 ID，使 GET /api/industries 膨胀到约 197 KB。
        # 前端只用计数，需要明细时走详情接口。
        payload.pop("pending_verification_ids", None)
        shadow = (self.shadow_ledger.read_latest().get("industries") or {}).get(record.industry_id) or {}
        cycle_item = self._cycle_l2_item(record.industry_id)
        weekly_delta = self._cycle_weekly_delta(record.industry_id) or (cycle_item.get("weekly_delta") if cycle_item else None)
        payload.update({
            "has_playbook": bool(record.playbook_version),
            "pending_verification_count": len(record.pending_verification_ids),
            "draft_available": bool(record.draft_id and self._draft_path(record).exists()),
            "shadow_stage": shadow.get("shadow_stage"),
            "shadow_would_change_stage": shadow.get("would_change_stage"),
            "cycle_summary": {
                "stage": cycle_item.get("stage") if cycle_item else record.cycle_stage,
                "stage_label": cycle_item.get("stage_label") if cycle_item else shadow.get("cycle_stage_label"),
                "archetype": cycle_item.get("archetype") if cycle_item else record.cycle_archetype,
                "expectation_rung": cycle_item.get("expectation_rung") if cycle_item else record.expectation_rung,
                "expectation_rung_label": cycle_item.get("expectation_rung_label") if cycle_item else None,
                "weeks_in_stage": cycle_item.get("weeks_in_stage") if cycle_item else record.weeks_in_stage,
                "rs20": (cycle_item.get("market") or {}).get("rs20") if cycle_item else (record.cycle_metrics or {}).get("rs20"),
                "rs60": (cycle_item.get("market") or {}).get("rs60") if cycle_item else (record.cycle_metrics or {}).get("rs60"),
                "rs20_vs_lead": (cycle_item.get("market") or {}).get("rs20_vs_lead") if cycle_item else (record.cycle_metrics or {}).get("rs20_vs_lead"),
                "rs60_vs_lead": (cycle_item.get("market") or {}).get("rs60_vs_lead") if cycle_item else (record.cycle_metrics or {}).get("rs60_vs_lead"),
                "rs20_vs_csi300": (cycle_item.get("market") or {}).get("rs20_vs_csi300") if cycle_item else (record.cycle_metrics or {}).get("rs20_vs_csi300"),
                "crowd_pct_3y": (cycle_item.get("market") or {}).get("crowd_pct_3y") if cycle_item else (record.cycle_metrics or {}).get("crowd_pct_3y"),
                "px_pct_3y": (cycle_item.get("market") or {}).get("px_pct_3y") if cycle_item else (record.cycle_metrics or {}).get("px_pct_3y"),
                "leader_rs20": (cycle_item.get("market") or {}).get("leader_rs20") if cycle_item else (record.cycle_metrics or {}).get("leader_rs20"),
                "f10_role_label": (cycle_item.get("f10") or {}).get("f10_role_label") if cycle_item else None,
                "median_gm_change": (cycle_item.get("f10") or {}).get("median_gm_change") if cycle_item else None,
                "median_rev_yoy": (cycle_item.get("f10") or {}).get("median_rev_yoy") if cycle_item else None,
                "median_capex_yoy": (cycle_item.get("f10") or {}).get("median_capex_yoy") if cycle_item else None,
                "reason": cycle_item.get("reason") if cycle_item else None,
                "delta_direction": (weekly_delta or {}).get("delta_direction"),
                "delta_summary": (weekly_delta or {}).get("delta_summary"),
            },
        })
        return payload

    def _cycle_l2_item(self, industry_id: str) -> dict[str, Any]:
        import json

        l2_path = self.project_root / "data" / "cycle" / "l2_watched_latest.json"
        if not l2_path.exists():
            return {}
        try:
            raw = json.loads(l2_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return {}
        return dict((raw.get("industries") or {}).get(industry_id) or {})

    def _cycle_weekly_delta(self, industry_id: str) -> dict[str, Any] | None:
        import json

        delta_path = self.project_root / "data" / "opportunity" / "weekly_delta_latest.json"
        if not delta_path.exists():
            return None
        try:
            raw = json.loads(delta_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return None
        row = (raw.get("industries") or {}).get(industry_id)
        return dict(row) if isinstance(row, dict) else None

    def trigger_delta_review(self, industry_id_or_name: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        from themeflow.cycle.engine import CycleCoordinator

        record = self._require_record(industry_id_or_name)
        use_llm = bool((payload or {}).get("use_llm", True))
        delta = CycleCoordinator(self.project_root).refresh_weekly_delta_for_industry(
            record.industry_id,
            use_llm=use_llm,
        )
        return {"ok": True, "industry_id": record.industry_id, "weekly_delta": delta}

    def _reload_registry(self) -> None:
        self.registry = WatchRegistry(self.registry_path)

    def _require_record(self, value: str) -> WatchRecord:
        self._reload_registry()
        record = self.registry.get(value)
        if record is None:
            raise KeyError(f"unknown industry watch: {value}")
        return record

    def _draft_path(self, record: WatchRecord) -> Path:
        return self.opportunity_root / "drafts" / record.industry_id / f"{record.draft_id or '__missing__'}.json"

    def _latest_draft(self, record: WatchRecord, *, required: bool = True) -> dict[str, Any] | None:
        path = self._draft_path(record)
        if not path.exists():
            if required:
                raise FileNotFoundError(f"draft file not found: {path}")
            return None
        payload = self._read_json(path)
        if not isinstance(payload, dict):
            raise ValueError(f"draft is not an object: {path}")
        return payload

    def _industry_rows(self, filename: str, industry_id: str) -> list[dict[str, Any]]:
        return [row for row in read_jsonl(self.opportunity_root / filename) if isinstance(row, dict) and str(row.get("industry_id") or "") == industry_id]

    def _company_resolver(self):
        config = self._read_json(self.project_root / "configs" / "themeflow.json")
        market_root = Path(str(config.get("market_root") or "")) if isinstance(config, dict) and config.get("market_root") else None
        if not market_root or not market_root.exists():
            return None
        from themeflow.market.universe import MarketUniverse
        universe = MarketUniverse.from_market_root(market_root)
        return lambda code: universe.get(code) is not None

    @staticmethod
    def _read_json(path: Path) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
