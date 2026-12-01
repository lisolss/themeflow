from __future__ import annotations

from datetime import datetime, timezone

from themeflow.schemas import Thesis


def build_thesis(storyline: dict) -> Thesis:
    theme_id = str(storyline.get("storyline_id") or storyline.get("theme_id") or "")
    name = str(storyline.get("name") or theme_id)
    keywords = {str(item).lower() for item in storyline.get("keywords") or []}
    concepts = [str(item) for item in storyline.get("concepts") or []]
    industries = [str(item) for item in storyline.get("industries") or []]
    logic = _logic_chain(name, keywords)
    beneficiaries = concepts + industries
    return Thesis(
        thesis_id=f"thesis_{theme_id}",
        theme_id=theme_id,
        logic_chain=logic,
        key_assumptions=_assumptions(keywords),
        beneficiary_chain=beneficiaries[:12],
        risk_chain=_risk_chain(keywords),
        invalid_conditions=_invalid_conditions(keywords),
        expected_transmission_lag=_lag_days(keywords),
        historical_analogues=[],
        last_verified_at=datetime.now(timezone.utc),
    )


def _logic_chain(name: str, keywords: set[str]) -> str:
    if keywords & {"涨价", "提价", "调价", "price_up"}:
        return f"{name}: 价格上涨 -> 产业利润或补库存预期改善 -> 资金选择受益链 leader -> 扩散后形成可交易波段"
    if keywords & {"订单", "order", "demand", "需求"}:
        return f"{name}: 订单/需求扩张 -> 收入预期上修 -> leader 相对强度确认 -> 题材扩散"
    if keywords & {"ai", "人工智能", "机器人", "robotics"}:
        return f"{name}: 技术叙事强化 -> 应用/硬件链条重估 -> 资金确认后进入趋势跟踪"
    return f"{name}: 催化出现 -> 行业/概念映射 -> 等待资金确认 -> 按生命周期状态交易"


def _assumptions(keywords: set[str]) -> list[str]:
    assumptions = ["催化不是孤立旧闻", "题材股池能被市场资金识别", "leader_pool 相对大盘保持强势"]
    if keywords & {"涨价", "提价", "price_up"}:
        assumptions.append("涨价能传导到利润或订单预期")
    if keywords & {"订单", "order", "demand", "需求"}:
        assumptions.append("订单或需求不是一次性扰动")
    return assumptions


def _risk_chain(keywords: set[str]) -> list[str]:
    risks = ["更强主线卡位", "leader 放量滞涨", "题材扩散率下降"]
    if keywords & {"涨价", "提价", "price_up"}:
        risks.append("涨价被下游抵消或无法兑现")
    return risks


def _invalid_conditions(keywords: set[str]) -> list[str]:
    invalid = ["leader_pool 跑输大盘", "板块等权收益转弱", "新增催化不再产生正反馈"]
    if keywords & {"涨价", "提价", "price_up"}:
        invalid.append("价格上涨逻辑被证伪")
    return invalid


def _lag_days(keywords: set[str]) -> int:
    if keywords & {"涨价", "提价", "price_up"}:
        return 3
    if keywords & {"订单", "order", "demand", "需求"}:
        return 5
    return 2
