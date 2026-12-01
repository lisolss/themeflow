from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


@dataclass(slots=True)
class MarketAsset:
    asset_id: str
    code: str
    name: str
    asset_type: str
    exchange: str
    industry: str = ""
    concepts: list[str] = field(default_factory=list)
    style_tags: list[str] = field(default_factory=list)
    is_active: bool = True
    listing_date: str = ""
    risk_flags: list[str] = field(default_factory=list)


class MarketUniverse:
    def __init__(self, assets: Iterable[MarketAsset] = ()) -> None:
        self._assets_by_code: dict[str, MarketAsset] = {}
        for asset in assets:
            self._assets_by_code[asset.code] = asset

    @classmethod
    def from_market_root(cls, market_root: Path | str) -> "MarketUniverse":
        root = Path(market_root)
        memberships = _read_sector_memberships(root / "classified" / "big_table.csv")
        assets: dict[str, MarketAsset] = {}
        stock_list = root / "stock_list_tdx.cvs"
        if stock_list.exists():
            for row in _read_csv_rows(stock_list):
                code = _normalize_code(row.get("code") or row.get("symbol") or row.get("证券代码"))
                if not code:
                    continue
                name = _clean(row.get("name") or row.get("证券名称") or code)
                exchange = _normalize_exchange(row.get("sse") or row.get("exchange") or "", code)
                asset = _make_asset(
                    code=code,
                    name=name or code,
                    exchange=exchange,
                    industry=memberships["industries"].get(code, ""),
                    concepts=memberships["concepts"].get(code, []),
                    listing_date=_clean(row.get("listing_date") or row.get("list_date") or ""),
                )
                assets[code] = asset
        for code in sorted(memberships["codes"]):
            if code in assets:
                continue
            exchange = _normalize_exchange("", code)
            assets[code] = _make_asset(
                code=code,
                name=code,
                exchange=exchange,
                industry=memberships["industries"].get(code, ""),
                concepts=memberships["concepts"].get(code, []),
            )
        return cls(assets.values())

    def get(self, code: str) -> MarketAsset | None:
        return self._assets_by_code.get(_normalize_code(code))

    def assets(self) -> list[MarketAsset]:
        return [self._assets_by_code[code] for code in sorted(self._assets_by_code)]

    def codes(self, asset_type: str | None = None, active_only: bool = True) -> list[str]:
        result: list[str] = []
        for asset in self.assets():
            if asset_type and asset.asset_type != asset_type:
                continue
            if active_only and not asset.is_active:
                continue
            result.append(asset.code)
        return result

    def by_concept(self, concept: str) -> list[MarketAsset]:
        return [asset for asset in self.assets() if concept in asset.concepts]

    def by_industry(self, industry: str) -> list[MarketAsset]:
        return [asset for asset in self.assets() if asset.industry == industry]


def _read_sector_memberships(path: Path) -> dict[str, object]:
    concepts: dict[str, list[str]] = defaultdict(list)
    industries: dict[str, str] = {}
    codes: set[str] = set()
    if not path.exists():
        return {"concepts": concepts, "industries": industries, "codes": codes}
    for row in _read_csv_rows(path):
        code = _normalize_code(row.get("code") or row.get("证券代码"))
        name = _clean(row.get("c_name") or row.get("name") or row.get("板块名称"))
        typ = _clean(row.get("type") or row.get("类别"))
        if not code or not name:
            continue
        codes.add(code)
        if typ == "industry":
            industries[code] = name
        elif typ == "concept":
            if name not in concepts[code]:
                concepts[code].append(name)
    return {"concepts": concepts, "industries": industries, "codes": codes}


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            with path.open("r", encoding=encoding, newline="") as fh:
                return [dict(row) for row in csv.DictReader(fh)]
        except UnicodeDecodeError:
            continue
    return []


def _make_asset(code: str, name: str, exchange: str, industry: str = "", concepts: list[str] | None = None, listing_date: str = "") -> MarketAsset:
    asset_type = _infer_asset_type(code, name)
    style_tags = _style_tags(code, name, asset_type)
    risk_flags = _risk_flags(code, name, asset_type)
    return MarketAsset(
        asset_id=f"{exchange}:{code}" if exchange else code,
        code=code,
        name=name,
        asset_type=asset_type,
        exchange=exchange,
        industry=industry,
        concepts=list(concepts or []),
        style_tags=style_tags,
        is_active="delisting" not in risk_flags,
        listing_date=listing_date,
        risk_flags=risk_flags,
    )


def _normalize_code(value: object) -> str:
    raw = _clean(value)
    if not raw:
        return ""
    raw = raw.split(".")[0]
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        return ""
    if len(digits) < 6:
        return digits.zfill(6)
    return digits[:6]


def _clean(value: object) -> str:
    return str(value or "").strip()


def _normalize_exchange(value: object, code: str) -> str:
    marker = _clean(value).lower()
    if marker in {"sh", "sse", "sha"}:
        return "SSE"
    if marker in {"sz", "szse", "sza"}:
        return "SZSE"
    if marker in {"bj", "bse"}:
        return "BSE"
    if code.startswith(("5", "6", "9")):
        return "SSE"
    if code.startswith(("0", "1", "2", "3")):
        return "SZSE"
    if code.startswith(("4", "8")):
        return "BSE"
    return ""


def _infer_asset_type(code: str, name: str) -> str:
    upper_name = name.upper()
    if code.startswith(("200", "900")) or "B股" in name or upper_name.endswith("B"):
        return "b_share"
    if "ETF" in upper_name or code.startswith(("15", "16", "50", "51", "52", "56", "58")):
        return "etf"
    if code.startswith(("39", "88")) or "指数" in name or "综指" in name:
        return "index"
    if code.startswith(("0", "3", "6", "4", "8", "9")):
        return "stock"
    return "unknown"


def _style_tags(code: str, name: str, asset_type: str) -> list[str]:
    tags: list[str] = []
    if asset_type == "etf":
        tags.append("etf")
    if asset_type == "index":
        tags.append("index")
    if asset_type == "b_share":
        tags.append("b_share")
    if code.startswith(("300", "301")):
        tags.append("chinext")
    elif code.startswith(("688", "689")):
        tags.append("star_market")
    elif code.startswith(("4", "8")):
        tags.append("bse")
    elif asset_type == "stock":
        tags.append("main_board")
    if "ST" in name.upper():
        tags.append("risk_warning")
    return _unique(tags)


def _risk_flags(code: str, name: str, asset_type: str) -> list[str]:
    flags: list[str] = []
    upper_name = name.upper()
    if "ST" in upper_name:
        flags.append("special_treatment")
    if "退" in name or "DELIST" in upper_name:
        flags.append("delisting")
    if asset_type == "b_share":
        flags.append("non_a_share")
    return _unique(flags)


def _unique(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result
