from __future__ import annotations

import argparse
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from themeflow.gui.service import (
    GuiAdaptiveBacktestService,
    GuiConfigStore,
    GuiDashboardService,
    GuiHumanReviewService,
    GuiLLMConfigStore,
    GuiLLMReviewService,
    GuiMarketRadarService,
    GuiSecondWaveBacktestService,
    GuiSignalService,
    GuiSystemStatusService,
    GuiTaskArtifactService,
    GuiTaskManager,
    GuiTaskRegistry,
    GuiThemeDetailService,
    append_development_log,
    read_development_log,
)


class ThemeFlowGuiServer(ThreadingHTTPServer):
    def __init__(self, server_address: tuple[str, int], project_root: Path, config_path: Path) -> None:
        super().__init__(server_address, ThemeFlowGuiHandler)
        self.project_root = project_root
        self.config_path = config_path
        self.config_store = GuiConfigStore(config_path)
        self.task_registry = GuiTaskRegistry(project_root, config_path)
        self.task_manager = GuiTaskManager(project_root=project_root, registry=self.task_registry)


class ThemeFlowGuiHandler(BaseHTTPRequestHandler):
    server: ThemeFlowGuiServer
    API_VERSION = "2026-07-15"
    FRONTEND_VERSION = "2026-07-15"
    CAPABILITIES = ["signal_query_v1", "refresh_revision_v1", "panel_stale_status_v1", "second_wave_materialized_v1"]

    def do_GET(self) -> None:  # noqa: N802 - stdlib handler API
        parsed = urlparse(self.path)
        if parsed.path == "/api/version":
            return self._json({
                "name": "themeflow-gui",
                "api_version": self.API_VERSION,
                "frontend_version": self.FRONTEND_VERSION,
                "capabilities": list(self.CAPABILITIES),
                "tasks": [item["name"] for item in self.server.task_registry.tasks()],
            })
        if parsed.path == "/api/dashboard":
            return self._service_json(lambda: GuiDashboardService(self.server.project_root, self.server.config_path).dashboard())
        if parsed.path == "/api/system-status":
            return self._service_json(lambda: GuiSystemStatusService(self.server.project_root, self.server.config_path).status())
        if parsed.path == "/api/market-radar":
            query = parse_qs(parsed.query)
            limit = int(query.get("limit", ["30"])[0])
            return self._service_json(lambda: GuiMarketRadarService(self.server.project_root, self.server.config_path).radar(limit=limit))
        if parsed.path == "/api/cycle-radar":
            from themeflow.cycle.radar_service import GuiCycleRadarService

            query = parse_qs(parsed.query)
            stage = query.get("stage", ["ALL"])[0]
            archetype = query.get("archetype", ["ALL"])[0]
            q = query.get("q", [""])[0]
            return self._service_json(
                lambda: GuiCycleRadarService(self.server.project_root, self.server.config_path).radar(
                    stage=stage, archetype=archetype, query=q
                )
            )
        if parsed.path == "/api/signals":
            query = parse_qs(parsed.query)
            try:
                payload = GuiSignalService(self.server.project_root, self.server.config_path).query(
                    source=query.get("source", ["official"])[0],
                    priority=query.get("priority", ["ALL"])[0],
                    page=query.get("page", ["1"])[0],
                    page_size=query.get("page_size", ["50"])[0],
                )
            except ValueError as exc:
                return self._json({"error": str(exc)}, status=self._value_error_status(exc))
            return self._json(payload)
        if parsed.path == "/api/theme-detail":
            query = parse_qs(parsed.query)
            theme_id = query.get("theme_id", [""])[0]
            if not theme_id:
                return self._json({"error": "theme_id is required"}, status=HTTPStatus.BAD_REQUEST)
            return self._service_json(lambda: GuiThemeDetailService(self.server.project_root, self.server.config_path).theme_detail(theme_id))
        if parsed.path == "/api/config":
            return self._json({"path": str(self.server.config_path), "config": self.server.config_store.load()})
        if parsed.path == "/api/llm-config":
            return self._json(GuiLLMConfigStore(self.server.project_root, self.server.config_path).load())
        if parsed.path == "/api/adaptive-backtest":
            return self._json(GuiAdaptiveBacktestService(self.server.project_root, self.server.config_path).latest())
        if parsed.path == "/api/second-wave-backtest":
            query = parse_qs(parsed.query)
            return self._service_json(lambda: GuiSecondWaveBacktestService(self.server.project_root, self.server.config_path).latest({
                "profile_min_recall": query.get("profile_min_recall", [""])[0],
                "profile_min_sample_count": query.get("profile_min_sample_count", [""])[0],
                "profile_min_trade_count": query.get("profile_min_trade_count", [""])[0],
            }))
        if parsed.path == "/api/development-log":
            return self._json(read_development_log(self.server.project_root))
        if parsed.path == "/api/review-queue":
            return self._service_json(lambda: GuiHumanReviewService(self.server.project_root, self.server.config_path).review_queue())
        if parsed.path == "/api/tasks":
            return self._json({
                "available": self.server.task_registry.tasks(),
                "running": self.server.task_manager.list(),
                "artifacts": GuiTaskArtifactService(self.server.project_root, self.server.config_path).latest_artifacts(),
            })
        if parsed.path == "/api/report":
            query = parse_qs(parsed.query)
            target = query.get("path", [""])[0]
            return self._serve_report(target)
        if parsed.path == "/api/download":
            query = parse_qs(parsed.query)
            target = query.get("path", [""])[0]
            return self._serve_download(target)
        return self._static(parsed.path)

    def do_POST(self) -> None:  # noqa: N802 - stdlib handler API
        parsed = urlparse(self.path)
        try:
            payload = self._read_body()
            if parsed.path == "/api/config":
                config = payload.get("config") if isinstance(payload.get("config"), dict) else payload
                return self._json(self.server.config_store.save(config))
            if parsed.path == "/api/llm-config":
                config = payload.get("config") if isinstance(payload.get("config"), dict) else payload
                return self._json(GuiLLMConfigStore(self.server.project_root, self.server.config_path).save(config))
            if parsed.path == "/api/llm-secrets":
                secrets = payload.get("secrets") if isinstance(payload.get("secrets"), dict) else payload
                return self._json(GuiLLMConfigStore(self.server.project_root, self.server.config_path).save_secrets(secrets))
            if parsed.path == "/api/development-log":
                return self._json(append_development_log(self.server.project_root, str(payload.get("message", "")), str(payload.get("area", "gui"))))
            if parsed.path == "/api/human-decisions":
                return self._json(
                    GuiHumanReviewService(self.server.project_root, self.server.config_path).record_decision(payload),
                    status=HTTPStatus.CREATED,
                )
            if parsed.path == "/api/llm-review":
                return self._json(
                    GuiLLMReviewService(self.server.project_root, self.server.config_path).record_review(payload),
                    status=HTTPStatus.CREATED,
                )
            if parsed.path == "/api/adaptive-apply":
                return self._json(
                    GuiAdaptiveBacktestService(self.server.project_root, self.server.config_path).apply_profile(payload),
                    status=HTTPStatus.CREATED,
                )
            if parsed.path == "/api/second-wave-apply":
                return self._json(
                    GuiSecondWaveBacktestService(self.server.project_root, self.server.config_path).apply_profile(payload),
                    status=HTTPStatus.CREATED,
                )
            if parsed.path == "/api/tasks/run":
                options = payload.get("options") if isinstance(payload.get("options"), dict) else {}
                task = self.server.task_manager.start(str(payload.get("task", "")), options=options)
                return self._json(task.to_dict(), status=HTTPStatus.ACCEPTED)
            if parsed.path == "/api/cycle-radar/watch":
                from themeflow.cycle.radar_service import GuiCycleRadarService

                track_name = str(payload.get("track_name") or payload.get("name") or "").strip()
                if not track_name:
                    return self._json({"error": "track_name is required"}, status=HTTPStatus.BAD_REQUEST)
                return self._service_json(
                    lambda: GuiCycleRadarService(self.server.project_root, self.server.config_path).promote_to_watch(track_name)
                )
            if parsed.path == "/api/cycle-radar/refresh":
                from themeflow.cycle.radar_service import GuiCycleRadarService

                sync_bars = bool(payload.get("sync_bars", False))
                return self._service_json(
                    lambda: GuiCycleRadarService(self.server.project_root, self.server.config_path).refresh_radar(sync_bars=sync_bars)
                )
        except ValueError as exc:
            return self._json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        return self._json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)

    def log_message(self, format: str, *args: object) -> None:
        return

    @staticmethod
    def _value_error_status(exc: ValueError) -> HTTPStatus:
        message = str(exc)
        if message.startswith("signals_jsonl_unreadable") or message.startswith("source_changed_during_read"):
            return HTTPStatus.SERVICE_UNAVAILABLE
        return HTTPStatus.BAD_REQUEST

    def _service_json(self, factory) -> None:
        try:
            payload = factory()
        except ValueError as exc:
            return self._json({"error": str(exc)}, status=self._value_error_status(exc))
        return self._json(payload)

    def _read_body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _serve_report(self, target: str) -> None:
        path = Path(target)
        try:
            path.resolve().relative_to(self.server.project_root.resolve())
        except ValueError:
            return self._json({"error": "report path must stay inside project root"}, status=HTTPStatus.BAD_REQUEST)
        if not path.exists() or path.suffix.lower() not in {".md", ".log", ".json", ".jsonl"}:
            return self._json({"error": "report not found"}, status=HTTPStatus.NOT_FOUND)
        return self._text(path.read_text(encoding="utf-8-sig"))

    def _serve_download(self, target: str) -> None:
        path = Path(target)
        try:
            path.resolve().relative_to(self.server.project_root.resolve())
        except ValueError:
            return self._json({"error": "download path must stay inside project root"}, status=HTTPStatus.BAD_REQUEST)
        if not path.exists() or path.suffix.lower() not in {".md", ".log", ".json", ".jsonl", ".db"}:
            return self._json({"error": "download not found"}, status=HTTPStatus.NOT_FOUND)
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/octet-stream")
        self._cache_headers("no-store, max-age=0")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
        self.end_headers()
        self.wfile.write(data)

    def _static(self, request_path: str) -> None:
        static_root = (Path(__file__).resolve().parent / "static").resolve()
        name = "index.html" if request_path in {"", "/"} else unquote(request_path).lstrip("/")
        path = (static_root / name).resolve()
        try:
            path.relative_to(static_root)
        except ValueError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not path.exists() or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
        }.get(path.suffix, "application/octet-stream")
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self._cache_headers("no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, payload: object, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self._cache_headers("no-store, max-age=0")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _cache_headers(self, cache_control: str) -> None:
        self.send_header("Cache-Control", cache_control)
        self.send_header("Pragma", "no-cache")
        self.send_header("X-ThemeFlow-API-Version", self.API_VERSION)

    def _text(self, content: str, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self._cache_headers("no-store, max-age=0")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="themeflow-gui")
    parser.add_argument("--project-root", default="C:/share/trade/themeflow")
    parser.add_argument("--config", default="C:/share/trade/themeflow/configs/themeflow.json")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    server = ThemeFlowGuiServer((args.host, args.port), Path(args.project_root), Path(args.config))
    print(f"ThemeFlow GUI running at http://{args.host}:{args.port}")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

