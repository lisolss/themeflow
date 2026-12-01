from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import append_jsonl, read_jsonl
from themeflow.market.benchmark import benchmark_candidates_from_config
from themeflow.market.qeyes_reader import QeyesReader
from themeflow.opportunity.models import (
    EvidenceClass,
    EvidenceUnit,
    MAX_SNAPSHOT_COUNTER_IDS,
    MAX_SNAPSHOT_EVIDENCE_IDS,
    MAX_SNAPSHOT_PENDING_IDS,
    OpportunitySnapshot,
    OpportunityStage,
    SourceTier,
    SourceWatermark,
    WatchStatus,
)
from themeflow.opportunity.notification import NotificationLedger
from themeflow.opportunity.report import build_opportunity_report, write_opportunity_report
from themeflow.opportunity.stage_shadow import derive_stage_from_evidence
from themeflow.opportunity.store import OpportunityStore
from themeflow.opportunity.tracker import OpportunityTracker
from themeflow.opportunity.verification_queue import (
    PendingVerification,
    PendingVerificationQueue,
    VerificationStatus,
)
from themeflow.opportunity.watch_registry import WatchRegistry
from themeflow.opportunity.watermarks import SourceWatermarkStore


class OpportunityRuntime:
    """Run the deterministic industry opportunity loop for one scheduler slot.

    The runtime consumes local, already-fetched source material. It never asks
    an LLM to mutate stage/theme state and has no trading action side effects.
    """

    PHASES = {"pre_market", "intraday", "post_market"}
    _COMPARATOR = re.compile(r"^(.+?)\s*(>=|<=|=|>|<)\s*(-?\d+(?:\.\d+)?)\s*$")

    def __init__(self, project_root: Path | str):
        self.project_root = Path(project_root)
        self.opportunity_root = self.project_root / "data" / "opportunity"
        self.registry = WatchRegistry(self.opportunity_root / "watch_registry.json")
        self.watermarks = SourceWatermarkStore(self.opportunity_root / "source_watermarks.json")
        self.store = OpportunityStore(self.opportunity_root)
        self.tracker = OpportunityTracker(self.project_root)
        self.queue = PendingVerificationQueue(
            self.opportunity_root / "pending_verifications.json",
            history_path=self.opportunity_root / "pending_verifications.jsonl",
        )
        self.notifications = NotificationLedger(self.opportunity_root / "notifications.jsonl")
        # 大文件解析缓存：events.json(38 MB) / indicator_observations.jsonl
        # 按 (path, as_of) 缓存，(mtime_ns, size) 变化时自动失效。
        # 同一轮 run_once 内 6 个行业共享同一次解析结果。
        self._rows_cache: dict[tuple[str, str], tuple[tuple[int, int] | None, list[dict[str, Any]]]] = {}

    def run_once(
        self,
        *,
        phase: str,
        as_of: str | None = None,
        market_root: Path | str | None = None,
        intraday_quotes: list[dict[str, Any]] | None = None,
        source_batches: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if phase not in self.PHASES:
            raise ValueError(f"unsupported opportunity runtime phase: {phase}")
        evaluation_as_of = as_of or datetime.now(timezone.utc).astimezone().isoformat()
        due = self.queue.mark_due(as_of=evaluation_as_of, overdue_after_minutes=0)
        # 队列收敛：把**有 due_at 且已超期**的待核验项归档为 UNVERIFIED。
        # 入队侧已修复为默认 due_at = created_at + 14d，因此这是常规不变量，
        # 保证队列长期不膨胀。幂等，已归档项不会被重复处理。
        # 注意：due_at 为空的历史遗留项**不在**这里自动处理 —— 那是一次性历史
        # 数据修复（生产约 8,800 条），会改动大量记录状态，必须显式执行
        # scripts/cleanup_pending_verifications.py，避免定时任务静默批量改账本。
        archived = self.queue.archive_expired(as_of=evaluation_as_of)
        industry_results: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        confirmed: list[str] = []
        market_rows: list[dict[str, Any]] = []
        completed = 0
        failed = 0
        if source_batches is None:
            source_batches = self._load_source_batches()

        for record in self.registry.list():
            if record.status != WatchStatus.ACTIVE or not record.playbook_version:
                continue
            try:
                tracking = self._track_sources(record, source_batches, evaluation_as_of)
                # OpportunityTracker has its own registry instance and may have
                # persisted source watermarks. Reload from disk before applying
                # runtime-only confirmation, otherwise a stale in-memory record
                # could overwrite those watermarks.
                self.registry = WatchRegistry(self.opportunity_root / "watch_registry.json")
                record = self.registry.get(record.industry_id) or record
                playbook = self._load_playbook(record)
                verification = self._verify_record(record, playbook, evaluation_as_of)
                completed += verification["completed_count"]
                failed += verification["failed_count"]
                stage_promoted = self._promote_stage_from_accumulated_evidence(record)
                market = self._market_confirmation(record, playbook, evaluation_as_of, market_root, phase, intraday_quotes)
                if market.get("confirmed"):
                    confirmed.append(record.industry_id)
                if market:
                    market_rows.append(market)
                snapshot_result = {}
                if verification["completed_count"] or verification["failed_count"] or market.get("new_evidence") or stage_promoted:
                    snapshot_result = self._refresh_snapshot(record, evaluation_as_of, verification, market, playbook)
                record.pending_verification_ids = [
                    item.verification_id
                    for item in self.queue.list(industry_id=record.industry_id)
                    if item.status not in {
                        VerificationStatus.COMPLETED,
                        VerificationStatus.FAILED,
                        VerificationStatus.UNVERIFIED,
                    }
                ]
                record.last_run_at = evaluation_as_of
                record.next_run_at = _plus_minutes(evaluation_as_of, 30)
                record.evaluation_as_of = evaluation_as_of
                tracking_failed = bool(tracking.get("failed_sources"))
                tracking_errors = dict(tracking.get("errors") or {})
                if tracking_failed:
                    errors.extend({
                        "industry_id": record.industry_id,
                        "source_id": str(source),
                        "error": str(message),
                    } for source, message in tracking_errors.items())
                record.health_status = "partial" if tracking_failed else "ready"
                record.last_error = "; ".join(
                    f"{source}: {message}"
                    for source, message in tracking_errors.items()
                ) or None
                self.registry.save_record(record)
                industry_results.append({
                    "industry_id": record.industry_id,
                    "tracking": tracking,
                    "verification": verification,
                    "market": market,
                    "opportunity_stage": record.opportunity_stage.value,
                    "report_paths": snapshot_result.get("report_paths", {}),
                    "notified_count": snapshot_result.get("notified_count", 0),
                })
            except Exception as exc:  # one broken industry must not stop others
                errors.append({"industry_id": record.industry_id, "error": str(exc)})
                record.last_run_at = evaluation_as_of
                record.next_run_at = _plus_minutes(evaluation_as_of, 30)
                record.last_error = str(exc)
                record.health_status = "stale"
                self.registry.save_record(record)

        status = "ok" if not errors else ("partial" if industry_results else "stale")
        return {
            "status": status,
            "phase": phase,
            "evaluation_as_of": evaluation_as_of,
            "due_count": len(due),
            "archived_count": len(archived),
            "industries": industry_results,
            "errors": errors,
            "verification": {
                "completed_count": completed,
                "failed_count": failed,
                "pending_count": len(self.queue.list(statuses={VerificationStatus.PENDING, VerificationStatus.DUE, VerificationStatus.OVERDUE})),
            },
            "market": {
                "confirmed_industry_ids": sorted(confirmed),
                "observations": market_rows,
            },
        }

    def _load_source_batches(self) -> dict[str, Any] | None:
        path = self.opportunity_root / "source_batches.json"
        if not path.exists():
            return None
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict):
            raise ValueError(f"source batches payload must be an object: {path}")
        sources = payload.get("sources", payload)
        if not isinstance(sources, dict):
            raise ValueError(f"source batches sources must be an object: {path}")
        return dict(sources)

    def _track_sources(
        self,
        record,
        source_batches: dict[str, Any] | None,
        as_of: str,
    ) -> dict[str, Any]:
        if source_batches is None:
            return {
                "status": "skipped",
                "industry_id": record.industry_id,
                "processed_count": 0,
                "notified_count": 0,
                "failed_sources": [],
                "updated_sources": [],
                "errors": {},
            }
        batches = self._batches_for_record(record, source_batches)
        if not batches:
            return {
                "status": "skipped",
                "industry_id": record.industry_id,
                "processed_count": 0,
                "notified_count": 0,
                "failed_sources": [],
                "updated_sources": [],
                "errors": {},
            }
        result = self.tracker.run_once(record.industry_id, batches, as_of=as_of)
        return {
            "status": result.get("status", "stale"),
            "industry_id": record.industry_id,
            "processed_count": int(result.get("processed_count") or 0),
            "notified_count": int(result.get("notified_count") or 0),
            "failed_sources": list(result.get("failed_sources") or []),
            "updated_sources": list(result.get("updated_sources") or []),
            "errors": dict(result.get("errors") or {}),
            "opportunity_stage": result.get("opportunity_stage"),
        }

    @staticmethod
    def _batches_for_record(record, source_batches: dict[str, Any]) -> dict[str, Any]:
        # Accept either a shared source map or a map keyed by industry_id.
        scoped = source_batches.get(record.industry_id)
        if isinstance(scoped, dict):
            source_batches = scoped
        filtered: dict[str, Any] = {}
        for source_id, raw_batch in source_batches.items():
            if isinstance(raw_batch, BaseException):
                filtered[str(source_id)] = raw_batch
                continue
            try:
                rows = list(raw_batch or [])
            except TypeError:
                filtered[str(source_id)] = TypeError("source batch must be iterable")
                continue
            filtered[str(source_id)] = [
                row
                for row in rows
                if not isinstance(row, dict)
                or not str(row.get("industry_id") or "").strip()
                or str(row.get("industry_id")) == record.industry_id
            ]
        return filtered

    def _load_playbook(self, record) -> dict[str, Any]:
        path = self.opportunity_root / "playbooks" / record.industry_id / "versions" / f"{record.playbook_version}.json"
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        playbook = payload.get("playbook") if isinstance(payload, dict) else None
        if not isinstance(playbook, dict):
            raise ValueError(f"published playbook missing payload: {path}")
        return playbook

    def _verify_record(self, record, playbook: dict[str, Any], as_of: str) -> dict[str, Any]:
        completed = 0
        failed = 0
        evidence_ids: list[str] = []
        events_path = self.project_root / "data" / "event_memory" / "events.json"
        event_rows = self._incremental_rows(
            record,
            "verification:event_memory",
            self._event_rows_cached(events_path, as_of),
        )
        if event_rows:
            evidence_ids.extend(self._verify_from_events(record, event_rows, as_of))
            self._advance_watermark(record, "verification:event_memory", event_rows, as_of)
        indicator_path = self.opportunity_root / "indicator_observations.jsonl"
        indicator_rows = self._incremental_rows(
            record,
            "verification:indicators",
            self._indicator_rows_cached(indicator_path, as_of),
        )
        if indicator_rows:
            evidence_ids.extend(self._verify_from_indicators(record, indicator_rows, as_of))
            self._advance_watermark(record, "verification:indicators", indicator_rows, as_of)

        # 快路径：本轮没有产生任何新证据时，不可能有核验项能被判定完成/失败。
        # 原实现对每个待核验项仍会调 _matching_result → store.evidence_for（改造前
        # 每次全量读 17 MB），在 11,600 项积压下等价于一次 38 分钟的纯浪费。
        # 因为 _matching_result 的 matched 集合恒为空，两条断言都不会成立，
        # 直接返回与循环走完完全一致的结果（completed/failed 均为 0）。
        if not evidence_ids:
            return {
                "completed_count": 0,
                "failed_count": 0,
                "new_result_evidence_ids": [],
            }

        # 慢路径：一次性取出本行业匹配所需的证据索引，避免循环内重复访问 store。
        evidence_id_set = set(evidence_ids)
        pass_by_subject: dict[str, set[str]] = {}
        fail_by_subject: dict[str, set[str]] = {}
        matched_by_subject: dict[str, list[str]] = {}
        for unit in self.store.evidence_for(record.industry_id):
            if unit.evidence_id not in evidence_id_set:
                continue
            matched_by_subject.setdefault(unit.subject, []).append(unit.evidence_id)
            if unit.action == "verification_pass":
                pass_by_subject.setdefault(unit.subject, set()).add(unit.object)
            elif unit.action == "verification_fail":
                fail_by_subject.setdefault(unit.subject, set()).add(unit.object)

        for item in self.queue.list(industry_id=record.industry_id):
            if item.status in {VerificationStatus.COMPLETED, VerificationStatus.FAILED, VerificationStatus.UNVERIFIED}:
                continue
            subject = item.claim
            failed_ids = matched_by_subject.get(subject) or []
            failed_conditions = fail_by_subject.get(subject) or set()
            fail_conditions = {str(value).strip() for value in item.fail_conditions if str(value).strip()}
            failed_hit = bool(fail_conditions & failed_conditions)
            if failed_hit:
                self.queue.resolve(item.verification_id, status=VerificationStatus.FAILED, evidence_ids=list(failed_ids), checked_at=as_of, note="matched explicit counter-condition evidence")
                failed += 1
                continue
            passed_conditions = pass_by_subject.get(subject) or set()
            pass_conditions = {str(value).strip() for value in item.pass_conditions if str(value).strip()}
            if pass_conditions and pass_conditions.issubset(passed_conditions):
                self.queue.resolve(item.verification_id, status=VerificationStatus.COMPLETED, evidence_ids=list(failed_ids), checked_at=as_of, note="matched explicit policy, earnings, or indicator evidence")
                completed += 1
        return {
            "completed_count": completed,
            "failed_count": failed,
            "new_result_evidence_ids": sorted(set(evidence_ids)),
        }

    def _promote_stage_from_accumulated_evidence(self, record) -> bool:
        if record.opportunity_stage not in {OpportunityStage.BASELINE, OpportunityStage.ANOMALY}:
            return False
        all_evidence = self.store.evidence_for(record.industry_id)
        if not all_evidence:
            return False
        counter_evidence = [
            item
            for item in all_evidence
            if str(item.direction or "").casefold() in {"negative", "counter", "bearish", "refutation"}
        ]
        decision = derive_stage_from_evidence(
            current_stage=record.opportunity_stage,
            evidence=all_evidence,
            counter_evidence=counter_evidence,
        )
        if decision.stage in {OpportunityStage.ACCUMULATING_EVIDENCE, OpportunityStage.INVALIDATED} and decision.stage != record.opportunity_stage:
            record.opportunity_stage = decision.stage
            return True
        return False

    def _verify_from_events(self, record, rows: list[dict[str, Any]], as_of: str) -> list[str]:
        # 预筛一次行业匹配（原实现对每个 (item, condition) 组合都重新判断，
        # 实测 819,783 次调用 → 4.0s）。_industry_matches 只依赖 record 与 row，
        # 与 condition/item 无关，因此可安全地提到循环外。
        industry_rows: list[tuple[dict[str, Any], str]] = []
        for row in rows:
            if not _industry_matches(record, row):
                continue
            industry_rows.append((
                row,
                " ".join(str(row.get(key) or "") for key in ("title", "summary")).casefold(),
            ))
        if not industry_rows:
            return []

        result: list[str] = []
        for item in self.queue.list(industry_id=record.industry_id):
            if item.status in {VerificationStatus.COMPLETED, VerificationStatus.FAILED, VerificationStatus.UNVERIFIED}:
                continue
            fail_set = {str(c or "").strip() for c in item.fail_conditions if str(c or "").strip()}
            for condition in item.pass_conditions + item.fail_conditions:
                needle = str(condition or "").strip().casefold()
                if not needle:
                    continue
                is_fail = str(condition or "").strip() in fail_set
                # 单次遍历同时完成 _event_matches（是否存在）与
                # _event_for_condition（取第一条命中），避免扫两遍。
                event = None
                for row, text in industry_rows:
                    if needle in text or _condition_keywords_match(needle, item.claim, text, is_fail=is_fail):
                        event = row
                        break
                if event is not None:
                    result.append(self._append_verification_evidence(record, item, condition, event, as_of, source_family=_event_family(event)))
        return result

    def _verify_from_indicators(self, record, rows: list[dict[str, Any]], as_of: str) -> list[str]:
        result: list[str] = []
        for item in self.queue.list(industry_id=record.industry_id):
            if item.status in {VerificationStatus.COMPLETED, VerificationStatus.FAILED, VerificationStatus.UNVERIFIED}:
                continue
            for condition in item.pass_conditions + item.fail_conditions:
                match = self._indicator_match(condition, rows, record.industry_id)
                if match is not None:
                    result.append(self._append_verification_evidence(record, item, condition, match, as_of, source_family="indicator"))
        return result

    def _matching_result(self, item: PendingVerification, evidence_ids: list[str]) -> tuple[str | None, list[str]]:
        evidence = self.store.evidence_for(item.industry_id)
        wanted = set(evidence_ids)
        matched = [row for row in evidence if row.evidence_id in wanted and row.subject == item.claim]
        passed = [row for row in matched if row.action == "verification_pass"]
        failed = [row for row in matched if row.action == "verification_fail"]
        pass_conditions = {str(value).strip() for value in item.pass_conditions if str(value).strip()}
        fail_conditions = {str(value).strip() for value in item.fail_conditions if str(value).strip()}
        passed_conditions = {row.object for row in passed}
        failed_conditions = {row.object for row in failed}
        if fail_conditions & failed_conditions:
            return "failed", [row.evidence_id for row in failed]
        if pass_conditions and pass_conditions.issubset(passed_conditions):
            return "completed", [row.evidence_id for row in passed]
        return None, []

    def _append_verification_evidence(self, record, item: PendingVerification, condition: str, source: dict[str, Any], as_of: str, *, source_family: str) -> str:
        is_fail = condition in {str(value).strip() for value in item.fail_conditions}
        source_id = str(source.get("source") or source.get("source_id") or "source:unknown")
        published_at = str(source.get("published_at") or source.get("available_at") or as_of)
        evidence_id = "ev_" + hashlib.sha1(f"{record.industry_id}|{item.verification_id}|{condition}|{source_id}|{source.get('item_id') or source.get('event_id') or source.get('observation_id') or ''}|{record.playbook_version}".encode("utf-8")).hexdigest()[:16]
        evidence = EvidenceUnit(
            evidence_id=evidence_id,
            industry_id=record.industry_id,
            subject=item.claim,
            action="verification_fail" if is_fail else "verification_pass",
            object=condition,
            value=str(source.get("title") or source.get("name") or source.get("value") or "matched"),
            unit=str(source.get("unit") or "text"),
            evidence_class=EvidenceClass.CONFIRMED_FACT,
            source_tier=_source_tier(source),
            source_id=source_id,
            source_family=source_family,
            published_at=published_at,
            first_seen_at=as_of,
            available_at=as_of,
            excerpt=str(source.get("summary") or source.get("title") or source.get("name") or "")[:1000],
            playbook_version=str(record.playbook_version),
            direction="negative" if is_fail else "positive",
        )
        self.store.append_evidence(evidence)
        return evidence_id

    def _market_confirmation(
        self,
        record,
        playbook: dict[str, Any],
        as_of: str,
        market_root: Path | str | None,
        phase: str,
        intraday_quotes: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if phase == "pre_market":
            return {"phase": phase, "confirmed": False, "reason": "market_confirmation_deferred"}
        if intraday_quotes is not None:
            return self._intraday_market_confirmation(record, playbook, as_of, phase, intraday_quotes)
        if market_root is None:
            return {"phase": phase, "confirmed": False, "reason": "market_root_not_configured"}
        root = Path(market_root)
        reader = QeyesReader(root)
        candidates = benchmark_candidates_from_config(playbook)
        benchmark_code = ""
        benchmark_rows: list[dict[str, Any]] = []
        for code in candidates:
            rows = self._bars_until(reader.daily_bars(code), as_of)
            if len(rows) >= 2:
                benchmark_code, benchmark_rows = code, rows
                break
        if not benchmark_rows:
            return {"phase": phase, "confirmed": False, "reason": "benchmark_unavailable"}
        companies = [item for item in playbook.get("companies") or [] if isinstance(item, dict)]
        scores: list[dict[str, Any]] = []
        lookback = max(2, min(5, len(benchmark_rows)))
        benchmark_return = _period_return(benchmark_rows[-lookback:])
        for company in companies:
            code = _normalize_code(company.get("code"))
            rows = self._bars_until(reader.daily_bars(code), as_of)
            if len(rows) < 2:
                continue
            asset_return = _period_return(rows[-lookback:])
            rs = asset_return - benchmark_return
            scores.append({"code": code, "return": round(asset_return, 6), "relative_strength": round(rs, 6), "latest_date": rows[-1].get("date", "")})
        leaders = [row for row in scores if row["relative_strength"] >= 0.03 and row["return"] > benchmark_return]
        breadth = len(leaders) / len(scores) if scores else 0.0
        valid = bool(scores and leaders and breadth >= 0.5)
        payload = {
            "phase": phase,
            "benchmark_code": benchmark_code,
            "benchmark_return": round(benchmark_return, 6),
            "leaders": leaders,
            "breadth": round(breadth, 6),
            "company_count": len(scores),
            "as_of": as_of,
        }
        # Runtime timestamps are not facts. Exclude them from the evidence
        # identity so repeated slots with unchanged market data stay idempotent.
        fact_payload = {key: value for key, value in payload.items() if key != "as_of"}
        evidence_id = "ev_" + hashlib.sha1(f"{record.industry_id}|source:market|{json.dumps(fact_payload, ensure_ascii=False, sort_keys=True)}|{record.playbook_version}".encode("utf-8")).hexdigest()[:16]
        evidence = EvidenceUnit(
            evidence_id=evidence_id,
            industry_id=record.industry_id,
            subject=record.industry_name,
            action="market_confirmation",
            object="price/RS/breadth",
            value=json.dumps(payload, ensure_ascii=False, sort_keys=True),
            unit="ratio",
            evidence_class=EvidenceClass.CONFIRMED_FACT,
            source_tier=SourceTier.B,
            source_id="source:market",
            source_family="market",
            published_at=str(benchmark_rows[-1].get("datetime") or benchmark_rows[-1].get("date") or as_of),
            first_seen_at=as_of,
            available_at=as_of,
            excerpt="market price, relative strength, and breadth observation",
            playbook_version=str(record.playbook_version),
            direction="positive" if valid else "unknown",
        )
        new_evidence = self.store.append_evidence(evidence)
        previous_stage = record.opportunity_stage
        if valid and previous_stage in {OpportunityStage.ACCUMULATING_EVIDENCE, OpportunityStage.FUNDAMENTALLY_VALIDATED, OpportunityStage.MARKET_CONFIRMED}:
            record.opportunity_stage = OpportunityStage.MARKET_CONFIRMED
        return {"phase": phase, "confirmed": record.opportunity_stage == OpportunityStage.MARKET_CONFIRMED and valid, "evidence_id": evidence_id, "new_evidence": new_evidence, **payload}

    def _intraday_market_confirmation(
        self,
        record,
        playbook: dict[str, Any],
        as_of: str,
        phase: str,
        quotes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        by_code = {_normalize_code(row.get("code")): row for row in quotes if isinstance(row, dict) and _normalize_code(row.get("code"))}
        benchmark_code = next((code for code in benchmark_candidates_from_config(playbook) if code in by_code and by_code[code].get("available", True) is not False), "")
        if not benchmark_code:
            return {"phase": phase, "mode": "intraday", "confirmed": False, "reason": "benchmark_quote_unavailable"}
        benchmark_quote = by_code[benchmark_code]
        benchmark_change = _quote_change(benchmark_quote)
        scores: list[dict[str, Any]] = []
        for company in playbook.get("companies") or []:
            if not isinstance(company, dict):
                continue
            code = _normalize_code(company.get("code"))
            quote = by_code.get(code)
            if not quote or quote.get("available", True) is False:
                continue
            price = _quote_float(quote, "price", "close", "last")
            change = _quote_change(quote)
            if price <= 0 and change == 0.0:
                continue
            amount_ratio = _quote_amount_ratio(quote)
            position = _quote_price_position(quote)
            capital_confirmed = change >= 0.03 and amount_ratio >= 2.0 and position >= 0.55
            scores.append({
                "code": code,
                "price": price,
                "change_pct": round(change, 6),
                "relative_strength": round(change - benchmark_change, 6),
                "amount_ratio": round(amount_ratio, 6),
                "price_position": round(position, 6),
                "capital_confirmed": capital_confirmed,
            })
        leaders = [row for row in scores if row["relative_strength"] >= 0.03 and row["capital_confirmed"]]
        breadth = len(leaders) / len(scores) if scores else 0.0
        valid = bool(scores and leaders and breadth >= 0.5)
        payload = {
            "phase": phase,
            "mode": "intraday",
            "benchmark_code": benchmark_code,
            "benchmark_change_pct": round(benchmark_change, 6),
            "leaders": leaders,
            "breadth": round(breadth, 6),
            "company_count": len(scores),
            "as_of": as_of,
        }
        fact_payload = {key: value for key, value in payload.items() if key != "as_of"}
        evidence_id = "ev_" + hashlib.sha1(f"{record.industry_id}|source:market|{json.dumps(fact_payload, ensure_ascii=False, sort_keys=True)}|{record.playbook_version}".encode("utf-8")).hexdigest()[:16]
        evidence = EvidenceUnit(
            evidence_id=evidence_id,
            industry_id=record.industry_id,
            subject=record.industry_name,
            action="market_confirmation",
            object="intraday price/RS/breadth/capital",
            value=json.dumps(payload, ensure_ascii=False, sort_keys=True),
            unit="ratio",
            evidence_class=EvidenceClass.CONFIRMED_FACT,
            source_tier=SourceTier.B,
            source_id="source:market",
            source_family="market",
            published_at=str(benchmark_quote.get("timestamp") or benchmark_quote.get("available_at") or as_of),
            first_seen_at=as_of,
            available_at=as_of,
            excerpt="intraday price, relative strength, breadth, and capital observation",
            playbook_version=str(record.playbook_version),
            direction="positive" if valid else "unknown",
        )
        new_evidence = self.store.append_evidence(evidence)
        if valid and record.opportunity_stage in {OpportunityStage.ACCUMULATING_EVIDENCE, OpportunityStage.FUNDAMENTALLY_VALIDATED, OpportunityStage.MARKET_CONFIRMED}:
            record.opportunity_stage = OpportunityStage.MARKET_CONFIRMED
        return {"phase": phase, "mode": "intraday", "confirmed": record.opportunity_stage == OpportunityStage.MARKET_CONFIRMED and valid, "evidence_id": evidence_id, "new_evidence": new_evidence, **payload}

    @staticmethod
    def _bars_until(rows: list[dict[str, Any]], as_of: str) -> list[dict[str, Any]]:
        """Keep only point-in-time visible bars and return them chronologically."""
        try:
            cutoff = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
        except ValueError:
            cutoff = None
        visible: list[dict[str, Any]] = []
        for row in rows:
            raw = str(row.get("datetime") or row.get("date") or "").strip()
            if not raw:
                continue
            try:
                observed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                try:
                    observed = datetime.fromisoformat(raw[:10])
                except ValueError:
                    continue
            if cutoff is not None:
                if observed.tzinfo is None and cutoff.tzinfo is not None:
                    observed = observed.replace(tzinfo=cutoff.tzinfo)
                elif observed.tzinfo is not None and cutoff.tzinfo is None:
                    cutoff = cutoff.replace(tzinfo=observed.tzinfo)
                if observed > cutoff:
                    continue
            visible.append(row)
        return sorted(visible, key=lambda item: str(item.get("datetime") or item.get("date") or ""))

    def _refresh_snapshot(
        self,
        record,
        as_of: str,
        verification: dict[str, Any],
        market: dict[str, Any],
        playbook: dict[str, Any],
    ) -> dict[str, Any]:
        evidence = self.store.evidence_for(record.industry_id)
        pending = self.queue.list(industry_id=record.industry_id, statuses={VerificationStatus.PENDING, VerificationStatus.DUE, VerificationStatus.OVERDUE})
        all_evidence_ids = [row.evidence_id for row in evidence]
        all_counter_ids = [row.evidence_id for row in evidence if row.direction.casefold() in {"negative", "counter", "bearish", "refutation"}]
        all_pending_ids = [row.verification_id for row in pending]
        kept_evidence_ids = all_evidence_ids[-MAX_SNAPSHOT_EVIDENCE_IDS:]
        kept_counter_ids = all_counter_ids[-MAX_SNAPSHOT_COUNTER_IDS:]
        kept_pending_ids = all_pending_ids[:MAX_SNAPSHOT_PENDING_IDS]
        previous = self.store.latest_snapshot(record.industry_id)
        snapshot_id = "snap_" + hashlib.sha1(f"{record.industry_id}|{record.playbook_version}|{as_of}|{record.opportunity_stage.value}|{len(all_evidence_ids)}|{','.join(kept_evidence_ids)}".encode("utf-8")).hexdigest()[:16]
        reason = "verification state changed" if verification["completed_count"] or verification["failed_count"] else "market confirmation observation updated"
        snapshot = OpportunitySnapshot(
            snapshot_id=snapshot_id,
            industry_id=record.industry_id,
            evaluation_as_of=as_of,
            config_version=str(record.playbook_version),
            opportunity_stage=record.opportunity_stage,
            theme_state=record.theme_state,
            evidence_ids=kept_evidence_ids,
            counter_evidence_ids=kept_counter_ids,
            pending_verification_ids=kept_pending_ids,
            scores={
                "market_breadth": float(market.get("breadth") or 0.0),
                "evidence_total": float(len(all_evidence_ids)),
                "counter_evidence_total": float(len(all_counter_ids)),
                "pending_verification_total": float(len(all_pending_ids)),
            },
            change_reason=reason,
        )
        self.store.append_snapshot(snapshot)
        stage_changed = previous is None or previous.opportunity_stage != record.opportunity_stage
        if stage_changed:
            self.store.append_transition({
                "transition_id": "transition_" + snapshot.snapshot_id,
                "industry_id": record.industry_id,
                "from_stage": previous.opportunity_stage.value if previous else OpportunityStage.BASELINE.value,
                "to_stage": record.opportunity_stage.value,
                "evaluation_as_of": as_of,
                "config_version": record.playbook_version,
                "reason": reason,
            })
        verification_changed = bool(verification["completed_count"] or verification["failed_count"])
        notified = 0
        if stage_changed or verification_changed:
            material_payload = {
                "industry_id": record.industry_id,
                "playbook_version": record.playbook_version,
                "stage": record.opportunity_stage.value,
                "stage_changed": stage_changed,
                "verification_completed_count": verification["completed_count"],
                "verification_failed_count": verification["failed_count"],
                "verification_evidence_ids": sorted(verification["new_result_evidence_ids"]),
            }
            notified = int(self.notifications.record_if_new({
                "industry_id": record.industry_id,
                "playbook_version": record.playbook_version,
                "delta": [reason],
                "evidence_ids": snapshot.evidence_ids,
                "why_now": reason,
                "next_verification_ids": snapshot.pending_verification_ids,
                "material_change_payload": material_payload,
            }))
        report = build_opportunity_report(
            snapshot,
            [row for row in evidence if row.evidence_id in set(verification["new_result_evidence_ids"]) or row.evidence_id == market.get("evidence_id")],
            pending,
            playbook,
            previous_snapshot=previous,
        )
        report_paths = write_opportunity_report(report, self.project_root / "reports" / "opportunity", as_of=as_of)
        return {
            "report_paths": {key: str(value) for key, value in report_paths.items()},
            "notified_count": notified,
        }

    @staticmethod
    def _event_rows(path: Path, as_of: str) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        rows = payload.get("events", {}) if isinstance(payload, dict) else {}
        values = list(rows.values()) if isinstance(rows, dict) else rows if isinstance(rows, list) else []
        return [row for row in values if isinstance(row, dict) and _available_at(row) <= as_of]

    @staticmethod
    def _indicator_rows(path: Path, as_of: str) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        return [row for row in read_jsonl(path) if isinstance(row, dict) and _available_at(row) <= as_of]

    # -- 缓存包装（同一轮 run_once 内跨行业复用，避免 6 次重复解析 38 MB）--

    @staticmethod
    def _file_signature(path: Path) -> tuple[int, int] | None:
        try:
            st = path.stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _cached_rows(self, key: str, path: Path, as_of: str, loader) -> list[dict[str, Any]]:
        cache_key = (f"{key}:{path}", as_of)
        signature = self._file_signature(path)
        cached = self._rows_cache.get(cache_key)
        if cached is not None and cached[0] == signature:
            return cached[1]
        rows = loader(path, as_of)
        if len(self._rows_cache) > 64:
            self._rows_cache.clear()
        self._rows_cache[cache_key] = (signature, rows)
        return rows

    def _event_rows_cached(self, path: Path, as_of: str) -> list[dict[str, Any]]:
        return self._cached_rows("events", path, as_of, self._event_rows)

    def _indicator_rows_cached(self, path: Path, as_of: str) -> list[dict[str, Any]]:
        return self._cached_rows("indicators", path, as_of, self._indicator_rows)

    @staticmethod
    def _event_matches(record, condition: str, rows: list[dict[str, Any]]) -> bool:
        condition = str(condition or "").strip().casefold()
        if not condition:
            return False
        for row in rows:
            if not _industry_matches(record, row):
                continue
            text = " ".join(str(row.get(key) or "") for key in ("title", "summary")).casefold()
            if condition in text:
                return True
        return False

    @staticmethod
    def _event_for_condition(record, condition: str, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
        condition = str(condition or "").strip().casefold()
        for row in rows:
            if _industry_matches(record, row) and condition in " ".join(str(row.get(key) or "") for key in ("title", "summary")).casefold():
                return row
        return None

    @classmethod
    def _indicator_match(cls, condition: str, rows: list[dict[str, Any]], industry_id: str) -> dict[str, Any] | None:
        parsed = cls._COMPARATOR.match(str(condition or "").strip())
        if parsed is None:
            return None
        lhs, operator, rhs_text = parsed.groups()
        try:
            rhs = float(rhs_text)
        except ValueError:
            return None
        lhs = lhs.strip().casefold()
        for row in rows:
            if str(row.get("industry_id") or "") != industry_id:
                continue
            name = str(row.get("name") or row.get("indicator_id") or "").strip().casefold()
            if not name or not (lhs == name or lhs in name or name in lhs):
                continue
            try:
                value = float(row.get("value"))
            except (TypeError, ValueError):
                continue
            ok = {">=": value >= rhs, "<=": value <= rhs, ">": value > rhs, "<": value < rhs, "=": value == rhs}[operator]
            if ok:
                return row
        return None

    def _incremental_rows(
        self,
        record,
        source_id: str,
        rows: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        watermark = self.watermarks.get(record.industry_id, source_id)
        if watermark.status == "pending" and source_id in record.source_watermarks:
            try:
                watermark = SourceWatermark.from_dict({"source_id": source_id, **record.source_watermarks[source_id]})
            except (TypeError, ValueError):
                pass
        previous_time = str(watermark.cursor or "")
        previous_id = str(watermark.last_item_id or "")
        if not previous_time and not previous_id:
            return list(rows)
        result: list[dict[str, Any]] = []
        for row in rows:
            current_time = _available_at(row)
            current_id = str(row.get("event_id") or row.get("observation_id") or row.get("item_id") or "")
            if current_time > previous_time or (current_time == previous_time and current_id > previous_id):
                result.append(row)
        return result

    def _advance_watermark(self, record, source_id: str, rows: list[dict[str, Any]], as_of: str) -> None:
        latest = max(rows, key=lambda row: (_available_at(row), str(row.get("event_id") or row.get("observation_id") or row.get("item_id") or "")))
        watermark = self.watermarks.get(record.industry_id, source_id)
        watermark.cursor = _available_at(latest)
        watermark.last_item_id = str(latest.get("event_id") or latest.get("observation_id") or latest.get("item_id") or "") or watermark.last_item_id
        watermark.last_seen_at = _available_at(latest)
        watermark.last_attempt_at = as_of
        watermark.last_success_at = as_of
        watermark.last_error = None
        watermark.status = "ready"
        watermark.item_count = len(rows)
        self.watermarks.put(record.industry_id, watermark)
        record.source_watermarks[source_id] = watermark.to_dict()


def _available_at(row: dict[str, Any]) -> str:
    explicit = str(row.get("available_at") or "").strip()
    if explicit:
        return explicit
    published = str(row.get("published_at") or "").strip()
    first_seen = str(row.get("first_seen_at") or "").strip()
    if published and first_seen:
        return max(published, first_seen)
    return published or first_seen


def _industry_matches(record, row: dict[str, Any]) -> bool:
    industry_id = str(row.get("industry_id") or "").strip()
    if industry_id:
        return industry_id == record.industry_id
    values = row.get("industries") or row.get("industry") or []
    if isinstance(values, str):
        values = [values]
    if not values:
        text = " ".join(str(row.get(key) or "") for key in ("title", "summary")).casefold()
        names = {record.industry_name.casefold(), record.normalized_industry_name.casefold()}
        return any(name and name in text for name in names)
    names = {record.industry_name.casefold(), record.normalized_industry_name.casefold()}
    return bool(names.intersection({str(value).strip().casefold() for value in values if str(value).strip()}))


def _event_family(row: dict[str, Any]) -> str:
    signal = str(row.get("signal_type") or "").casefold()
    if "policy" in signal:
        return "policy"
    if "earning" in signal or "report" in signal:
        return "earnings"
    return "event"


def _source_tier(source: dict[str, Any]) -> SourceTier:
    family = _event_family(source)
    if family == "policy":
        return SourceTier.S
    if family == "earnings":
        return SourceTier.A
    if source.get("source_family") == "indicator" or source.get("source_id"):
        return SourceTier.A
    return SourceTier.B


def _quote_float(row: dict[str, Any], *keys: str) -> float:
    for key in keys:
        try:
            value = row.get(key)
            if value not in (None, ""):
                return float(value)
        except (TypeError, ValueError):
            continue
    return 0.0


def _quote_change(row: dict[str, Any]) -> float:
    change = _quote_float(row, "change_pct")
    if change:
        return change
    price = _quote_float(row, "price", "close", "last")
    previous = _quote_float(row, "last_close", "pre_close", "lastclose")
    return price / previous - 1.0 if price > 0 and previous > 0 else 0.0


def _quote_amount_ratio(row: dict[str, Any]) -> float:
    explicit = _quote_float(row, "amount_ratio")
    if explicit:
        return explicit
    amount = _quote_float(row, "amount")
    average = _quote_float(row, "avg_amount", "average_amount")
    return amount / average if amount > 0 and average > 0 else 0.0


def _quote_price_position(row: dict[str, Any]) -> float:
    price = _quote_float(row, "price", "close", "last")
    low = _quote_float(row, "low")
    high = _quote_float(row, "high")
    if price <= 0 or high <= low:
        return 0.5 if price > 0 else 0.0
    return max(0.0, min(1.0, (price - low) / (high - low)))


def _period_return(rows: list[dict[str, Any]]) -> float:
    if len(rows) < 2:
        return 0.0
    try:
        start = float(rows[0].get("close") or 0.0)
        end = float(rows[-1].get("close") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return end / start - 1.0 if start > 0 else 0.0


def _normalize_code(value: Any) -> str:
    raw = str(value or "").strip().split(".")[0]
    digits = "".join(ch for ch in raw if ch.isdigit())
    return digits.zfill(6)[:6] if digits else ""


def _plus_minutes(value: str, minutes: int) -> str:
    return (datetime.fromisoformat(value) + timedelta(minutes=minutes)).isoformat()


_CONDITION_STOP_RE = re.compile(
    r"[，。、；：！？,.;:!?（）()\[\]【】\"'“”‘’/\\|\s]+"
    r"|核实|确认|验证|等待|关注|观察|跟踪|核查|是否|存在|或者|以及|及其|相关|后续|进一步|下一期|正式|发布|披露|公告|消息|情况|数据|指标"
)
_NEGATIVE_MARKERS = ("否认", "未确认", "取消", "终止", "失败", "不属实", "辟谣", "低于预期", "下滑", "下降", "证伪")


def _extract_meaningful_tokens(text: str) -> list[str]:
    parts = [part.strip() for part in _CONDITION_STOP_RE.split(str(text or "").casefold()) if len(part.strip()) >= 2]
    seen: list[str] = []
    for part in parts:
        if part not in seen:
            seen.append(part)
    return seen


def _condition_keywords_match(condition: str, claim: str, text: str, *, is_fail: bool = False) -> bool:
    if len(condition) < 12:
        return False
    if is_fail and not any(marker in text for marker in _NEGATIVE_MARKERS):
        return False
    if not is_fail and any(marker in text for marker in ("辟谣", "不属实", "否认")):
        return False
    cond_tokens = _extract_meaningful_tokens(condition)
    if len(cond_tokens) < 2:
        return False
    claim_tokens = _extract_meaningful_tokens(claim)
    cond_hits = sum(1 for tok in cond_tokens if tok in text)
    claim_hits = sum(1 for tok in claim_tokens if tok in text)
    required_cond_hits = max(2, min(3, (len(cond_tokens) + 1) // 2))
    return cond_hits >= required_cond_hits and (claim_hits >= 1 or not claim_tokens)


__all__ = ["OpportunityRuntime"]
