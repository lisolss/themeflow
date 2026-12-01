from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from themeflow.llm.providers.gemini import GeminiProvider
from themeflow.llm.providers.openai_compatible import OpenAICompatibleProvider
from themeflow.llm.router import LLMRouter


DEFAULT_SYSTEM_PROMPT = (
    "You are ThemeFlow's analysis assistant. Extract, explain, and challenge market logic. "
    "You cannot independently trigger trading state changes."
)


def load_llm_router(config_path: Path | str, env: dict[str, str] | None = None) -> LLMRouter:
    source = Path(config_path)
    config = json.loads(source.read_text(encoding="utf-8-sig"))
    env_values, _, _, _ = _merged_llm_env(source, config, env)
    providers = {
        name: _provider_callable(name, spec, env_values)
        for name, spec in (config.get("providers") or {}).items()
    }
    return LLMRouter(
        dict(config.get("tasks") or {}),
        providers,
        fallback_provider=str(config.get("fallback_provider") or "deepseek"),
        max_retries=int(config.get("max_retries") or 3),
    )


def _provider_callable(name: str, spec: dict[str, Any], env_values: dict[str, str]):
    provider_type = spec.get("type")
    if provider_type == "openai_compatible":
        base_url = env_values.get(str(spec.get("base_url_env") or ""), "")
        api_key = env_values.get(str(spec.get("api_key_env") or ""), "")
        provider = OpenAICompatibleProvider(
            base_url=base_url or "https://dry-run.invalid/v1",
            api_key=api_key,
            model_id=str(spec.get("model_id") or name),
            dry_run=not (base_url and api_key),
            extra=dict(spec.get("extra") or {}),
        )
        return lambda prompt, provider=provider: provider.chat(DEFAULT_SYSTEM_PROMPT, prompt)
    if provider_type == "gemini":
        api_key = env_values.get(str(spec.get("api_key_env") or ""), "")
        provider = GeminiProvider(
            api_key=api_key,
            model_id=str(spec.get("model_id") or name),
            dry_run=not api_key,
            extra=dict(spec.get("extra") or {}),
        )
        return lambda prompt, provider=provider: provider.generate(DEFAULT_SYSTEM_PROMPT, prompt)
    raise ValueError(f"Unsupported provider type for {name}: {provider_type}")


def summarize_llm_config(config_path: Path | str, env: dict[str, str] | None = None, llm_can_trigger_state: bool = False) -> dict[str, Any]:
    source = Path(config_path)
    if not source.exists():
        return {
            "exists": False,
            "config_path": str(source),
            "status": "missing",
            "providers": [],
            "tasks": [],
            "task_routes": {},
            "secrets_path": str(default_llm_secrets_path(source)),
            "secrets_exists": False,
            "llm_can_trigger_state": False,
        }
    config = json.loads(source.read_text(encoding="utf-8-sig"))
    env_values, env_sources, secrets_path, secrets_exists = _merged_llm_env(source, config, env)
    task_routes = dict(config.get("tasks") or {})
    tasks_by_provider: dict[str, list[str]] = {}
    for task, provider_name in task_routes.items():
        tasks_by_provider.setdefault(str(provider_name), []).append(str(task))
    providers = [
        _provider_status(name, spec, env_values, env_sources, sorted(tasks_by_provider.get(name, [])))
        for name, spec in sorted((config.get("providers") or {}).items())
    ]
    configured = sum(1 for item in providers if item["status"] == "configured")
    aggregate = "configured" if providers and configured == len(providers) else ("partial" if configured else "dry_run")
    return {
        "exists": True,
        "config_path": str(source),
        "status": aggregate,
        "features": dict(config.get("features") or {}),
        "providers": providers,
        "tasks": [{"task": task, "provider": provider} for task, provider in sorted(task_routes.items())],
        "task_routes": task_routes,
        "secrets_path": str(secrets_path),
        "secrets_exists": secrets_exists,
        "llm_can_trigger_state": bool(llm_can_trigger_state),
    }


def _provider_status(name: str, spec: dict[str, Any], env: dict[str, str], sources: dict[str, str], tasks: list[str]) -> dict[str, Any]:
    provider_type = str(spec.get("type") or "")
    base_url_env = str(spec.get("base_url_env") or "")
    api_key_env = str(spec.get("api_key_env") or "")
    base_url_configured = bool(env.get(base_url_env)) if base_url_env else True
    api_key_configured = bool(env.get(api_key_env)) if api_key_env else False
    if provider_type == "gemini":
        configured = api_key_configured
        base_url_configured = True
    else:
        configured = base_url_configured and api_key_configured
    missing: list[str] = []
    if provider_type != "gemini" and not base_url_configured:
        missing.append(base_url_env or "base_url_env")
    if not api_key_configured:
        missing.append(api_key_env or "api_key_env")
    return {
        "name": name,
        "type": provider_type,
        "model_id": str(spec.get("model_id") or name),
        "status": "configured" if configured else "dry_run",
        "base_url_env": base_url_env,
        "api_key_env": api_key_env,
        "base_url_configured": base_url_configured,
        "api_key_configured": api_key_configured,
        "base_url_source": sources.get(base_url_env, "missing") if base_url_env else "not_required",
        "api_key_source": sources.get(api_key_env, "missing") if api_key_env else "missing",
        "missing": missing,
        "tasks": tasks,
        "extra": dict(spec.get("extra") or {}),
        "non_triggering": True,
    }


def default_llm_secrets_path(config_path: Path | str) -> Path:
    return Path(config_path).parent / "llm_secrets.local.json"


def llm_secrets_path(config_path: Path | str, config: dict[str, Any] | None = None) -> Path:
    payload = config or {}
    explicit = str(payload.get("llm_secrets_path") or payload.get("secrets_path") or "").strip()
    if explicit:
        path = Path(explicit)
        return path if path.is_absolute() else Path(config_path).parent / path
    return default_llm_secrets_path(config_path)


def _merged_llm_env(
    config_path: Path,
    config: dict[str, Any],
    env: dict[str, str] | None,
) -> tuple[dict[str, str], dict[str, str], Path, bool]:
    base = {str(key): str(value) for key, value in (dict(os.environ) if env is None else dict(env)).items() if str(value)}
    sources = {key: "environment" for key in base}
    secrets_path = llm_secrets_path(config_path, config)
    secrets = _read_llm_secrets(secrets_path)
    for key, value in secrets.items():
        if not value or base.get(key):
            continue
        base[key] = value
        sources[key] = "local_secret"
    return base, sources, secrets_path, secrets_path.exists()


def _read_llm_secrets(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(payload, dict) and isinstance(payload.get("env"), dict):
        payload = payload["env"]
    if not isinstance(payload, dict):
        return {}
    return {str(key): str(value) for key, value in payload.items() if str(value)}
