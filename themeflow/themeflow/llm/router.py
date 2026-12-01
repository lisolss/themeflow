from __future__ import annotations

from collections.abc import Callable
from typing import Any


class LLMRouter:
    def __init__(
        self,
        task_routes: dict[str, str],
        providers: dict[str, Callable[[str], Any]],
        fallback_provider: str | None = None,
        max_retries: int = 3,
    ):
        self.task_routes = task_routes
        self.providers = providers
        self.fallback_provider = fallback_provider
        self.max_retries = max(1, max_retries)

    def call(self, task: str, prompt: str) -> Any:
        provider_name = self.task_routes.get(task)
        if not provider_name:
            raise KeyError(f"No provider route configured for task: {task}")
        provider = self.providers.get(provider_name)
        if not provider:
            raise KeyError(f"Provider not registered: {provider_name}")
        last_error: Exception | None = None
        for _ in range(self.max_retries):
            try:
                return provider(prompt)
            except Exception as error:
                last_error = error
        fallback = self.providers.get(self.fallback_provider) if self.fallback_provider else None
        if fallback and self.fallback_provider != provider_name:
            return fallback(prompt)
        raise last_error or RuntimeError("LLM provider returned no result")
