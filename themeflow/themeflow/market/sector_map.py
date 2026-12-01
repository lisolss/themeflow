from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path


class SectorMap:
    def __init__(self) -> None:
        self._concepts_by_code: dict[str, list[str]] = defaultdict(list)
        self._industry_by_code: dict[str, str] = {}
        self._codes_by_name: dict[str, list[str]] = defaultdict(list)
        self._name_type: dict[str, str] = {}
        self._names_cache: list[str] | None = None
        self._match_entries_cache: list[tuple[str, str, str, list[str]]] | None = None

    @classmethod
    def from_market_root(cls, market_root: Path | str) -> "SectorMap":
        instance = cls()
        path = Path(market_root) / "classified" / "big_table.csv"
        if not path.exists():
            return instance
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                name = (row.get("c_name") or "").strip()
                code = (row.get("code") or "").strip()
                typ = (row.get("type") or "").strip()
                if not name or not code:
                    continue
                instance._codes_by_name[name].append(code)
                if typ == "concept":
                    instance._concepts_by_code[code].append(name)
                    instance._name_type[name] = "concept"
                elif typ == "industry":
                    instance._industry_by_code[code] = name
                    instance._name_type[name] = "industry"
        for codes in instance._codes_by_name.values():
            codes.sort()
        return instance

    def concepts_of(self, code: str) -> list[str]:
        return list(self._concepts_by_code.get(code, []))

    def industry_of(self, code: str) -> str | None:
        return self._industry_by_code.get(code)

    def codes_for(self, name: str) -> list[str]:
        return list(self._codes_by_name.get(name, []))

    def names(self) -> list[str]:
        if self._names_cache is None:
            self._names_cache = sorted(self._codes_by_name)
        return list(self._names_cache)

    def type_of_name(self, name: str) -> str:
        return self._name_type.get(name, "")

    def match_entries(self) -> list[tuple[str, str, str, list[str]]]:
        if self._match_entries_cache is None:
            self._match_entries_cache = [
                (name.lower(), name, self.type_of_name(name), self.codes_for(name))
                for name in self.names()
            ]
        return list(self._match_entries_cache)
