from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from themeflow.core.archive import atomic_write_json
from themeflow.second_wave.optimizer import select_second_wave_rows
from themeflow.second_wave.parameters import params_hash as second_wave_params_hash
from themeflow.second_wave.samples import load_second_wave_feature_context, normalize_second_wave_signal


@dataclass(frozen=True, slots=True)
class SecondWaveRuntimePaths:
    root: Path
    cache: Path
    latest: Path
    status: Path
    lock: Path

    @classmethod
    def for_project(cls, project_root: Path | str) -> "SecondWaveRuntimePaths":
        root = Path(project_root) / "data" / "runtime" / "second_wave"
        return cls(
            root=root,
            cache=root / "cache.sqlite3",
            latest=root / "latest.json",
            status=root / "refresh_status.json",
            lock=root / "refresh.lock",
        )


class NormalizedSignalCache:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS normalized_signal_cache (
              signal_id TEXT NOT NULL,
              signal_fingerprint TEXT NOT NULL,
              context_revision TEXT NOT NULL,
              normalized_json TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY(signal_id, signal_fingerprint, context_revision)
            )
            """
        )
        self.connection.commit()

    def __enter__(self) -> "NormalizedSignalCache":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if exc_type is None:
            self.connection.commit()
        else:
            self.connection.rollback()
        self.connection.close()

    def get(self, signal_id: str, signal_fingerprint: str, context_revision: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT normalized_json FROM normalized_signal_cache WHERE signal_id=? AND signal_fingerprint=? AND context_revision=?",
            (signal_id, signal_fingerprint, context_revision),
        ).fetchone()
        if not row:
            return None
        value = json.loads(str(row[0]))
        return value if isinstance(value, dict) else None

    def put(self, signal_id: str, signal_fingerprint: str, context_revision: str, normalized: dict[str, Any]) -> None:
        self.connection.execute(
            """
            INSERT OR REPLACE INTO normalized_signal_cache
              (signal_id, signal_fingerprint, context_revision, normalized_json, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                signal_id,
                signal_fingerprint,
                context_revision,
                json.dumps(normalized, ensure_ascii=False, separators=(",", ":")),
                datetime.now(timezone.utc).isoformat(),
            ),
        )

    def delete_other_versions(self, signal_id: str, signal_fingerprint: str, context_revision: str) -> int:
        cursor = self.connection.execute(
            """
            DELETE FROM normalized_signal_cache
            WHERE signal_id=? AND NOT (signal_fingerprint=? AND context_revision=?)
            """,
            (signal_id, signal_fingerprint, context_revision),
        )
        return int(cursor.rowcount or 0)

    def delete_not_in(self, signal_ids: set[str]) -> int:
        if not signal_ids:
            cursor = self.connection.execute("DELETE FROM normalized_signal_cache")
            return int(cursor.rowcount or 0)
        placeholders = ",".join("?" for _ in signal_ids)
        cursor = self.connection.execute(
            f"DELETE FROM normalized_signal_cache WHERE signal_id NOT IN ({placeholders})",
            tuple(sorted(signal_ids)),
        )
        return int(cursor.rowcount or 0)


class _RefreshLock:
    def __init__(self, path: Path, stale_after_seconds: int = 600) -> None:
        self.path = path
        self.stale_after_seconds = stale_after_seconds
        self.acquired = False

    def __enter__(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                if time.time() - self.path.stat().st_mtime > self.stale_after_seconds:
                    self.path.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"pid": os.getpid(), "created_at": _utc_now().isoformat()}))
        self.acquired = True
        return True

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if self.acquired:
            self.path.unlink(missing_ok=True)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def next_refresh_time(value: datetime, interval_minutes: int = 5) -> datetime:
    interval = max(1, int(interval_minutes))
    base = value.replace(second=0, microsecond=0)
    remainder = base.minute % interval
    delta = interval - remainder if remainder else interval
    return base + timedelta(minutes=delta)


def _stable_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def read_second_wave_snapshot(project_root: Path | str) -> dict[str, Any]:
    return _read_json(SecondWaveRuntimePaths.for_project(project_root).latest)


def read_second_wave_refresh_status(project_root: Path | str) -> dict[str, Any]:
    return _read_json(SecondWaveRuntimePaths.for_project(project_root).status)


