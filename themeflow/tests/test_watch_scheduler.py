import tempfile
import unittest
from pathlib import Path

from themeflow.opportunity.models import WatchStatus
from themeflow.opportunity.watch_registry import WatchRegistry
from themeflow.opportunity.watermarks import SourceFetchResult, SourceWatermarkStore, WatchScheduler


class WatchSchedulerTests(unittest.TestCase):
    def _setup(self, tmp):
        root = Path(tmp)
        registry = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json")
        record = registry.add("创新药")
        record.status = WatchStatus.ACTIVE
        record.playbook_version = "industry_demo.v1.hash"
        registry.save_record(record)
        store = SourceWatermarkStore(root / "data" / "opportunity" / "source_watermarks.json")
        scheduler = WatchScheduler(registry, store)
        return registry, record, store, scheduler

    def test_each_source_has_independent_watermark_and_failure_keeps_last_good(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, record, _, scheduler = self._setup(tmp)

            def first_fetch(source_id, watermark):
                return SourceFetchResult(
                    source_id=source_id,
                    cursor=f"cursor-{source_id}-1",
                    last_item_id="101" if source_id.endswith("telegram") else "201",
                    last_seen_at="2026-08-24T10:00:00+08:00",
                    item_count=1,
                )

            first = scheduler.run_once(
                record.industry_id,
                ["source:telegram", "source:official"],
                first_fetch,
                as_of="2026-08-24T10:01:00+08:00",
            )
            self.assertEqual(first["status"], "ready")

            def second_fetch(source_id, watermark):
                if source_id == "source:telegram":
                    raise RuntimeError("telegram unavailable")
                self.assertEqual(watermark["cursor"], "cursor-source:official-1")
                return SourceFetchResult(
                    source_id=source_id,
                    cursor="cursor-source:official-2",
                    last_item_id="202",
                    last_seen_at="2026-08-24T10:30:00+08:00",
                    item_count=2,
                )

            second = scheduler.run_once(
                record.industry_id,
                ["source:telegram", "source:official"],
                second_fetch,
                as_of="2026-08-24T10:31:00+08:00",
            )
            self.assertEqual(second["status"], "partial")
            self.assertEqual(second["updated_sources"], ["source:official"])
            self.assertEqual(second["failed_sources"], ["source:telegram"])

            restored = WatchRegistry(Path(tmp) / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual(restored.source_watermarks["source:telegram"]["cursor"], "cursor-source:telegram-1")
            self.assertEqual(restored.source_watermarks["source:official"]["cursor"], "cursor-source:official-2")
            self.assertEqual(restored.health_status, "partial")
            self.assertIn("telegram unavailable", restored.last_error)
            self.assertEqual(restored.last_success_at, "2026-08-24T10:31:00+08:00")

            persisted = SourceWatermarkStore(Path(tmp) / "data" / "opportunity" / "source_watermarks.json")
            self.assertEqual(persisted.get(record.industry_id, "source:telegram").cursor, "cursor-source:telegram-1")
            self.assertEqual(persisted.get(record.industry_id, "source:official").cursor, "cursor-source:official-2")
            self.assertEqual(persisted.get(record.industry_id, "source:telegram").status, "stale")

    def test_all_sources_failed_is_stale_and_does_not_clear_last_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, record, _, scheduler = self._setup(tmp)

            first = scheduler.run_once(
                record.industry_id,
                ["source:official"],
                lambda source_id, watermark: SourceFetchResult(
                    source_id=source_id,
                    cursor="good",
                    last_item_id="1",
                    last_seen_at="2026-08-24T10:00:00+08:00",
                    item_count=1,
                ),
                as_of="2026-08-24T10:01:00+08:00",
            )
            self.assertEqual(first["status"], "ready")

            second = scheduler.run_once(
                record.industry_id,
                ["source:official"],
                lambda source_id, watermark: (_ for _ in ()).throw(RuntimeError("official down")),
                as_of="2026-08-24T10:31:00+08:00",
            )
            self.assertEqual(second["status"], "stale")
            restored = WatchRegistry(Path(tmp) / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual(restored.last_success_at, "2026-08-24T10:01:00+08:00")
            self.assertEqual(restored.source_watermarks["source:official"]["cursor"], "good")
            self.assertEqual(restored.source_watermarks["source:official"]["status"], "stale")

    def test_paused_and_archived_watch_are_not_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, record, _, scheduler = self._setup(tmp)
            registry.pause(record.industry_id)
            called = []
            result = scheduler.run_once(
                record.industry_id,
                ["source:official"],
                lambda source_id, watermark: called.append(source_id),
                as_of="2026-08-24T10:31:00+08:00",
            )
            self.assertEqual(result["status"], "skipped")
            self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
