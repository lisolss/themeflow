from __future__ import annotations

from typing import Any


def realtime_capital_scores(
    candidates: list[str],
    quotes: list[dict[str, Any]],
    avg_amount_by_code: dict[str, float],
    min_change_pct: float = 0.03,
    min_amount_ratio: float = 2.0,
    min_price_position: float = 0.55,
) -> list[dict[str, Any]]:
    by_code = {str(row.get("code") or ""): row for row in quotes if row.get("available", True) is not False}
    rows: list[dict[str, Any]] = []
    for code in candidates:
        quote = by_code.get(str(code))
        if not quote:
            continue
        price = _float(quote, "price", "close", "last")
        last_close = _float(quote, "last_close", "pre_close", "lastclose")
        change_pct = _float(quote, "change_pct")
        if change_pct == 0.0 and price and last_close:
            change_pct = price / last_close - 1.0
        if price <= 0 and change_pct == 0.0:
            continue
        amount = _float(quote, "amount")
        avg_amount = float(avg_amount_by_code.get(str(code)) or 0.0)
        amount_ratio = amount / avg_amount if avg_amount > 0 else 0.0
        position = _price_position(price, _float(quote, "low"), _float(quote, "high"))
        score = _bounded(change_pct / 0.10) * 0.45 + _bounded(amount_ratio / 5.0) * 0.35 + _bounded(position) * 0.20
        confirmed = bool(change_pct >= min_change_pct and amount_ratio >= min_amount_ratio and position >= min_price_position)
        rows.append({
            "code": str(code),
            "price": price,
            "change_pct": change_pct,
            "amount": amount,
            "avg_amount": avg_amount,
            "amount_ratio": amount_ratio,
            "price_position": position,
            "capital_score": round(score, 6),
            "confirmed": confirmed,
        })
    rows.sort(key=lambda item: (bool(item["confirmed"]), float(item["capital_score"]), float(item["amount"])), reverse=True)
    return rows


def _price_position(price: float, low: float, high: float) -> float:
    if price <= 0 or high <= low:
        return 0.5 if price > 0 else 0.0
    return _bounded((price - low) / (high - low))


def _float(row: dict[str, Any], *keys: str) -> float:
    for key in keys:
        try:
            value = row.get(key)
            if value not in (None, ""):
                return float(value)
        except (TypeError, ValueError):
            continue
    return 0.0


def _bounded(value: float) -> float:
    return max(0.0, min(1.0, value))
