from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import asdict, dataclass, replace
from typing import Any


@dataclass(frozen=True, slots=True)
class ParameterDefinition:
    name: str
    label_zh: str
    group: str
    default: Any
    coarse_values: tuple[Any, ...]
    fine_values: tuple[Any, ...]
    full_values: tuple[Any, ...] = ()
    min_value: float | None = None
    max_value: float | None = None
    can_apply: bool = True
    coarse_search: bool = False

    def values_for_mode(self, mode: str) -> tuple[Any, ...]:
        if mode == "full_grid":
            return self.full_values or _unique((*self.coarse_values, *self.fine_values, self.default))
        if mode in {"coarse_to_fine", "successive_halving", "walk_forward"}:
            return self.coarse_values if self.coarse_search else (self.default,)
        return self.coarse_values if self.coarse_search else (self.default,)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["coarse_values"] = list(self.coarse_values)
        payload["fine_values"] = list(self.fine_values)
        payload["full_values"] = list(self.full_values)
        return payload


class SecondWaveParameterSpace:
    def __init__(self, definitions: list[ParameterDefinition] | None = None) -> None:
        self.definitions = definitions or runtime_default_definitions()
        self._by_name = {item.name: item for item in self.definitions}

    def definition(self, name: str) -> ParameterDefinition:
        if name not in self._by_name:
            raise KeyError(name)
        return self._by_name[name]

    def defaults(self) -> dict[str, Any]:
        return {item.name: item.default for item in self.definitions}

    def groups(self) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in self.definitions:
            grouped.setdefault(item.group, []).append(item.to_dict())
        return grouped

    def grid(self, mode: str = "coarse_to_fine") -> dict[str, list[Any]]:
        return {
            item.name: list(item.values_for_mode(mode))
            for item in self.definitions
            if len(item.values_for_mode(mode)) > 1
        }

    def search_audit(self, mode: str = "coarse_to_fine") -> dict[str, Any]:
        traversed: list[dict[str, Any]] = []
        fixed: list[dict[str, Any]] = []
        for item in self.definitions:
            values = list(item.values_for_mode(mode))
            payload = {
                "name": item.name,
                "label_zh": item.label_zh,
                "group": item.group,
                "default": item.default,
                "values": values,
                "values_count": len(values),
                "coarse_search": bool(item.coarse_search),
                "can_apply": bool(item.can_apply),
            }
            if len(values) > 1:
                traversed.append(payload)
            else:
                fixed.append(payload)
        return {
            "mode": mode,
            "traversed_parameters": traversed,
            "fixed_parameters": fixed,
            "traversed_count": len(traversed),
            "fixed_count": len(fixed),
        }

    def expand(
        self,
        mode: str = "coarse_to_fine",
        base: dict[str, Any] | None = None,
        max_combinations: int = 20000,
        allow_excessive: bool = False,
    ) -> dict[str, Any]:
        defaults = {**self.defaults(), **(base or {})}
        grid = self.grid(mode)
        combinations_count = _combinations_count(grid)
        blockers: list[str] = []
        if combinations_count > max_combinations and not allow_excessive:
            blockers.append("full_grid_combination_limit_exceeded" if mode == "full_grid" else "combination_limit_exceeded")
            return {
                "mode": mode,
                "blocked": True,
                "blockers": blockers,
                "combinations_count": combinations_count,
                "max_combinations": max_combinations,
                "candidates": [],
                "parameter_groups": self.groups(),
                "parameter_search": self.search_audit(mode),
            }
        keys = sorted(grid)
        candidates: list[dict[str, Any]] = []
        if not keys:
            params = dict(defaults)
            params["params_hash"] = params_hash(params)
            candidates.append(params)
        else:
            for values in itertools.product(*(grid[key] for key in keys)):
                params = dict(defaults)
                params.update({key: value for key, value in zip(keys, values)})
                params["params_hash"] = params_hash({key: params[key] for key in sorted(params)})
                candidates.append(params)
        return {
            "mode": mode,
            "blocked": False,
            "blockers": [],
            "combinations_count": combinations_count,
            "max_combinations": max_combinations,
            "candidates": candidates,
            "parameter_groups": self.groups(),
            "parameter_search": self.search_audit(mode),
        }


