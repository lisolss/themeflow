import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path


class SecondWaveMaterializedTests(unittest.TestCase):
    def test_runtime_paths_live_under_project_data_runtime(self):
        from themeflow.second_wave.materialized import SecondWaveRuntimePaths

        with tempfile.TemporaryDirectory() as tmp:
            paths = SecondWaveRuntimePaths.for_project(Path(tmp))

            self.assertEqual(paths.root, Path(tmp) / "data" / "runtime" / "second_wave")
            self.assertEqual(paths.cache, paths.root / "cache.sqlite3")
            self.assertEqual(paths.latest, paths.root / "latest.json")
            self.assertEqual(paths.status, paths.root / "refresh_status.json")
            self.assertEqual(paths.lock, paths.root / "refresh.lock")

    def test_normalized_cache_reuses_exact_signal_and_context_revision(self):
        from themeflow.second_wave.materialized import NormalizedSignalCache, SecondWaveRuntimePaths

        with tempfile.TemporaryDirectory() as tmp:
            paths = SecondWaveRuntimePaths.for_project(Path(tmp))
            with NormalizedSignalCache(paths.cache) as cache:
                cache.put("s1", "signal-v1", "context-v1", {"signal_id": "s1", "score": 0.8})
                self.assertEqual(
                    cache.get("s1", "signal-v1", "context-v1"),
                    {"signal_id": "s1", "score": 0.8},
                )
                self.assertIsNone(cache.get("s1", "signal-v2", "context-v1"))
                self.assertIsNone(cache.get("s1", "signal-v1", "context-v2"))

    def test_cli_parser_exposes_second_wave_refresh_command(self):
        from themeflow.cli import build_parser, cmd_second_wave_refresh

        args = build_parser().parse_args([
            "second-wave-refresh",
            "--project-root", "C:/tmp/themeflow",
            "--config", "C:/tmp/themeflow/configs/themeflow.json",
            "--force",
        ])

        self.assertIs(args.func, cmd_second_wave_refresh)
        self.assertTrue(args.force)
    def test_refresh_publishes_snapshot_then_noops_for_same_input(self):
        from themeflow.second_wave.materialized import SecondWaveMaterializer

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text("{}", encoding="utf-8")
            calls = []
            signals = [
                {"signal_id": "s1", "theme_id": "t1", "priority": "P1", "score": 0.8},
                {"signal_id": "s2", "theme_id": "t2", "priority": "P2", "score": 0.3},
            ]

            def normalize(row, context):
                calls.append(row["signal_id"])
                return {**row, "second_wave_score": row["score"]}

            materializer = SecondWaveMaterializer(
                root,
                config_path,
                source_loader=lambda: {"source": {"path": "run-1", "date": "2026-07-14", "slot": "10-00", "signals": signals}},
                active_params_loader=lambda: {"accepted": True, "params": {"second_wave_score_threshold": 0.5}, "profile_name": "active_registry"},
                context_loader=lambda: {"context": {"source": "test"}},
                normalizer=normalize,
                selector=lambda rows, params: {
                    "input_count": len(rows),
                    "selected_count": len([row for row in rows if row["second_wave_score"] >= params["second_wave_score_threshold"]]),
                    "selected_rows": [row for row in rows if row["second_wave_score"] >= params["second_wave_score_threshold"]],
                    "rejected_by": {"score": 1},
                    "rejected_by_primary": {"score": 1},
                },
                summarizer=lambda row: dict(row),
            )

            first = materializer.refresh(force=True)
            second = materializer.refresh()

            self.assertEqual(first["status"], "ready")
            self.assertEqual(first["selected_count"], 1)
            self.assertEqual(second["status"], "noop")
            self.assertEqual(calls, ["s1", "s2"])
            snapshot = json.loads(materializer.paths.latest.read_text(encoding="utf-8"))
            self.assertEqual(snapshot["rows"][0]["signal_id"], "s1")
            self.assertEqual(snapshot["cache_stats"], {"hits": 0, "misses": 2, "evicted": 0})


    def test_parameter_change_reuses_normalized_cache(self):
        from themeflow.second_wave.materialized import SecondWaveMaterializer

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text("{}", encoding="utf-8")
            threshold = {"value": 0.5}
            calls = []
            context_calls = []
            signals = [{"signal_id": "s1", "theme_id": "t1", "score": 0.8}]
            materializer = SecondWaveMaterializer(
                root,
                config_path,
                source_loader=lambda: {"source": {"path": "run-1", "signals": signals}},
                active_params_loader=lambda: {"accepted": True, "params": {"threshold": threshold["value"]}},
                context_loader=lambda: context_calls.append("load") or {},
                normalizer=lambda row, context: calls.append(row["signal_id"]) or {**row, "second_wave_score": row["score"]},
                selector=lambda rows, params: {"input_count": len(rows), "selected_count": len(rows), "selected_rows": rows, "rejected_by": {}, "rejected_by_primary": {}},
                summarizer=lambda row: dict(row),
            )

            first = materializer.refresh(force=True)
            threshold["value"] = 0.7
            second = materializer.refresh()

            self.assertEqual(first["cache_stats"]["misses"], 1)
            self.assertEqual(second["cache_stats"]["hits"], 1)
            self.assertEqual(calls, ["s1"])
            self.assertEqual(context_calls, ["load"])

    def test_failed_refresh_keeps_last_successful_snapshot(self):
        from themeflow.second_wave.materialized import SecondWaveMaterializer

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text("{}", encoding="utf-8")
            should_fail = {"value": False}
            signals = [{"signal_id": "s1", "theme_id": "t1"}]

            def normalize(row, context):
                if should_fail["value"]:
                    raise RuntimeError("boom")
                return dict(row)

            materializer = SecondWaveMaterializer(
                root,
                config_path,
                source_loader=lambda: {"source": {"path": "run-1", "signals": signals}},
                active_params_loader=lambda: {"accepted": True, "params": {"threshold": 1}},
                context_loader=lambda: {},
                normalizer=normalize,
                selector=lambda rows, params: {"input_count": len(rows), "selected_count": len(rows), "selected_rows": rows, "rejected_by": {}, "rejected_by_primary": {}},
                summarizer=lambda row: dict(row),
            )
            first = materializer.refresh(force=True)
            original = materializer.paths.latest.read_text(encoding="utf-8")
            should_fail["value"] = True
            signals[0]["theme_id"] = "changed"

            failed = materializer.refresh(force=True)

            self.assertEqual(first["status"], "ready")
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(materializer.paths.latest.read_text(encoding="utf-8"), original)
            status = json.loads(materializer.paths.status.read_text(encoding="utf-8"))
            self.assertEqual(status["error"], "boom")


    def test_source_revision_matches_gui_identity_fields(self):
        from themeflow.second_wave.materialized import SecondWaveMaterializer

        source = {
            "date": "2026-07-15",
            "slot": "10-05",
            "path": "reports/intraday/2026-07-15/10-05",
            "snapshot_file": {"modified_at": "m1", "size": 123},
            "signals_file": {"modified_at": "m2", "size": 456},
        }
        revision = SecondWaveMaterializer._source_revision(source, [{"signal_id": "s1"}])

        self.assertEqual(
            revision["revision"],
            "2026-07-15|10-05|reports/intraday/2026-07-15/10-05|m1|123|m2|456",
        )


    def test_next_refresh_time_aligns_to_five_minute_boundary(self):
        from themeflow.second_wave.materialized import next_refresh_time

        now = datetime(2026, 7, 15, 1, 25, 13, tzinfo=timezone.utc)
        self.assertEqual(next_refresh_time(now).isoformat(), "2026-07-15T01:30:00+00:00")


    def test_noop_advances_next_refresh_metadata(self):
        from themeflow.second_wave.materialized import SecondWaveMaterializer

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text("{}", encoding="utf-8")
            rows = [{"signal_id": "s1"}]
            materializer = SecondWaveMaterializer(
                root,
                config_path,
                source_loader=lambda: {"source": {"path": "run-1", "signals": rows}},
                active_params_loader=lambda: {"accepted": True, "params": {"threshold": 1}},
                context_loader=lambda: {},
                normalizer=lambda row, context: dict(row),
                selector=lambda rows, params: {"input_count": 1, "selected_count": 1, "selected_rows": rows, "rejected_by": {}, "rejected_by_primary": {}},
                summarizer=lambda row: dict(row),
            )
            materializer.refresh(force=True, now=datetime(2026, 7, 15, 1, 1, tzinfo=timezone.utc))
            materializer.refresh(now=datetime(2026, 7, 15, 1, 6, tzinfo=timezone.utc))

            snapshot = json.loads(materializer.paths.latest.read_text(encoding="utf-8"))
            self.assertEqual(snapshot["next_refresh_at"], "2026-07-15T01:10:00+00:00")
            self.assertEqual(snapshot["last_checked_at"], "2026-07-15T01:06:00+00:00")


    def test_cache_prunes_superseded_versions_for_current_signal(self):
        from themeflow.second_wave.materialized import NormalizedSignalCache, SecondWaveRuntimePaths

        with tempfile.TemporaryDirectory() as tmp:
            paths = SecondWaveRuntimePaths.for_project(Path(tmp))
            with NormalizedSignalCache(paths.cache) as cache:
                cache.put("s1", "old-signal", "old-context", {"signal_id": "s1", "version": "old"})
                cache.put("s1", "new-signal", "new-context", {"signal_id": "s1", "version": "new"})
                removed = cache.delete_other_versions("s1", "new-signal", "new-context")

                self.assertEqual(removed, 1)
                self.assertIsNone(cache.get("s1", "old-signal", "old-context"))
                self.assertEqual(cache.get("s1", "new-signal", "new-context")["version"], "new")


if __name__ == "__main__":
    unittest.main()


