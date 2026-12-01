from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from themeflow.llm.router import LLMRouter
from themeflow.schemas import Evidence, StateTransition, Theme


class LLMEvidenceBuilder:
    def __init__(self, router: LLMRouter) -> None:
        self.router = router

    def resurrection_reasoning(self, theme: Theme, profile: dict[str, Any]) -> Evidence:
        prompt = (
            "判断这个沉寂题材是否具备复活逻辑。只输出推理证据，不允许直接给交易状态。\n"
            f"theme={theme.to_dict()}\nprofile={profile}"
        )
        task_name = (
            "resurrection_reasoning"
            if "resurrection_reasoning" in getattr(self.router, "task_routes", {})
            or "resurrection_review" not in getattr(self.router, "task_routes", {})
            else "resurrection_review"
        )
        response = self.router.call(task_name, prompt)
        return Evidence(
            evidence_id=f"ev_{theme.theme_id}_llm_resurrection",
            theme_id=theme.theme_id,
            timestamp=datetime.now(timezone.utc),
            evidence_type="llm_resurrection_reasoning",
            claim="LLM resurrection reasoning recorded as non-triggering evidence",
            value={"task": task_name, "profile": profile, "response": response},
            confidence=0.5,
        )

    def state_explain(self, theme: Theme, transition: StateTransition, evidence: list[Evidence]) -> Evidence:
        prompt = (
            "解释这个题材状态转换的证据和反证。只做解释，不允许直接给交易状态。\n"
            f"theme={theme.to_dict()}\ntransition={transition.to_dict()}\n"
            f"evidence={[item.to_dict() for item in evidence]}"
        )
        response = self.router.call("state_explain", prompt)
        return Evidence(
            evidence_id=f"ev_{theme.theme_id}_llm_state_explain",
            theme_id=theme.theme_id,
            timestamp=datetime.now(timezone.utc),
            evidence_type="llm_state_explain",
            claim="LLM state explanation recorded as non-triggering evidence",
            value={"task": "state_explain", "transition_id": transition.transition_id, "response": response},
            confidence=0.5,
        )
