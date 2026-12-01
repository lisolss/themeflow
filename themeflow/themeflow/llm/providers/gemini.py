from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class GeminiProvider:
    api_key: str
    model_id: str
    dry_run: bool = False
    timeout: int = 120
    extra: dict[str, Any] = field(default_factory=dict)

    def generate(self, system: str, user: str) -> dict[str, Any]:
        if self.dry_run:
            return {"dry_run": True, "provider_type": "gemini", "model": self.model_id, "system": system, "user": user, "extra": self.extra}
        payload = json.dumps({
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            **self.extra,
        }).encode("utf-8")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_id}:generateContent?key={self.api_key}"
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 - user configured API key
            return json.loads(resp.read().decode("utf-8"))
