from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from themeflow.core.archive import atomic_write_json, append_jsonl, read_jsonl
from themeflow.opportunity.models import IndustryPlaybookDraft
from themeflow.opportunity.playbook import playbook_version_hash


class PublishError(ValueError):
    pass


class PlaybookVersionStore:
    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.ledger_path = self.root / "playbook_versions.jsonl"

    def publish(self, draft: IndustryPlaybookDraft, *, confirmation: dict[str, Any], gate_errors: list[str] | None = None) -> dict[str, Any]:
        if draft.dry_run or not draft.draft_payload:
            raise PublishError("dry-run or empty draft cannot be published")
        if not isinstance(confirmation, dict) or confirmation.get("confirmed") is not True:
            raise PublishError("publish requires explicit confirmation")
        if not str(confirmation.get("operator") or "").strip():
            raise PublishError("publish requires a non-empty operator")
        if gate_errors:
            raise PublishError("draft failed Gate: " + "; ".join(gate_errors))
        version_hash = playbook_version_hash(draft.draft_payload)
        for row in read_jsonl(self.ledger_path):
            if isinstance(row, dict) and row.get("industry_id") == draft.industry_id and row.get("version_hash") == version_hash:
                return row
        version_numbers = []
        for row in read_jsonl(self.ledger_path):
            if not isinstance(row, dict) or row.get("industry_id") != draft.industry_id:
                continue
            value = str(row.get("version_id") or "")
            try:
                version_numbers.append(int(value.split(".v", 1)[1].split(".", 1)[0]))
            except (IndexError, ValueError):
                continue
        version_number = max(version_numbers, default=0) + 1
        version_id = f"{draft.industry_id}.v{version_number}.{version_hash}"
        version_path = self.root / "playbooks" / draft.industry_id / "versions" / f"{version_id}.json"
        if version_path.exists():
            existing = json.loads(version_path.read_text(encoding="utf-8-sig"))
            if existing.get("playbook", {}).get("industry_id") != draft.draft_payload.get("industry_id"):
                raise PublishError("immutable version path collision")
            return existing
        payload = {
            "version_id": version_id,
            "version_hash": version_hash,
            "industry_id": draft.industry_id,
            "input_industry_name": draft.input_industry_name,
            "published_at": IndustryPlaybookDraft.now(),
            "available_at": IndustryPlaybookDraft.now(),
            "source_draft_id": draft.draft_id or f"draft_{version_hash}",
            "model": draft.model,
            "prompt_version": draft.prompt_version,
            "confirmation": dict(confirmation),
            "playbook": draft.draft_payload,
        }
        atomic_write_json(version_path, payload)
        append_jsonl(self.ledger_path, payload)
        return payload
