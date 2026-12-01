import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import themeflow.core.archive as archive
from themeflow.core.archive import append_jsonl, atomic_write_json, read_jsonl
from themeflow.core.config import ThemeFlowConfig
from themeflow.core.storage import SQLiteStore
from themeflow.cli import main


class CoreTests(unittest.TestCase):
    def test_config_defaults_to_themeflow_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ThemeFlowConfig.default(Path(tmp))
            self.assertEqual(cfg.project_root, Path(tmp))
            self.assertEqual(cfg.reports_root, Path(tmp) / "reports")
            self.assertEqual(cfg.market_root, Path(r"F:\share\trade_data\market"))

    def test_archive_writes_json_and_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "snapshot.json"
            atomic_write_json(path, {"a": 1})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"a": 1})
            log = Path(tmp) / "events.jsonl"
            append_jsonl(log, {"x": 1})
            append_jsonl(log, {"x": 2})
            self.assertEqual([r["x"] for r in read_jsonl(log)], [1, 2])

    def test_atomic_write_jsonl_replaces_complete_file(self):
        writer = getattr(archive, "atomic_write_jsonl", None)
        self.assertIsNotNone(writer, "atomic_write_jsonl must exist")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signals.jsonl"
            path.write_text('{"old":true}\n', encoding="utf-8")

            writer(path, [{"signal_id": "s1"}, {"signal_id": "s2"}])

            self.assertEqual([{"signal_id": "s1"}, {"signal_id": "s2"}], read_jsonl(path))
            self.assertFalse(path.with_name(path.name + ".tmp").exists())

    def test_atomic_write_jsonl_keeps_original_when_replace_fails(self):
        writer = getattr(archive, "atomic_write_jsonl", None)
        self.assertIsNotNone(writer, "atomic_write_jsonl must exist")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signals.jsonl"
            path.write_text('{"old":true}\n', encoding="utf-8")

            with patch("themeflow.core.archive.os.replace", side_effect=OSError("replace failed")):
                with self.assertRaisesRegex(OSError, "replace failed"):
                    writer(path, [{"signal_id": "new"}])

            self.assertEqual([{"old": True}], read_jsonl(path))
            self.assertFalse(path.with_name(path.name + ".tmp").exists())

    def test_storage_initializes_core_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SQLiteStore(Path(tmp) / "themeflow.db")
            store.initialize()
            tables = store.table_names()
            self.assertIn("themes", tables)
            self.assertIn("evidence", tables)
            self.assertIn("signals", tables)

    def test_storage_syncs_reports_into_queryable_sqlite_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            daily = reports / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            signal = {
                "signal_id": "s1",
                "theme_id": "theme_mlcc",
                "theme_name": "MLCC",
                "signal_type": "BUY",
                "to_state": "ignition",
                "evidence_details": [
                    {
                        "evidence_id": "ev1",
                        "evidence_type": "news",
                        "claim": "price increase",
                        "value": {"events": [{"title": "MLCC price hike"}]},
                    }
                ],
            }
            (daily / "signals.jsonl").write_text(json.dumps(signal) + "\n", encoding="utf-8")
            (daily / "outcomes_T1.jsonl").write_text(
                json.dumps({"signal_id": "s1", "theme_id": "theme_mlcc", "hit": True}) + "\n",
                encoding="utf-8",
            )
            (reports / "daily" / "human_decisions.jsonl").write_text(
                json.dumps({"decision_id": "d1", "theme_id": "theme_mlcc", "signal_id": "s1", "action": "approve_signal"}) + "\n",
                encoding="utf-8",
            )

            store = SQLiteStore(root / "data" / "themeflow.db")
            summary = store.sync_from_reports(root)

            self.assertEqual(1, summary["signals"])
            self.assertEqual(1, summary["themes"])
            self.assertEqual(1, summary["evidence"])
            self.assertEqual(1, summary["outcomes"])
            self.assertEqual(1, summary["human_decisions"])
            conn = store.connect()
            try:
                row = conn.execute("SELECT name, state FROM themes WHERE theme_id = ?", ("theme_mlcc",)).fetchone()
                self.assertEqual(("MLCC", "ignition"), row)
                payload = conn.execute("SELECT payload FROM evidence WHERE evidence_id = ?", ("ev1",)).fetchone()[0]
                self.assertEqual("MLCC price hike", json.loads(payload)["value"]["events"][0]["title"])
            finally:
                conn.close()

    def test_sync_store_cli_writes_configured_sqlite_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            daily = reports / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({"signal_id": "s1", "theme_id": "theme_mlcc", "theme_name": "MLCC", "to_state": "watching"}) + "\n",
                encoding="utf-8",
            )
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            db_path = root / "data" / "themeflow.db"
            config_path.write_text(
                json.dumps({"reports_root": str(reports), "storage": {"backend": "sqlite", "path": str(db_path)}}),
                encoding="utf-8",
            )

            rc = main(["sync-store", "--project-root", str(root), "--config", str(config_path)])

            self.assertEqual(0, rc)
            self.assertTrue(db_path.exists())
            store = SQLiteStore(db_path)
            conn = store.connect()
            try:
                self.assertEqual(1, conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0])
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
