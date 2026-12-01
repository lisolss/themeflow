"""OpportunityStage 影子推导。

背景
----
生产路径（``telegram_tracker.TelegramIndustryTracker``，由 ThemeFlow-TelegramFetch
计划任务每 30 分钟触发）在构造快照时把 ``opportunity_stage`` **硬编码为 baseline**，
并且 ``scores`` 恒为空。真正的推导逻辑存在于 ``tracker.OpportunityTracker._derive_stage``，
但那条路径从未在生产上产出过快照 —— 结果是 industry_snapshots.jsonl 里 7,697 条
快照 100% 是 baseline，行业机会的"成熟度"完全没有推进。

本模块按 ``sentiment_shadow`` 已验证的做法改造：**先影子计算，不改交易状态**。

- 快照里的 ``opportunity_stage`` 仍写原值（baseline），保持下游通知与信号行为不变；
- 影子结论单独落 ``data/opportunity/stage_shadow.jsonl``，并在快照里附
  ``shadow_stage`` / ``shadow_stage_reason`` / ``shadow_scores`` 便于 GUI 展示与人工核对；
- 同时回填 ``scores``（``validation_score`` 是纯函数，不吃资金/行情输入，见下）。

为什么 scores 可以直接接上
--------------------------
``validation_score`` 只统计"独立来源家族数"，不依赖行情或资金确认，
因此它不影响 BUY 类判定；而 ``market_breadth`` 等需要实时行情的分项留待后续阶段，
避免在没有行情输入时写出误导性的 0 分。

影子期结束后（人工核对 5-10 个交易日），只需把 ``PromoteShadowStages`` 切换为
真实写入即可完成阶段二收口。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from themeflow.core.archive import append_jsonl, atomic_write_json, read_jsonl
from themeflow.opportunity.models import EvidenceUnit, OpportunityStage, SourceTier

# 视为「反证」的方向取值，与 tracker._derive_stage 保持一致
_COUNTER_DIRECTIONS = {"negative", "counter", "bearish", "refutation"}

# 达到 accumulating_evidence 所需的独立来源家族数
MIN_FAMILIES_FOR_ACCUMULATING = 2

# 判定 invalidated 所需的独立反证来源家族数。
#
# 为什么不是 1：实测 8,327 条证据里，direction=negative 且 tier∈{S,A} 的记录
# **全部来自同一个家族** telegram:financial_express，且绝大多数是「澄清式利空」而非
# 逻辑反驳 —— 例如公司公告"不涉及人形机器人制造"、统计局生猪价格环比下跌、
# 交易所异动风险提示、证监会处罚通报。这类信息是**风险提示**，不是"行业机会证伪"。
# 单一家族的负面情绪会把所有行业一次性判成 invalidated（实测 6/6 全部误判），
# 因此要求至少 2 个独立家族的反证才允许降级，宁可不判也不误判。
MIN_COUNTER_FAMILIES_FOR_INVALIDATED = 2


@dataclass(slots=True)
class StageDecision:
    """一次影子推导的结论。"""

    stage: OpportunityStage
    reason: str
    validation_score: float
    source_families: list[str]
    evidence_count: int
    counter_evidence_count: int
    strong_counter_families: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage.value,
            "reason": self.reason,
            "validation_score": self.validation_score,
            "source_families": list(self.source_families),
            "evidence_count": self.evidence_count,
            "counter_evidence_count": self.counter_evidence_count,
            "strong_counter_families": list(self.strong_counter_families),
        }


def derive_stage_from_evidence(
    *,
    current_stage: OpportunityStage,
    evidence: Iterable[EvidenceUnit],
    counter_evidence: Iterable[EvidenceUnit] = (),
) -> StageDecision:
    """按证据成熟度推导 OpportunityStage，纯函数、无副作用。

    规则（与 docs/industry_opportunity_detection_methodology.md §7.1 对齐）：

    - 存在 **>=2 个独立家族**的 S/A 级反证 -> invalidated
    - 独立来源家族 >= 2                     -> accumulating_evidence
    - 存在证据但家族不足                    -> anomaly
    - 完全没有证据                          -> 维持当前（首次为 baseline）

    注意：``fundamentally_validated`` / ``market_confirmed`` / ``crowded`` 需要
    硬兑现证据或实时行情确认，本影子阶段**刻意不推导**，避免高估成熟度。

    这是 ``EvidenceIndex.decision_for`` 的对象版入口，两者共用同一套判定逻辑。
    """
    counter_rows = [
        {"source_family": str(item.source_family or ""), "source_tier": item.source_tier.value, "direction": str(item.direction or "unknown")}
        for item in counter_evidence
    ]
    positive_rows = [
        {"source_family": str(item.source_family or ""), "source_tier": item.source_tier.value, "direction": str(item.direction or "unknown")}
        for item in evidence
        if str(item.direction or "").casefold() not in _COUNTER_DIRECTIONS
    ]
    return _decide_from_rows(current_stage=current_stage, positive=positive_rows, counter=counter_rows)


class StageShadowLedger:
    """影子结论的 append-only 账本 + 每个行业的最新快照。

    ``_latest`` 在内存中增量维护：``record()`` 直接更新它，并把小体积的汇总文件
    原子写出。只有在进程首次启动时才整体读一遍账本，因此整轮 run_once 无论处理
    多少条消息，账本都只被解析一次。
    """

    SCHEMA_VERSION = "stage_shadow_v1"

    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.ledger_path = self.root / "stage_shadow.jsonl"
        self.latest_path = self.root / "stage_shadow_latest.json"
        self._latest: dict[str, dict[str, Any]] = {}
        self._loaded = False

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        for row in read_jsonl(self.ledger_path):
            if not isinstance(row, dict):
                continue
            industry_id = str(row.get("industry_id") or "")
            if not industry_id:
                continue
            current = self._latest.get(industry_id)
            if current is None or str(row.get("evaluation_as_of") or "") >= str(current.get("evaluation_as_of") or ""):
                self._latest[industry_id] = row

    def record(
        self,
        *,
        industry_id: str,
        industry_name: str,
        evaluation_as_of: str,
        observed_stage: OpportunityStage,
        decision: StageDecision,
        playbook_version: str | None,
    ) -> dict[str, Any]:
        self._ensure_loaded()
        payload = {
            "schema_version": self.SCHEMA_VERSION,
            "industry_id": industry_id,
            "industry_name": industry_name,
            "evaluation_as_of": evaluation_as_of,
            "observed_stage": observed_stage.value,
            "shadow_stage": decision.stage.value,
            "shadow_reason": decision.reason,
            "shadow_scores": {"validation_score": round(decision.validation_score, 4)},
            "source_families": decision.source_families,
            "evidence_count": decision.evidence_count,
            "counter_evidence_count": decision.counter_evidence_count,
            "strong_counter_families": decision.strong_counter_families,
            "would_change_stage": decision.stage != observed_stage,
            "playbook_version": playbook_version,
            "recorded_at": datetime.now(timezone.utc).astimezone().isoformat(),
        }
        append_jsonl(self.ledger_path, payload)
        current = self._latest.get(industry_id)
        if current is None or str(payload["evaluation_as_of"]) >= str(current.get("evaluation_as_of") or ""):
            self._latest[industry_id] = payload
        self._write_latest()
        return payload

    def _write_latest(self) -> dict[str, Any]:
        ledger = dict(self._latest)
        payload = {
            "schema_version": self.SCHEMA_VERSION,
            "generated_at": datetime.now(timezone.utc).astimezone().isoformat(),
            "industries": ledger,
            "stage_counts": _count_by(ledger, "shadow_stage"),
            "observed_stage_counts": _count_by(ledger, "observed_stage"),
            "would_change_count": sum(1 for row in ledger.values() if row.get("would_change_stage")),
        }
        atomic_write_json(self.latest_path, payload)
        return payload

    def refresh_latest(self) -> dict[str, Any]:
        """用当前内存视图重写汇总文件（供显式调用，例如 run 结束时）。"""
        self._ensure_loaded()
        return self._write_latest()

    def read_latest(self) -> dict[str, Any]:
        import json

        empty = {
            "schema_version": self.SCHEMA_VERSION,
            "industries": {},
            "stage_counts": {},
            "observed_stage_counts": {},
            "would_change_count": 0,
            "generated_at": None,
        }
        if not self.latest_path.exists():
            return empty
        try:
            payload = json.loads(self.latest_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return empty
        return payload if isinstance(payload, dict) else empty


def _count_by(rows: dict[str, dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows.values():
        value = str(row.get(key) or "unknown")
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: -item[1]))


class EvidenceIndex:
    """按行业缓存的证据索引，避免每轮重复解析 11 MB 的 evidence_units.jsonl。

    生产路径每 30 分钟跑一次，一轮最多处理 3 条消息 × N 个行业。若每条消息都
    重新读取整个证据文件，开销会随证据量线性增长（当前 8,327 条 / 11 MB）。
    这里在启动时读一次并建立内存索引，新证据通过 ``add`` 增量并入。

    只缓存推导阶段真正需要的字段（family / tier / direction），
    不保留完整 EvidenceUnit，以控制内存占用。
    """

    __slots__ = ("_by_industry", "_seen")

    def __init__(self) -> None:
        self._by_industry: dict[str, list[dict[str, str]]] = {}
        self._seen: set[str] = set()

    @classmethod
    def from_path(cls, path: Path | str) -> "EvidenceIndex":
        index = cls()
        for row in read_jsonl(path):
            if isinstance(row, dict):
                index.add_row(row)
        return index

    def add_row(self, row: dict[str, Any]) -> None:
        evidence_id = str(row.get("evidence_id") or "")
        if evidence_id and evidence_id in self._seen:
            return
        industry_id = str(row.get("industry_id") or "")
        if not industry_id:
            return
        if evidence_id:
            self._seen.add(evidence_id)
        self._by_industry.setdefault(industry_id, []).append({
            "source_family": str(row.get("source_family") or ""),
            "source_tier": str(row.get("source_tier") or ""),
            "direction": str(row.get("direction") or "unknown"),
        })

    def for_industry(self, industry_id: str) -> list[dict[str, str]]:
        return self._by_industry.get(industry_id, [])

    def decision_for(
        self,
        *,
        industry_id: str,
        current_stage: OpportunityStage,
    ) -> StageDecision:
        rows = self.for_industry(industry_id)
        positive = [
            row for row in rows
            if str(row.get("direction") or "").casefold() not in _COUNTER_DIRECTIONS
        ]
        counter = [
            row for row in rows
            if str(row.get("direction") or "").casefold() in _COUNTER_DIRECTIONS
        ]
        return _decide_from_rows(current_stage=current_stage, positive=positive, counter=counter)


def _decide_from_rows(
    *,
    current_stage: OpportunityStage,
    positive: list[dict[str, str]],
    counter: list[dict[str, str]],
) -> StageDecision:
    # 反证必须来自 >=2 个独立家族才允许判 invalidated（见上方常量说明）
    strong_families = sorted({
        str(row.get("source_family") or "")
        for row in counter
        if str(row.get("source_tier") or "") in {SourceTier.S.value, SourceTier.A.value}
        and str(row.get("source_family") or "").strip()
    })
    if len(strong_families) >= MIN_COUNTER_FAMILIES_FOR_INVALIDATED:
        return StageDecision(
            stage=OpportunityStage.INVALIDATED,
            reason=f"{len(strong_families)} 个独立来源家族给出 S/A 级反证：{', '.join(strong_families)}",
            validation_score=0.0,
            source_families=[],
            evidence_count=0,
            counter_evidence_count=len(counter),
            strong_counter_families=strong_families,
        )
    families = sorted({
        str(row.get("source_family") or "")
        for row in positive
        if str(row.get("source_family") or "").strip()
    })
    validation_score = min(1.0, len(families) / float(MIN_FAMILIES_FOR_ACCUMULATING))
    if len(families) >= MIN_FAMILIES_FOR_ACCUMULATING:
        return StageDecision(
            stage=OpportunityStage.ACCUMULATING_EVIDENCE,
            reason=f"{len(families)} 个独立来源家族持续累积证据：{', '.join(families)}",
            validation_score=validation_score,
            source_families=families,
            evidence_count=len(positive),
            counter_evidence_count=len(counter),
            strong_counter_families=[],
        )
    if positive:
        return StageDecision(
            stage=OpportunityStage.ANOMALY,
            reason=f"仅有 {len(families)} 个来源家族（需 >={MIN_FAMILIES_FOR_ACCUMULATING} 才升级）：{', '.join(families) or '未知'}",
            validation_score=validation_score,
            source_families=families,
            evidence_count=len(positive),
            counter_evidence_count=len(counter),
            strong_counter_families=[],
        )
    return StageDecision(
        stage=current_stage,
        reason="暂无独立证据，维持当前阶段",
        validation_score=0.0,
        source_families=[],
        evidence_count=0,
        counter_evidence_count=len(counter),
        strong_counter_families=[],
    )
