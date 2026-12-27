"""The `orchestrator-ui` command: starts the web UI's server.

A command of its own and not `orchestrator ui`: the first argument of `orchestrator` is
always a problem address.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from orchestrator.cache import PROMPTS_DIR, TEMPLATES_DIR

# Only this machine: the pages show unpublished problems.
HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="orchestrator-ui",
        description="Show the state of the problems in the browser (view only: no model calls, "
        "no network, no changes to the problems)",
    )
    parser.add_argument(
        "--base-dir",
        type=Path,
        default=Path("."),
        help="directory containing problems/ and examples/ (default: current directory)",
    )
    parser.add_argument(
        "--prompts-dir",
        type=Path,
        default=PROMPTS_DIR,
        help="prompts/ directory (default: prompts/)",
    )
    parser.add_argument(
        "--templates-dir",
        type=Path,
        default=TEMPLATES_DIR,
        help="templates/ directory (default: templates/)",
    )
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help=f"port (default: {DEFAULT_PORT})"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        import uvicorn

        from orchestrator.web.app import create_app
    except ModuleNotFoundError as exc:
        print(
            f"error: {exc.name} is not installed — the web UI needs its extra: "
            "pip install -e '.[web]'",
            file=sys.stderr,
        )
        return 1
    for directory in (args.prompts_dir, args.templates_dir):
        if not directory.is_dir():
            print(
                f"error: no directory {directory} — run orchestrator-ui from the repository root "
                "or give --prompts-dir and --templates-dir",
                file=sys.stderr,
            )
            return 1
    app = create_app(
        base_dir=args.base_dir, prompts_dir=args.prompts_dir, templates_dir=args.templates_dir
    )
    print(f"orchestrator-ui: http://{HOST}:{args.port} (Ctrl+C stops it)", flush=True)
    uvicorn.run(app, host=HOST, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
