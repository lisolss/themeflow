from __future__ import annotations

import argparse
from pathlib import Path

from themeflow.opportunity_gui.server import serve


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opportunity_gui")
    parser.add_argument("--project-root", default="C:/share/trade/themeflow")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--routes-config", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    serve(Path(args.project_root), host=args.host, port=args.port, routes_config=args.routes_config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
