from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import atomic_write_json
from themeflow.market.quote_pool import normalize_security_code
from themeflow.market.tdx_live import PYTDX_QUOTE_BATCH_SIZE, TdxLive


def write_capital_snapshot(
    codes: list[str],
    output_path: Path | str,
    live: Any | None = None,
    batch_size: int = PYTDX_QUOTE_BATCH_SIZE,
    max_workers: int = 1,
) -> dict[str, Any]:
    unique_codes = _unique_codes(codes)
    adapter = live or TdxLive()
    quotes: list[dict[str, Any]] = []
    batches = _batches(unique_codes, batch_size)
    workers = max(1, int(max_workers))
    if workers == 1 or len(batches) <= 1:
        for batch in batches:
            quotes.extend(adapter.realtime_quote(batch))
    else:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            for batch_quotes in executor.map(adapter.realtime_quote, batches):
                quotes.extend(batch_quotes)
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "codes": unique_codes,
        "quotes": quotes,
        "quote_config": {
            "provider": str(getattr(adapter, "provider", type(adapter).__name__)),
            "batch_size": max(1, int(batch_size)),
            "max_workers": workers,
        },
    }
    atomic_write_json(output_path, payload)
    return {
        "output": str(output_path),
        "codes_count": len(unique_codes),
        "quotes_count": len(quotes),
        "available_count": sum(1 for row in quotes if row.get("available") is True),
        "provider": str(getattr(adapter, "provider", type(adapter).__name__)),
        "batch_size": max(1, int(batch_size)),
        "batches_count": len(batches),
        "max_workers": workers,
    }


def _unique_codes(codes: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for code in codes:
        text = normalize_security_code(code)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _batches(codes: list[str], batch_size: int) -> list[list[str]]:
    size = max(1, int(batch_size))
    return [codes[index : index + size] for index in range(0, len(codes), size)]
