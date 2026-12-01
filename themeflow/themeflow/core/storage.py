from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from themeflow.core.archive import read_jsonl


class SQLiteStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(self.path)

    def initialize(self) -> None:
        schemas = {
            "themes": "theme_id TEXT PRIMARY KEY, name TEXT NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL",
            "evidence": "evidence_id TEXT PRIMARY KEY, theme_id TEXT NOT NULL, evidence_type TEXT NOT NULL, payload TEXT NOT NULL",
            "signals": "signal_id TEXT PRIMARY KEY, theme_id TEXT NOT NULL, signal_type TEXT NOT NULL, payload TEXT NOT NULL",
            "human_decisions": "decision_id TEXT PRIMARY KEY, theme_id TEXT NOT NULL, action TEXT NOT NULL, payload TEXT NOT NULL",
            "outcomes": "outcome_id TEXT PRIMARY KEY, signal_id TEXT NOT NULL, theme_id TEXT NOT NULL, payload TEXT NOT NULL",
        }
        conn = self.connect()
        try:
            for name, columns in schemas.items():
                conn.execute(f"CREATE TABLE IF NOT EXISTS {name} ({columns})")
            conn.commit()
        finally:
            conn.close()

    def table_names(self) -> set[str]:
        conn = self.connect()
        try:
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            return {row[0] for row in rows}
        finally:
            conn.close()

    def sync_from_reports(self, project_root: Path | str, reports_root: Path | str | None = None) -> dict[str, int]:
        root = Path(project_root)
        reports = Path(reports_root) if reports_root else root / "reports"
        self.initialize()
        counts = {"themes": 0, "evidence": 0, "signals": 0, "human_decisions": 0, "outcomes": 0}
        seen: dict[str, set[str]] = {key: set() for key in counts}
        conn = self.connect()
        try:
            for path in sorted(reports.glob("**/signals.jsonl")):
                for row in _rows(path):
                    signal_id = str(row.get("signal_id") or "").strip() or _stable_id("signal", row, path)
                    theme_id = str(row.get("theme_id") or "").strip() or _stable_id("theme", row, path)
                    signal_type = str(row.get("signal_type") or row.get("priority") or "").strip()
                    payload = {**row, "signal_id": signal_id, "theme_id": theme_id, "_source_path": str(path)}
                    _upsert(
                        conn,
                        "signals",
                        ("signal_id", "theme_id", "signal_type", "payload"),
                        (signal_id, theme_id, signal_type, _json(payload)),
                    )
                    _count_once(counts, seen, "signals", signal_id)

                    theme_name = str(row.get("theme_name") or row.get("display_name") or theme_id)
                    state = str(row.get("to_state") or row.get("state") or row.get("from_state") or "unknown")
                    _upsert(conn, "themes", ("theme_id", "name", "state", "payload"), (theme_id, theme_name, state, _json(payload)))
                    _count_once(counts, seen, "themes", theme_id)

                    for evidence in row.get("evidence_details") or []:
                        if not isinstance(evidence, dict):
                            continue
                        evidence_id = str(evidence.get("evidence_id") or "").strip() or _stable_id("evidence", evidence, path)
                        evidence_type = str(evidence.get("evidence_type") or "")
                        evidence_payload = {**evidence, "theme_id": theme_id, "signal_id": signal_id, "_source_path": str(path)}
                        _upsert(
                            conn,
                            "evidence",
                            ("evidence_id", "theme_id", "evidence_type", "payload"),
                            (evidence_id, theme_id, evidence_type, _json(evidence_payload)),
                        )
                        _count_once(counts, seen, "evidence", evidence_id)

            for path in sorted(reports.glob("**/outcomes_*.jsonl")):
                for row in _rows(path):
                    signal_id = str(row.get("signal_id") or "")
                    theme_id = str(row.get("theme_id") or "")
                    outcome_id = str(row.get("outcome_id") or "").strip() or _stable_id("outcome", row, path)
                    payload = {**row, "outcome_id": outcome_id, "_source_path": str(path)}
                    _upsert(
                        conn,
                        "outcomes",
                        ("outcome_id", "signal_id", "theme_id", "payload"),
                        (outcome_id, signal_id, theme_id, _json(payload)),
                    )
                    _count_once(counts, seen, "outcomes", outcome_id)

            for path in sorted(reports.glob("**/human_decisions.jsonl")):
                for row in _rows(path):
                    theme_id = str(row.get("theme_id") or "")
                    decision_id = str(row.get("decision_id") or "").strip() or _stable_id("decision", row, path)
                    action = str(row.get("action") or "")
                    payload = {**row, "decision_id": decision_id, "_source_path": str(path)}
                    _upsert(
                        conn,
                        "human_decisions",
                        ("decision_id", "theme_id", "action", "payload"),
                        (decision_id, theme_id, action, _json(payload)),
                    )
                    _count_once(counts, seen, "human_decisions", decision_id)
            conn.commit()
        finally:
            conn.close()
        return counts


def _rows(path: Path) -> list[dict]:
    return [row for row in read_jsonl(path) if isinstance(row, dict)]


def _json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _stable_id(prefix: str, row: dict, path: Path) -> str:
    raw = str(path) + "|" + _json(row)
    return prefix + "_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _upsert(conn: sqlite3.Connection, table: str, columns: tuple[str, ...], values: tuple) -> None:
    placeholders = ",".join("?" for _ in columns)
    names = ",".join(columns)
    conn.execute(f"INSERT OR REPLACE INTO {table} ({names}) VALUES ({placeholders})", values)


def _count_once(counts: dict[str, int], seen: dict[str, set[str]], table: str, key: str) -> None:
    if key in seen[table]:
        return
    seen[table].add(key)
    counts[table] += 1
