from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import append_jsonl, read_jsonl


class NotificationLedger:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._fingerprints = {str(row.get("material_change_hash")) for row in read_jsonl(self.path) if isinstance(row, dict)}

    def record_if_new(self, payload: dict[str, Any]) -> bool:
        material_payload = payload.get("material_change_payload")
        canonical_payload = material_payload if isinstance(material_payload, dict) else payload
        canonical = json.dumps(canonical_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        if fingerprint in self._fingerprints:
            return False
        row = dict(payload)
        row["material_change_hash"] = fingerprint
        row["created_at"] = datetime.now(timezone.utc).astimezone().isoformat()
        append_jsonl(self.path, row)
        self._fingerprints.add(fingerprint)
        return True
