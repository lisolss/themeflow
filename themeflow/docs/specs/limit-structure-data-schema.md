# Limit Structure Data Schema

Date: 2026-07-03

This schema is based on Phase 1 exploration of local Qeyes data. It is not a final implementation contract yet. It records what exists today, what can be derived locally, and what must remain marked as proxy or missing.

## Source Summary

Primary Qeyes project root:

- `C:\share\trade\Qeyes`

Configured market data root:

- `F:\share\trade_data\market`
- Found from `C:\share\trade\Qeyes\configure.yaml`
- Also used by `Qbase.data_path(...)`

Expected realtime limit-up alert path:

- `F:\share\trade_data\market\limit_up_alerts`
- Current status: missing

Existing usable market data:

- `F:\share\trade_data\market\d\*.csv`
- `F:\share\trade_data\market\stock_list.cvs`
- `F:\share\trade_data\market\stock_list_tdx.cvs`

Minute data:

- `F:\share\trade_data\market\t\YYYYMMDD\*.csv`
- Current observed tail only reaches `20260529`, so it is not enough for current 2026-06/2026-07 intraday open-board reconstruction.

## Existing Qeyes Alert Writer

`C:\share\trade\Qeyes\monitor_limit_up.py` writes realtime alerts through `Qbase.data_path("limit_up_alerts")`.

Base alert record fields from `_write_alert`:

```json
{
  "time": "HH:MM:SS",
  "code": "000001",
  "name": "stock name",
  "industry": "industry name",
  "concepts": ["concept"],
  "price": 0.0,
  "prev_close": 0.0,
  "duration": 0
}
```

`C:\share\trade\Qeyes\limit_up_enricher.py` can append another record with:

```json
{
  "time": "HH:MM:SS",
  "code": "000001",
  "name": "stock name",
  "industry": "industry name",
  "enriched": {
    "score": {},
    "belief_rating": "",
    "belief_confidence": 0,
    "event_count": 0,
    "in_tracking_pool": false,
    "f10": {}
  }
}
```

Current limitation: no historical JSONL files exist at the configured alert path, so these fields are only the writer contract, not observed historical data.

## Daily Bar Fields

Observed daily CSV fields:

```text
datetime, open, close, high, low, vol, amount, year, month, day, hour, minute, pre_close, grow, limited
```

Important data-quality note:

- Daily CSV files contain invalid rows and invalid dates.
- Existing `themeflow.market.qeyes_reader.QeyesReader` already filters invalid dates.
- Limit-structure readers must apply the same filtering style before deriving any signal.
- The existing `limited` column must not be trusted blindly because Qeyes `Qbase.check_limit_up` currently treats `000` and `002` prefixes as 20% limit-up candidates. ThemeFlow should derive limit status with an explicit A-share limit-ratio function.

## Proposed LimitUpStructure

```python
@dataclass(frozen=True, slots=True)
class LimitUpStructure:
    date: str
    limit_up_count: int
    limit_up_codes: list[str]
    board_height: int
    board_height_by_code: dict[str, int]
    board_distribution: dict[int, int]
    sealed_codes: list[str]
    exploded_codes: list[str]
    limit_down_codes: list[str]
    turnover_total: float
    tradable_count: int
    data_quality: str
    missing_reason: str | None
    source_path: str | None
    source_fingerprint: str | None
    as_of: str | None
    is_proxy: bool
```

Count fields should be derived from lists:

```python
exploded_count = len(exploded_codes)
sealed_count = len(sealed_codes)
limit_down_count = len(limit_down_codes)
```

## Field Mapping

| Field | Source | Quality |
| --- | --- | --- |
| `date` | Daily CSV `datetime[:10]` or alert filename | Direct |
| `limit_up_codes` | Prefer alert JSONL if present; otherwise daily high/close limit proxy | Proxy until alert history exists |
| `limit_up_count` | Length of `limit_up_codes` | Proxy until alert history exists |
| `board_height_by_code` | Consecutive daily limit-up proxy | Proxy |
| `board_distribution` | Derived from `board_height_by_code` | Proxy |
| `sealed_codes` | Daily `close >= limit_price` proxy | Proxy |
| `exploded_codes` | Daily `high >= limit_price and close < limit_price` proxy | Proxy, not true intraday open-board count |
| `limit_down_codes` | Daily low/close limit-down proxy | Proxy |
| `turnover_total` | Sum of daily `amount` across valid daily rows | Direct from daily bars |
| `tradable_count` | Valid daily-row code count for that date | Direct from daily bars |
| `data_quality` | Reader/audit decision | Direct |
| `missing_reason` | Reader/audit decision | Direct |
| `source_path` | Alert directory or daily directory | Direct |
| `source_fingerprint` | `source_path + size + mtime_ns`, aggregated when needed | Direct |
| `as_of` | Calculation timestamp | Direct |
| `is_proxy` | `true` when derived from daily bars | Direct |

## SentimentCycle

```python
@dataclass(frozen=True, slots=True)
class SentimentCycle:
    date: str
    phase: str
    score: float
    limit_up_rate: float
    explode_rate: float
    board_premium: float
    money_effect: float
    trend: str
    data_quality: str
    missing_reason: str | None
    source_fingerprint: str | None
    as_of: str | None
    is_proxy: bool
```

Allowed `data_quality` values:

- `complete`: true alert/intraday-backed data is complete enough for the target date.
- `partial`: intraday or daily-proxy data is usable for observation only.
- `insufficient`: data exists but is not enough for scoring.
- `missing`: required source is absent or unreadable.

Critical rule:

- A fail-open empty structure must not be interpreted as a true zero-limit-up day.
- Hypothesis validation and shadow backtest must exclude `missing`/`insufficient` rows by default, or report them separately.

## Tradable Universe Filter

When `stock_list_tdx.cvs` exists, the daily proxy reader must filter through `MarketUniverse` before counting market-wide structures:

- include only `asset_type == "stock"`;
- exclude B shares (`non_a_share`) and delisting assets;
- exclude index/ETF/unknown assets and daily-bar-only files not present in the stock list.

Remaining risk: some daily files can still be semantically wrong even when their six-digit code exists in the stock list. For example, low-number Shenzhen stock codes can collide with index-looking historical files in the local `d` directory. The reader filters invalid dates and non-positive/empty `pre_close`, but this source-level collision still keeps the result at `data_quality=partial`, not `complete`.

## Limit-Ratio Proxy Rule

For daily proxy derivation:

```text
688*, 300*        -> 20%
000*,001*,002*,003*,600*,601*,603*,605* -> 10%
fallback          -> 10%
```

This should be revisited for ST and other special-treatment securities if those remain in the tradable universe.

## Cache Contract

Any GUI-facing sentiment cache must include:

```json
{
  "source_path": "...",
  "size": 0,
  "mtime_ns": 0,
  "source_fingerprint": "...",
  "computed_at": "2026-07-03T15:30:00",
  "data_quality": "partial",
  "session": "intraday|post_market",
  "is_proxy": true
}
```

For multiple source files, `source_fingerprint` should be an aggregate of the relevant file fingerprints.

## Phase 1 Decision

True historical Qeyes `limit_up_alerts` data is not currently available on this machine. Phase 2 should not implement a reader that pretends alert history is complete.

Safe next options:

1. Build a proxy reader from daily bars and mark all derived structures as `is_proxy=true`, `data_quality=partial`.
2. Add or restore a Qeyes task that writes `limit_up_alerts/YYYYMMDD.jsonl` going forward.
3. If true historical intraday/open-board data is required, user help or a new data source is needed.
