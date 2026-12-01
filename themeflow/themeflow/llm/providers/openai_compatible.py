from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class OpenAICompatibleProvider:
    base_url: str
    api_key: str
    model_id: str
    dry_run: bool = False
    timeout: int = 120
    extra: dict[str, Any] = field(default_factory=dict)

    def chat(self, system: str, user: str) -> dict[str, Any]:
        if self.dry_run:
            return {"dry_run": True, "model": self.model_id, "system": system, "user": user, "extra": self.extra}
        payload_dict = {
            "model": self.model_id,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        payload_dict.update(self.extra)
        # DeepSeek 推理模型：reasoning_content 会先消耗 max_completion_tokens，
        # 上限过低会返回空 content。未显式配置时给足余量。
        payload_dict.setdefault("max_completion_tokens", 8000)
        payload = json.dumps(payload_dict).encode("utf-8")
        req = urllib.request.Request(
            self.base_url.rstrip("/") + "/chat/completions",
            data=payload,
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 - user configured endpoint
            data = json.loads(resp.read().decode("utf-8"))
        return _normalize_choice(data)


class CompletionTruncatedError(RuntimeError):
    """推理 token 耗尽、content 为空（finish_reason=length）。"""


def _normalize_choice(data: dict[str, Any]) -> dict[str, Any]:
    """校验返回体。

    DeepSeek 推理模型在 max_completion_tokens 被 reasoning_content 耗尽时
    finish_reason=length 且 content 为空。reasoning_content 是模型内部思考，
    不是答案，绝不能当正文回填；这里直接抛错，让上层重试。
    """
    choices = data.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        choice = choices[0]
        message = choice.get("message")
        if isinstance(message, dict):
            if not str(message.get("content") or "").strip():
                if choice.get("finish_reason") == "length":
                    raise CompletionTruncatedError(
                        "推理 token 耗尽导致 content 为空；请提高 max_completion_tokens"
                    )
    return data
