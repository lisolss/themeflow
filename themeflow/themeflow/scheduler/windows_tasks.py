from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any


DEFAULT_SCHEDULER_CONFIG: dict[str, Any] = {
    "task_prefix": "ThemeFlow",
    "timezone": "Asia/Shanghai",
    "days": ["MON", "TUE", "WED", "THU", "FRI"],
    "tasks": {
        "pre_market": {
            "enabled": True,
            "label": "盘前生成",
            "times": ["08:50"],
            "script": "scripts/pre_market.ps1",
            "description": "开盘前生成盘前信号、报告和人工复核材料。",
        },
        "intraday": {
            "enabled": True,
            "label": "盘中刷新",
            "times": ["10:30", "13:30", "14:30"],
            "script": "scripts/intraday.ps1",
            "description": "交易时段自动拉取实时行情并刷新盘中资金证据。",
        },
        "post_market": {
            "enabled": True,
            "label": "盘后回灌",
            "times": ["15:40"],
            "script": "scripts/post_market.ps1",
            "description": "收盘后回灌 outcome 并生成 backtest 产物。",
        },
        "llm_pre_review": {
            "enabled": True,
            "label": "LLM 预复核",
            "times": ["09:05", "15:55"],
            "script": "scripts/llm_pre_review.ps1",
            "description": "在人工最终确认前，基于客观行情事实、可选外部新闻和正反方推理生成非触发预复核。",
        },
        "tdx_server_refresh": {
            "enabled": True,
            "label": "TDX 服务器探测",
            "times": ["08:20", "09:20", "10:20", "11:20", "12:20", "13:20", "14:20", "15:20"],
            "script": "scripts/tdx_server_refresh.ps1",
            "description": "工作日盘前全量探测、盘中每小时复检 ThemeFlow 的 TDX 活动服务器池。",
        },
        "second_wave_refresh": {
            "enabled": True,
            "label": "二波筛选物化",
            "times": ["08:30"],
            "start_time": "08:30",
            "end_time": "16:00",
            "interval_minutes": 5,
            "script": "scripts/second_wave_refresh.ps1",
            "description": "工作日 08:30-16:00 每五分钟检查并物化最新二波筛选快照。",
        },
        "telegram_fetch": {
            "enabled": True,
            "label": "Telegram 增量采集",
            "times": ["00:00"],
            "days": ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"],
            "start_time": "00:00",
            "end_time": "23:30",
            "interval_minutes": 30,
            "interval_trigger": True,
            "script": "scripts/telegram_fetch.ps1",
            "description": "独立每30分钟增量抓取 Telegram，并写入项目自己的消息目录。",
            "optional": True,
        },
    },
}

TASK_NAMES = {
    "pre_market": "PreMarket",
    "intraday": "Intraday",
    "post_market": "PostMarket",
    "llm_pre_review": "LLMPreReview",
    "second_wave_refresh": "SecondWaveRefresh",
    "tdx_server_refresh": "TdxServerRefresh",
    "telegram_fetch": "TelegramFetch",
}


def load_scheduler_config(project_root: Path | str) -> dict[str, Any]:
    root = Path(project_root)
    config = deepcopy(DEFAULT_SCHEDULER_CONFIG)
    config_path = root / "configs" / "scheduler.json"
    if config_path.exists():
        try:
            user_config = json.loads(config_path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            user_config = {}
        if isinstance(user_config, dict):
            config = _deep_merge(config, user_config)
    config["config_path"] = str(config_path)
    return config


def scheduled_task_specs(project_root: Path | str, config: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    root = Path(project_root)
    payload = config or load_scheduler_config(root)
    prefix = str(payload.get("task_prefix") or "ThemeFlow")
    days = list(payload.get("days") or DEFAULT_SCHEDULER_CONFIG["days"])
    task_config = payload.get("tasks") if isinstance(payload.get("tasks"), dict) else {}
    specs: list[dict[str, Any]] = []
    for key in DEFAULT_SCHEDULER_CONFIG["tasks"]:
        item = task_config.get(key) if isinstance(task_config.get(key), dict) else {}
        default_item = DEFAULT_SCHEDULER_CONFIG["tasks"][key]
        script = Path(str(item.get("script") or default_item["script"]))
        if not script.is_absolute():
            script = root / script
        task_days = item.get("days") or default_item.get("days") or days
        specs.append({
            "key": key,
            "name": f"{prefix}-{TASK_NAMES[key]}",
            "label": str(item.get("label") or default_item["label"]),
            "enabled": bool(item.get("enabled", default_item["enabled"])),
            "times": [str(value) for value in (item.get("times") or default_item["times"])],
            "days": [str(value) for value in task_days],
            "script": str(script),
            "description": str(item.get("description") or default_item["description"]),
            "start_time": str(item.get("start_time") or default_item.get("start_time") or ""),
            "end_time": str(item.get("end_time") or default_item.get("end_time") or ""),
            "interval_minutes": int(item.get("interval_minutes") or default_item.get("interval_minutes") or 0),
            "optional": bool(item.get("optional", default_item.get("optional", False))),
        })
    return specs


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result
