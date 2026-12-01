from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

# 进程级 manifest 缓存：``from_market_root`` 会扫描 ``market/d/*.csv``（约 4,900 个
# 文件、1,000 万行日期）。在单轮 evaluate 里它被调用 6 次（1 次直接 + 5 个 benchmark
# 候选），实测占 167 s / 总 243 s（约 69%）。行情目录在单次运行内是只读的，
# 因此按 (market_root, 目录签名) 缓存；目录内任一文件 mtime/size 变化即失效。
_MANIFEST_CACHE: dict[str, tuple[tuple[Any, ...], "MarketDataManifest"]] = {}
_MANIFEST_CACHE_MAX = 8
_D_DIR_SIGNATURE_LIMIT = 20000


def clear_manifest_cache() -> None:
    """清空 manifest 缓存（测试或行情全量重建后调用）。"""
    _MANIFEST_CACHE.clear()


@dataclass(slots=True)
class AssetDataQuality:
    code: str
    in_stock_list: bool = False
    in_big_table: bool = False
    has_daily_bars: bool = False
    latest_daily_date: str = ""
    valid_daily_rows: int = 0
    invalid_date_rows: int = 0
    stale: bool = False
    big_table_only: bool = False
    bar_only: bool = False
    tradable_for_evidence: bool = False


class MarketDataManifest:
    def __init__(self, assets: dict[str, AssetDataQuality], expected_latest_date: str = "", stock_list_available: bool = False) -> None:
        self._assets = assets
        self.expected_latest_date = expected_latest_date
        self.stock_list_available = stock_list_available

    @classmethod
    def from_market_root(cls, market_root: Path | str) -> "MarketDataManifest":
        root = Path(market_root)
        signature = _market_dir_signature(root)
        key = str(root.resolve()) if root.exists() else str(root)
        cached = _MANIFEST_CACHE.get(key)
        if cached is not None and cached[0] == signature:
            return cached[1]
        manifest = cls._build(market_root)
        # 上限保护：长驻进程（GUI/调度器）反复以不同 temp 目录调用时，
        # 不设上限会让缓存无界增长（每个 manifest 含数千 AssetDataQuality）。
        if len(_MANIFEST_CACHE) >= _MANIFEST_CACHE_MAX and key not in _MANIFEST_CACHE:
            _MANIFEST_CACHE.clear()
        _MANIFEST_CACHE[key] = (signature, manifest)
        return manifest

    @classmethod
    def _build(cls, market_root: Path | str) -> "MarketDataManifest":
        root = Path(market_root)
        stock_codes = _stock_codes(root / "stock_list_tdx.cvs")
        big_codes = _big_table_codes(root / "classified" / "big_table.csv")
        daily = _daily_bar_quality(root / "d")
        expected_latest = max((item["latest_daily_date"] for item in daily.values() if item["latest_daily_date"]), default="")
        all_codes = set(stock_codes) | set(big_codes) | set(daily)
        stock_list_available = (root / "stock_list_tdx.cvs").exists()
        assets: dict[str, AssetDataQuality] = {}
        for code in sorted(all_codes):
            daily_quality = daily.get(code, {})
            in_stock = code in stock_codes
            in_big = code in big_codes
            latest = str(daily_quality.get("latest_daily_date") or "")
            stale = bool(expected_latest and latest and latest < expected_latest)
            has_bars = bool(daily_quality.get("valid_daily_rows", 0))
            big_table_only = in_big and stock_list_available and not in_stock
            bar_only = code in daily and stock_list_available and not in_stock and not in_big
            tradable = has_bars and not stale and not big_table_only and (in_stock or not stock_list_available)
            assets[code] = AssetDataQuality(
                code=code,
                in_stock_list=in_stock,
                in_big_table=in_big,
                has_daily_bars=has_bars,
                latest_daily_date=latest,
                valid_daily_rows=int(daily_quality.get("valid_daily_rows") or 0),
                invalid_date_rows=int(daily_quality.get("invalid_date_rows") or 0),
                stale=stale,
                big_table_only=big_table_only,
                bar_only=bar_only,
                tradable_for_evidence=tradable,
            )
        return cls(assets, expected_latest_date=expected_latest, stock_list_available=stock_list_available)

    def asset(self, code: str) -> AssetDataQuality:
        normalized = _normalize_code(code)
        return self._assets.get(normalized, AssetDataQuality(code=normalized))

    def is_tradable_for_evidence(self, code: str) -> bool:
        return self.asset(code).tradable_for_evidence


def _stock_codes(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {_normalize_code(row.get("code") or row.get("symbol") or row.get("证券代码")) for row in _read_csv(path)} - {""}


def _big_table_codes(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {_normalize_code(row.get("code") or row.get("证券代码")) for row in _read_csv(path)} - {""}


def _daily_bar_quality(path: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return result
    for file in sorted(path.glob("*.csv")):
        valid_dates: list[str] = []
        invalid = 0
        for row in _read_csv(file):
            day = str(row.get("datetime") or "")[:10]
            if _valid_date(day):
                valid_dates.append(day)
            else:
                invalid += 1
        result[_normalize_code(file.stem)] = {
            "latest_daily_date": max(valid_dates) if valid_dates else "",
            "valid_daily_rows": len(valid_dates),
            "invalid_date_rows": invalid,
        }
    return result


def _read_csv(path: Path) -> list[dict[str, str]]:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            with path.open("r", encoding=encoding, newline="") as fh:
                return [dict(row) for row in csv.DictReader(fh)]
        except UnicodeDecodeError:
            continue
    return []


def _valid_date(value: str) -> bool:
    """``YYYY-MM-DD`` 合法性校验（比 ``strptime`` 快约 20 倍）。

    ``datetime.strptime`` 每次调用都会解析格式串并查 locale，在 1,000 万行规模下
    实测耗时 102 s（占 evaluate 总耗时 42%）。因此对规范补零日期（真实行情里
    ``datetime[:10]`` 的唯一形态）走 ``date.fromisoformat`` 快路径；非补零形态
    （如 ``"2026-1-1"``）回退 ``strptime``，与旧实现行为**完全一致**。
    """
    parsed: date | None = None
    if len(value) == 10:
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            parsed = None
    if parsed is None:
        try:
            parsed = datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            return False
    if not 1990 <= parsed.year <= 2100:
        return False
    return parsed <= (date.today() + timedelta(days=1))


def _market_dir_signature(root: Path) -> tuple[Any, ...]:
    """行情目录签名：`d/` 下文件数量 + 最新 mtime + 汇总 size。

    用于让 ``MarketDataManifest`` 进程级缓存在行情更新后自动失效。
    只 stat 不读取，4,900 次 stat 约几十毫秒。
    """
    d_dir = root / "d"
    if not d_dir.is_dir():
        return ("missing",)
    count = 0
    latest_mtime = 0
    total_size = 0
    try:
        entries = list(d_dir.iterdir())[:_D_DIR_SIGNATURE_LIMIT]
    except OSError:
        return ("unreadable",)
    for entry in entries:
        if entry.suffix.lower() != ".csv":
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        count += 1
        total_size += st.st_size
        if st.st_mtime_ns > latest_mtime:
            latest_mtime = st.st_mtime_ns
    return (count, latest_mtime, total_size)


def _normalize_code(value: object) -> str:
    raw = str(value or "").strip().split(".")[0]
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        return ""
    return digits.zfill(6)[:6] if len(digits) <= 6 else digits[:6]
