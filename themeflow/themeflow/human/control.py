from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from themeflow.core.archive import append_jsonl, read_jsonl
from themeflow.schemas import HumanDecision


class HumanControlPlane:
    def __init__(self, ledger_path: Path | str):
        self.ledger_path = Path(ledger_path)

    def record(
        self,
        action: str,
        theme_id: str,
        signal_id: str | None,
        reason: str,
        operator: str,
        confidence: float = 1.0,
        size_hint: str = "",
        override_fields: dict | None = None,
        linked_evidence_ids: list[str] | None = None,
    ) -> HumanDecision:
        decision = HumanDecision(
            decision_id=f"hd_{uuid4().hex}",
            timestamp=datetime.now(timezone.utc),
            operator=operator,
            theme_id=theme_id,
            signal_id=signal_id,
            action=action,
            reason=reason,
            confidence=confidence,
            size_hint=size_hint,
            override_fields=override_fields or {},
            linked_evidence_ids=linked_evidence_ids or [],
        )
        append_jsonl(self.ledger_path, decision.to_dict())
        return decision

    def list_decisions(self) -> list[dict]:
        return read_jsonl(self.ledger_path)