class SecondWaveMaterializer:
    def __init__(
        self,
        project_root: Path | str,
        config_path: Path | str,
        *,
        source_loader: Callable[[], dict[str, Any]] | None = None,
        active_params_loader: Callable[[], dict[str, Any]] | None = None,
        context_loader: Callable[[], dict[str, Any]] | None = None,
        normalizer: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any] | None] | None = None,
        selector: Callable[[list[dict[str, Any]], dict[str, Any]], dict[str, Any]] | None = None,
        summarizer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)
        self.paths = SecondWaveRuntimePaths.for_project(self.project_root)
        self._source_loader = source_loader or self._load_source
        self._active_params_loader = active_params_loader or self._load_active_params
        self._context_loader = context_loader or self._load_context
        self._normalizer = normalizer or self._normalize
        self._selector = selector or select_second_wave_rows
        self._summarizer = summarizer or self._summarize

    def refresh(self, force: bool = False, now: datetime | None = None) -> dict[str, Any]:
        started = now or _utc_now()
        started_perf = time.perf_counter()
        with _RefreshLock(self.paths.lock) as acquired:
            if not acquired:
                return {"status": "already_running", "path": str(self.paths.latest)}
            try:
                current = self._source_loader()
                source = current.get("source") if isinstance(current.get("source"), dict) else {}
                signals = current.get("signals") if isinstance(current.get("signals"), list) else source.get("signals") or []
                signals = [row for row in signals if isinstance(row, dict)]
                active = self._active_params_loader()
                params = active.get("params") if isinstance(active.get("params"), dict) else {}
                source_revision = self._source_revision(source, signals)
                context_revision = self._context_revision(signals)
                input_fingerprint = _stable_hash({
                    "source": source_revision,
                    "signals": [_stable_hash(row) for row in signals],
                    "params_hash": second_wave_params_hash(params),
                    "context_revision": context_revision,
                })
                previous = read_second_wave_snapshot(self.project_root)
                if not force and previous.get("input_fingerprint") == input_fingerprint:
                    updated_snapshot = {
                        **previous,
                        "last_checked_at": started.isoformat(),
                        "next_refresh_at": next_refresh_time(started).isoformat(),
                    }
                    atomic_write_json(self.paths.latest, updated_snapshot)
                    result = {
                        "status": "noop",
                        "generated_at": previous.get("generated_at", ""),
                        "input_fingerprint": input_fingerprint,
                        "path": str(self.paths.latest),
                    }
                    atomic_write_json(self.paths.status, {**result, "checked_at": started.isoformat()})
                    return result

                context: dict[str, Any] | None = None
                normalized: list[dict[str, Any]] = []
                hits = 0
                misses = 0
                evicted = 0
                signal_ids: set[str] = set()
                with NormalizedSignalCache(self.paths.cache) as cache:
                    for row in signals:
                        signal_id = str(row.get("signal_id") or _stable_hash(row)[:20])
                        signal_ids.add(signal_id)
                        signal_fingerprint = _stable_hash(row)
                        cached = cache.get(signal_id, signal_fingerprint, context_revision)
                        if cached is not None:
                            hits += 1
                            normalized.append(cached)
                            evicted += cache.delete_other_versions(signal_id, signal_fingerprint, context_revision)
                            continue
                        misses += 1
                        if context is None:
                            context = self._context_loader()
                        item = self._normalizer(row, context)
                        if item:
                            cache.put(signal_id, signal_fingerprint, context_revision, item)
                            normalized.append(item)
                            evicted += cache.delete_other_versions(signal_id, signal_fingerprint, context_revision)
                    evicted += cache.delete_not_in(signal_ids)

                selected = self._selector(normalized, params)
                current_after = self._source_loader()
                source_after = current_after.get("source") if isinstance(current_after.get("source"), dict) else {}
                signals_after = current_after.get("signals") if isinstance(current_after.get("signals"), list) else source_after.get("signals") or []
                if self._source_revision(source_after, [row for row in signals_after if isinstance(row, dict)]) != source_revision:
                    result = {"status": "source_changed", "started_at": started.isoformat(), "path": str(self.paths.latest)}
                    atomic_write_json(self.paths.status, result)
                    return result

                generated = now or _utc_now()
                snapshot = {
                    "schema_version": 1,
                    "status": "ready",
                    "generated_at": generated.isoformat(),
                    "source_as_of": self._source_as_of(source),
                    "next_refresh_at": next_refresh_time(generated).isoformat(),
                    "input_fingerprint": input_fingerprint,
                    "source_revision": source_revision,
                    "params_hash": second_wave_params_hash(params),
                    "profile_name": str(active.get("profile_name") or "active_registry"),
                    "input_count": int(selected.get("input_count") or len(normalized)),
                    "selected_count": int(selected.get("selected_count") or 0),
                    "rejected_by": dict(selected.get("rejected_by") or {}),
                    "rejected_by_primary": dict(selected.get("rejected_by_primary") or {}),
                    "rows": [self._summarizer(row) for row in selected.get("selected_rows") or [] if isinstance(row, dict)],
                    "cache_stats": {"hits": hits, "misses": misses, "evicted": evicted},
                    "duration_ms": round((time.perf_counter() - started_perf) * 1000, 1),
                }
                atomic_write_json(self.paths.latest, snapshot)
                atomic_write_json(self.paths.status, {
                    "status": "succeeded",
                    "started_at": started.isoformat(),
                    "finished_at": generated.isoformat(),
                    "last_success_at": generated.isoformat(),
                    "input_fingerprint": input_fingerprint,
                    "path": str(self.paths.latest),
                    "cache_stats": snapshot["cache_stats"],
                    "duration_ms": snapshot["duration_ms"],
                })
                return snapshot
            except Exception as exc:
                failed = {
                    "status": "failed",
                    "started_at": started.isoformat(),
                    "finished_at": _utc_now().isoformat(),
                    "last_success_at": str(read_second_wave_snapshot(self.project_root).get("generated_at") or ""),
                    "error": str(exc),
                    "path": str(self.paths.latest),
                }
                atomic_write_json(self.paths.status, failed)
                return failed

    def _load_config(self) -> dict[str, Any]:
        return _read_json(self.config_path)

    def _load_source(self) -> dict[str, Any]:
        from themeflow.gui.service import _current_formal_signal_source

        config = self._load_config()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        return _current_formal_signal_source(reports_root)

    def _load_active_params(self) -> dict[str, Any]:
        from themeflow.gui.service import GuiSecondWaveBacktestService

        config = self._load_config()
        active = GuiSecondWaveBacktestService(self.project_root, self.config_path)._active_params(config)
        payload = active.get("payload") if isinstance(active.get("payload"), dict) else {}
        return {**active, "profile_name": str(payload.get("profile_name") or "active_registry")}

    def _load_context(self) -> dict[str, Any]:
        return load_second_wave_feature_context(self.project_root, self._load_config())

    def _normalize(self, row: dict[str, Any], context: dict[str, Any]) -> dict[str, Any] | None:
        item = normalize_second_wave_signal(row, feature_context=context)
        if item:
            return item
        from themeflow.gui.service import GuiSecondWaveBacktestService

        return GuiSecondWaveBacktestService(self.project_root, self.config_path)._live_second_wave_candidate(row, context)

    @staticmethod
    def _summarize(row: dict[str, Any]) -> dict[str, Any]:
        from themeflow.gui.service import _signal_summary

        return _signal_summary(row)

    def _context_revision(self, signals: list[dict[str, Any]]) -> str:
        config = self._load_config()
        state_path = Path(config.get("state_root") or self.project_root / "data" / "state") / "themes_current.json"
        effectiveness_path = Path(config.get("effectiveness_history") or self.project_root / "data" / "memory" / "effectiveness_history.jsonl")
        market_root = Path(config.get("market_root") or "")
        codes: set[str] = set()
        for signal in signals:
            for key in ("leader_pool", "sector_equal_pool"):
                for value in signal.get(key) or []:
                    code = str(value).strip()
                    if code:
                        codes.add(code)
        market_files = {code: self._file_revision(market_root / "d" / f"{code}.csv") for code in sorted(codes)} if market_root else {}
        relevant_config = {
            key: config.get(key)
            for key in ("benchmark_code", "event_reaction_window", "pre_runup_window", "market_root", "effectiveness_history", "state_root")
        }
        return _stable_hash({
            "state": self._file_revision(state_path),
            "effectiveness": self._file_revision(effectiveness_path),
            "market": market_files,
            "config": relevant_config,
        })

    @staticmethod
    def _file_revision(path: Path) -> dict[str, Any]:
        try:
            stat = path.stat()
        except OSError:
            return {"path": str(path), "exists": False}
        return {"path": str(path), "exists": True, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}

    @staticmethod
    def _source_revision(source: dict[str, Any], signals: list[dict[str, Any]]) -> dict[str, Any]:
        snapshot_file = source.get("snapshot_file") if isinstance(source.get("snapshot_file"), dict) else {}
        signals_file = source.get("signals_file") if isinstance(source.get("signals_file"), dict) else {}
        revision = str(source.get("revision") or "")
        if not revision and (snapshot_file or signals_file):
            revision = "|".join((
                str(source.get("date") or ""),
                str(source.get("slot") or ""),
                str(source.get("path") or ""),
                str(snapshot_file.get("modified_at") or ""),
                str(snapshot_file.get("size") or ""),
                str(signals_file.get("modified_at") or ""),
                str(signals_file.get("size") or ""),
            ))
        if not revision:
            revision = "|".join((
                str(source.get("date") or ""),
                str(source.get("slot") or ""),
                str(source.get("path") or ""),
                _stable_hash(signals),
            ))
        return {
            "date": str(source.get("date") or ""),
            "slot": str(source.get("slot") or ""),
            "path": str(source.get("path") or ""),
            "revision": revision,
        }

    @staticmethod
    def _source_as_of(source: dict[str, Any]) -> str:
        for key in ("generated_at", "timestamp", "evaluated_at", "as_of"):
            if source.get(key):
                return str(source[key])
        date_value = str(source.get("date") or "")
        slot_value = str(source.get("slot") or "").replace("-", ":")
        return f"{date_value}T{slot_value}:00+08:00" if date_value and slot_value else date_value
