from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from themeflow.opportunity_gui.service import OpportunityGuiService


class OpportunityGuiServer(ThreadingHTTPServer):
    def __init__(self, server_address: tuple[str, int], project_root: Path | str, routes_config: Path | str | None = None):
        super().__init__(server_address, OpportunityGuiHandler)
        self.project_root = Path(project_root)
        self.routes_config = Path(routes_config) if routes_config else None
        self.static_root = Path(__file__).parent / "static"
        self.service = OpportunityGuiService(self.project_root, self.routes_config)


class OpportunityGuiHandler(BaseHTTPRequestHandler):
    server: OpportunityGuiServer
    API_VERSION = "2026-09-24"
    FRONTEND_VERSION = "2026-09-24"

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/version":
            return self._json({"name": "themeflow-opportunity-gui", "api_version": self.API_VERSION, "frontend_version": self.FRONTEND_VERSION, "port": self.server.server_address[1], "isolated_port": 8766, "write_operations": ["add", "archive", "resume", "generate_draft", "validate_draft", "publish_draft"]})
        if path == "/api/health":
            return self._service(lambda: self.server.service.health())
        if path == "/api/shadow-stages":
            return self._service(lambda: self.server.service.shadow_stages())
        if path == "/api/industries":
            include_archived = parse_qs(parsed.query).get("include_archived", ["false"])[0].casefold() in {"1", "true", "yes", "on"}
            return self._service(lambda: self.server.service.list_industries(include_archived=include_archived))
        if path.startswith("/api/industries/"):
            identifier = unquote(path[len("/api/industries/"):]).strip("/")
            if identifier and "/" not in identifier:
                return self._service(lambda: self.server.service.get_industry(identifier))
        return self._serve_static(path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            payload = self._read_json_body()
            path = parsed.path
            if path == "/api/industries":
                name = payload.get("industry_name")
                extra = {key: value for key, value in payload.items() if key != "industry_name"}
                return self._json(self.server.service.add_industry(str(name or ""), extra=extra), status=HTTPStatus.CREATED)
            if path.startswith("/api/industries/"):
                remainder = unquote(path[len("/api/industries/"):]).strip("/").split("/")
                if len(remainder) != 2:
                    return self._json({"error": "invalid industry operation"}, status=HTTPStatus.BAD_REQUEST)
                identifier, action = remainder
                if action == "archive":
                    return self._json(self.server.service.archive_industry(identifier))
                if action == "resume":
                    return self._json(self.server.service.resume_industry(identifier))
                if action == "draft":
                    return self._json(self.server.service.generate_draft(identifier), status=HTTPStatus.CREATED)
                if action == "validate":
                    return self._json(self.server.service.validate_draft(identifier))
                if action == "publish":
                    return self._json(self.server.service.publish_draft(identifier, payload))
                if action == "delta-review":
                    return self._json(self.server.service.trigger_delta_review(identifier, payload))
            return self._json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
        except (KeyError, FileNotFoundError, ValueError) as exc:
            return self._json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            return self._json({"error": f"internal error: {type(exc).__name__}: {exc}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    def _serve_static(self, path: str) -> None:
        relative = unquote(path.lstrip("/")) or "index.html"
        candidate = (self.server.static_root / relative).resolve()
        root = self.server.static_root.resolve()
        if root not in candidate.parents and candidate != root:
            return self._json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
        if not candidate.is_file():
            return self._json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
        content_type = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}.get(candidate.suffix, "application/octet-stream")
        body = candidate.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _service(self, factory) -> None:
        try:
            return self._json(factory())
        except (KeyError, FileNotFoundError, ValueError) as exc:
            return self._json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    def _read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            value = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid JSON body: {exc}") from exc
        if not isinstance(value, dict):
            raise ValueError("JSON body must be an object")
        return value

    def _json(self, payload, *, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        return


def serve(project_root: Path | str, *, host: str = "127.0.0.1", port: int = 8766, routes_config: Path | str | None = None) -> None:
    server = OpportunityGuiServer((host, port), project_root, routes_config)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
