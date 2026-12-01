from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from themeflow.opportunity.models import IndustryPlaybookDraft

PROMPT_VERSION = "playbook_generation_v3"


class DraftGenerationError(ValueError):
    pass


def build_playbook_prompt(industry_name: str, industry_id: str) -> str:
    return f"""任务：playbook_generation
输入行业名：{industry_name}
系统行业ID：{industry_id}

严格 JSON：只输出一个 JSON 对象，不能输出 Markdown，不能输出解释，也不得再包裹 draft_payload。
JSON 必须直接使用以下正式 Gate 字段：
{{
  "industry_id": "{industry_id}", "name": "", "aliases": [], "exclusions": [],
  "keywords": [{{"term": "", "confidence": 0.0, "discovery_reason": ""}}],
  "synonyms": [{{"term": "", "confidence": 0.0, "discovery_reason": ""}}],
  "supply_chain": [{{"stage": "", "entities": []}}],
  "drivers": [{{"driver_id": "", "name": "", "category": "", "confidence": 0.0, "discovery_reason": ""}}],
  "indicators": [{{"indicator_id": "", "name": "", "unit": "", "frequency": "daily|weekly|monthly|quarterly|event_driven", "timing": "leading|coincident|lagging", "lag_days": 0, "source_refs": [], "confidence": 0.0, "discovery_reason": ""}}],
  "event_taxonomy": {{}}, "transmission_graph": [],
  "companies": [{{"code": "六位数字", "name": "", "exposure": "direct|indirect|thematic", "chain_stage": "", "confidence": 0.0, "discovery_reason": "", "source_refs": []}}],
  "claim_templates": [], "invalidators": [],
  "sources": [{{"source_id": "", "source_family": "", "source_type": "", "tier": "S|A|B|C|D", "url": "", "query_template": "", "frequency": "daily|weekly|monthly|quarterly|event_driven"}}],
  "support_paths": [{{"path_id": "", "nodes": []}}], "counter_paths": [{{"path_id": "", "nodes": []}}],
  "tracking_policy": {{}}, "alert_policy": {{}}
}}

补齐关键词、同义词、产业链、驱动、指标、来源、查询模板、公司候选、支持路径、反证路径和跟踪频率。
事件类型只能使用：policy_change、price_change、capacity_change、demand_change、inventory_change、order_contract、guidance_change、earnings_surprise、approval_regulatory、clinical_readout、licensing_bd、technology_breakthrough、supply_disruption、financing_balance_sheet、competitor_action、risk_incident。
frequency 只能使用 realtime、hourly、daily、weekly、monthly、quarterly、event_driven、earnings_period；每个 source 必须有 frequency；url 字段无法核验时省略，不要写 unknown。未知内容写 unknown，不得编造事实；公司代码必须先核验，无法核验时不要把公司放入 companies。不得输出或修改 OpportunityStage、ThemeState、BUY、signal_type、priority。LLM 只生成 IndustryPlaybookDraft，不得改变运行时状态。"""


def generate_playbook_draft(industry_name: str, *, router: Any, industry_id: str) -> IndustryPlaybookDraft:
    prompt = build_playbook_prompt(industry_name, industry_id)
    try:
        response = router.call("playbook_generation", prompt)
    except Exception as exc:
        raise DraftGenerationError(f"LLM provider call failed: {type(exc).__name__}: {exc}") from exc
    generated_at = IndustryPlaybookDraft.now()
    if isinstance(response, dict) and response.get("dry_run"):
        return IndustryPlaybookDraft(
            input_industry_name=industry_name,
            industry_id=industry_id,
            generated_at=generated_at,
            model=str(response.get("model") or "unknown"),
            prompt_version=PROMPT_VERSION,
            draft_payload=None,
            research_gaps=["LLM provider is dry-run or not configured"],
            generation_status="dry_run",
            dry_run=True,
        )
    content = _extract_content(response)
    try:
        payload = json.loads(_strip_code_fence(content))
    except json.JSONDecodeError as exc:
        raise DraftGenerationError(f"LLM returned invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise DraftGenerationError("LLM playbook payload must be a JSON object")
    payload = _unwrap_draft_payload(payload)
    return IndustryPlaybookDraft(
        input_industry_name=industry_name,
        industry_id=industry_id,
        generated_at=generated_at,
        model=str(response.get("model") or "unknown") if isinstance(response, dict) else "unknown",
        prompt_version=PROMPT_VERSION,
        draft_payload=payload,
        research_gaps=list(payload.get("research_gaps") or []),
        generation_status="generated",
        dry_run=False,
    )


def _unwrap_draft_payload(payload: dict[str, Any]) -> dict[str, Any]:
    # Some providers follow the envelope wording literally and return
    # {"draft_payload": {<playbook>}}. The persisted IndustryPlaybookDraft
    # must contain the canonical playbook object, never a second envelope.
    nested = payload.get("draft_payload")
    if isinstance(nested, dict) and set(payload).issubset({"draft_payload", "research_gaps"}):
        return nested
    return payload


def _extract_content(response: Any) -> str:
    if isinstance(response, dict):
        choices = response.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message") if isinstance(choices[0], dict) else None
            if isinstance(message, dict) and isinstance(message.get("content"), str):
                return message["content"]
        if isinstance(response.get("content"), str):
            return response["content"]
    raise DraftGenerationError("LLM response has no text content")


def _strip_code_fence(content: str) -> str:
    value = content.strip()
    value = re.sub(r"^```(?:json)?\s*", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\s*```$", "", value)
    return value.strip()