def params_hash(params: dict[str, Any]) -> str:
    payload = json.dumps(params, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def default_definitions() -> list[ParameterDefinition]:
    p = ParameterDefinition
    return [
        p("dormancy_days_min", "最短沉寂天数", "dormancy_candidate", 30, (30, 45, 60), (30, 40, 50, 60), min_value=0, max_value=240, coarse_search=True),
        p("dormancy_days_max", "最长沉寂天数", "dormancy_candidate", 180, (120, 180), (120, 150, 180, 240), min_value=30, max_value=360),
        p("catalyst_count_min", "最少催化数量", "dormancy_candidate", 1, (1, 2), (1, 2, 3), min_value=0, max_value=5),
        p("event_freshness_days", "事件新鲜度天数", "dormancy_candidate", 5, (3, 5, 8), (2, 3, 5, 8, 10), min_value=1, max_value=20),
        p("old_news_repeat_penalty", "旧闻重复惩罚", "dormancy_candidate", 0.10, (0.05, 0.10, 0.15), (0.0, 0.05, 0.10, 0.15, 0.20), min_value=0, max_value=1),
        p("event_reaction_window", "事件反应窗口", "event_reaction", 3, (2, 3, 5), (1, 2, 3, 5), min_value=1, max_value=10),
        p("pre_runup_window", "前置涨幅窗口", "event_reaction", 5, (3, 5), (3, 5, 8), min_value=1, max_value=15),
        p("min_event_reaction_rs", "最小事件相对强度", "event_reaction", 0.03, (0.02, 0.03, 0.05), (0.015, 0.02, 0.03, 0.04, 0.05), min_value=-0.1, max_value=0.3, coarse_search=True),
        p("min_event_breadth", "最小事件广度", "event_reaction", 0.45, (0.35, 0.45, 0.55), (0.30, 0.35, 0.45, 0.55, 0.65), min_value=0, max_value=1, coarse_search=True),
        p("min_event_confirmed_count", "最少确认个股数", "event_reaction", 1, (1, 2), (1, 2, 3), min_value=0, max_value=10),
        p("pre_runup_max", "前置涨幅上限", "event_reaction", 0.18, (0.12, 0.18, 0.25), (0.10, 0.12, 0.18, 0.25, 0.35), min_value=0, max_value=1),
        p("chip_cooling_min", "最小筹码冷却分", "chip_cooling", 0.50, (0.45, 0.55, 0.65), (0.40, 0.45, 0.50, 0.55, 0.65, 0.75), min_value=0, max_value=1, coarse_search=True),
        p("time_cooling_weight", "时间冷却权重", "chip_cooling", 0.50, (0.4, 0.5, 0.6), (0.3, 0.4, 0.5, 0.6, 0.7), min_value=0, max_value=1),
        p("drawdown_cooling_weight", "回撤冷却权重", "chip_cooling", 0.50, (0.4, 0.5, 0.6), (0.3, 0.4, 0.5, 0.6, 0.7), min_value=0, max_value=1),
        p("leader_drawdown_min", "龙头最小回撤", "chip_cooling", -0.35, (-0.45, -0.35, -0.25), (-0.50, -0.45, -0.35, -0.25, -0.15), min_value=-1, max_value=0),
        p("leader_drawdown_max", "龙头最大回撤", "chip_cooling", -0.05, (-0.10, -0.05), (-0.15, -0.10, -0.05, 0.0), min_value=-1, max_value=0.2),
        p("effective_min", "最小历史有效分", "history_effectiveness", 0.65, (0.55, 0.65, 0.75), (0.50, 0.55, 0.60, 0.65, 0.75), min_value=0, max_value=1, coarse_search=True),
        p("historical_hit_min", "最小历史命中率", "history_effectiveness", 0.50, (0.45, 0.55, 0.65), (0.40, 0.45, 0.50, 0.55, 0.65), min_value=0, max_value=1, coarse_search=True),
        p("history_sample_min", "最小历史样本数", "history_effectiveness", 1, (1, 2, 3), (0, 1, 2, 3, 5), min_value=0, max_value=20),
        p("same_theme_weight", "同题材权重", "history_effectiveness", 0.40, (0.3, 0.4, 0.5), (0.2, 0.3, 0.4, 0.5), min_value=0, max_value=1),
        p("same_event_type_weight", "同事件类型权重", "history_effectiveness", 0.25, (0.2, 0.25, 0.3), (0.1, 0.2, 0.25, 0.3, 0.4), min_value=0, max_value=1),
        p("concept_jaccard_weight", "概念相似权重", "history_effectiveness", 0.20, (0.15, 0.2, 0.25), (0.1, 0.15, 0.2, 0.25, 0.3), min_value=0, max_value=1),
        p("attention_state_weight", "注意力状态权重", "history_effectiveness", 0.15, (0.1, 0.15, 0.2), (0.0, 0.1, 0.15, 0.2, 0.3), min_value=0, max_value=1),
        p("require_attention_release", "要求注意力释放", "attention_blocking", True, (True, False), (True, False), coarse_search=True),
        p("blocked_penalty", "阻塞惩罚", "attention_blocking", 0.25, (0.15, 0.25, 0.35), (0.10, 0.15, 0.25, 0.35, 0.45), min_value=0, max_value=1),
        p("strongest_theme_gap_min", "最强题材差距下限", "attention_blocking", 0.05, (0.0, 0.05, 0.10), (0.0, 0.03, 0.05, 0.10), min_value=0, max_value=1),
        p("theme_rank_max", "题材排名上限", "attention_blocking", 12, (12, 20, 999), (5, 8, 12, 20, 30, 999), min_value=1, max_value=999),
        p("capital_share_min", "资金占比下限", "attention_blocking", 0.03, (0.0, 0.02, 0.03), (0.0, 0.02, 0.03, 0.05, 0.08), min_value=0, max_value=1),
        p("second_wave_score_threshold", "二波确认阈值", "output_priority", 0.62, (0.55, 0.62, 0.70), (0.50, 0.55, 0.62, 0.70, 0.78), min_value=0, max_value=1, coarse_search=True),
        p("fake_rebound_threshold", "假反弹过滤阈值", "output_priority", 0.45, (0.40, 0.45, 0.50), (0.35, 0.40, 0.45, 0.50, 0.55), min_value=0, max_value=1),
        p("p0_threshold", "P0阈值", "output_priority", 0.75, (0.70, 0.75, 0.82), (0.65, 0.70, 0.75, 0.82, 0.88), min_value=0, max_value=1),
        p("p1_threshold", "P1阈值", "output_priority", 0.60, (0.55, 0.60, 0.68), (0.50, 0.55, 0.60, 0.68, 0.75), min_value=0, max_value=1),
        p("max_p0_per_day", "每日P0上限", "output_priority", 3, (2, 3, 5), (1, 2, 3, 5), min_value=1, max_value=20),
        p("max_second_wave_per_day", "每日二波上限", "output_priority", 8, (5, 8, 12), (3, 5, 8, 12, 20), min_value=1, max_value=50),
        p("leader_excess_weight", "龙头超额权重", "scoring_weights", 0.30, (0.25, 0.30, 0.35), (0.20, 0.25, 0.30, 0.35, 0.40), min_value=0, max_value=1),
        p("sector_excess_weight", "板块超额权重", "scoring_weights", 0.20, (0.15, 0.20, 0.25), (0.10, 0.15, 0.20, 0.25, 0.30), min_value=0, max_value=1),
        p("precision_weight", "精确率权重", "scoring_weights", 0.20, (0.15, 0.20, 0.25), (0.10, 0.15, 0.20, 0.25, 0.30), min_value=0, max_value=1),
        p("fake_rebound_filter_weight", "假反弹过滤权重", "scoring_weights", 0.15, (0.10, 0.15, 0.20), (0.05, 0.10, 0.15, 0.20, 0.25), min_value=0, max_value=1),
        p("missed_penalty_weight", "漏判惩罚权重", "scoring_weights", 0.08, (0.05, 0.08, 0.12), (0.0, 0.05, 0.08, 0.12, 0.16), min_value=0, max_value=1),
        p("drawdown_penalty_weight", "回撤惩罚权重", "scoring_weights", 0.07, (0.05, 0.07, 0.10), (0.0, 0.05, 0.07, 0.10, 0.15), min_value=0, max_value=1),
        p("late_signal_penalty_weight", "滞后惩罚权重", "scoring_weights", 0.04, (0.02, 0.04, 0.08), (0.0, 0.02, 0.04, 0.08, 0.12), min_value=0, max_value=1),
    ]


def _combinations_count(grid: dict[str, list[Any]]) -> int:
    total = 1
    for values in grid.values():
        total *= max(1, len(values))
    return total


def _unique(values: tuple[Any, ...]) -> tuple[Any, ...]:
    result: list[Any] = []
    for value in values:
        if value not in result:
            result.append(value)
    return tuple(result)


def runtime_default_definitions() -> list[ParameterDefinition]:
    labels = {
        "dormancy_days_min": "最短沉寂天数",
        "dormancy_days_max": "最长沉寂天数",
        "catalyst_count_min": "最少催化数量",
        "event_freshness_days": "事件新鲜度天数",
        "old_news_repeat_penalty": "旧闻重复惩罚",
        "event_reaction_window": "事件反应窗口",
        "pre_runup_window": "前置涨幅窗口",
        "min_event_reaction_rs": "最小事件相对强度",
        "min_event_breadth": "最小事件广度",
        "min_event_confirmed_count": "最少确认个股数",
        "pre_runup_max": "前置涨幅上限",
        "chip_cooling_min": "最小筹码冷却分",
        "time_cooling_weight": "时间冷却权重",
        "drawdown_cooling_weight": "回撤冷却权重",
        "leader_drawdown_min": "龙头最小回撤",
        "leader_drawdown_max": "龙头最大回撤",
        "effective_min": "最小历史有效分",
        "historical_hit_min": "最小历史命中率",
        "history_sample_min": "最小历史样本数",
        "same_theme_weight": "同题材权重",
        "same_event_type_weight": "同事件类型权重",
        "concept_jaccard_weight": "概念相似权重",
        "attention_state_weight": "注意力状态权重",
        "require_attention_release": "要求注意力释放",
        "blocked_penalty": "阻塞惩罚",
        "strongest_theme_gap_min": "最强题材差距下限",
        "theme_rank_max": "题材排名上限",
        "capital_share_min": "资金占比下限",
        "second_wave_score_threshold": "二波确认阈值",
        "fake_rebound_threshold": "假反弹过滤阈值",
        "p0_threshold": "P0阈值",
        "p1_threshold": "P1阈值",
        "max_p0_per_day": "每日P0上限",
        "max_second_wave_per_day": "每日二波上限",
        "leader_excess_weight": "龙头超额权重",
        "sector_excess_weight": "板块超额权重",
        "precision_weight": "精确率权重",
        "fake_rebound_filter_weight": "假反弹过滤权重",
        "missed_penalty_weight": "漏判惩罚权重",
        "drawdown_penalty_weight": "回撤惩罚权重",
        "late_signal_penalty_weight": "滞后惩罚权重",
    }
    coarse_names = {
        "dormancy_days_min",
        "min_event_reaction_rs",
        "min_event_breadth",
        "pre_runup_max",
        "chip_cooling_min",
        "require_attention_release",
        "theme_rank_max",
        "capital_share_min",
        "second_wave_score_threshold",
    }
    runtime_overrides = {
        "dormancy_days_min": {
            "coarse_values": (5, 10, 15, 20, 30, 45),
            "fine_values": (5, 10, 15, 20, 25, 30, 35, 45, 60),
        },
        "min_event_breadth": {
            "coarse_values": (0.20, 0.35, 0.45),
            "fine_values": (0.10, 0.20, 0.30, 0.35, 0.45, 0.55, 0.65),
        },
        "pre_runup_max": {
            "coarse_values": (0.18, 0.35),
            "fine_values": (0.10, 0.12, 0.18, 0.25, 0.35, 0.50),
        },
        "chip_cooling_min": {
            "coarse_values": (0.40, 0.50),
            "fine_values": (0.33, 0.40, 0.45, 0.50, 0.55, 0.65, 0.75),
        },
        "second_wave_score_threshold": {
            "coarse_values": (0.35, 0.40, 0.45),
            "fine_values": (0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.62, 0.70, 0.78),
        },
    }
    result: list[ParameterDefinition] = []
    for item in default_definitions():
        if item.name in runtime_overrides:
            item = replace(item, **runtime_overrides[item.name])
        result.append(replace(item, label_zh=labels.get(item.name, item.label_zh), coarse_search=item.name in coarse_names))
    return result
