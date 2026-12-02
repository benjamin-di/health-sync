"""Command-line entrypoint for health-sync."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import date

from .build_identity import BUILD
from .config import ConfigError, load_config
from .cursor import load_cursor
from .mcp_client import FastMCPCaller
from .sync import run_sync


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="health-sync",
        description="Deterministic MCP-to-Wiki incremental sync for WodUp and Withings.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {BUILD.version} ({BUILD.source_revision})")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run one incremental sync cycle.")
    run_p.add_argument(
        "--dry-run", action="store_true", help="Compute deltas without calling wiki_ingest or saving cursor."
    )
    run_p.add_argument("--since", type=date.fromisoformat, default=None, help="Override start date (YYYY-MM-DD).")
    run_p.add_argument(
        "--seed-cursor-only",
        action="store_true",
        help="Read current WodUp/Withings state and initialize cursor.json without submitting to Wiki Hub.",
    )

    sub.add_parser("status", help="Show current cursor state and non-secret configuration summary.")
    sub.add_parser("health", help="Verify runtime environment and writable state directory.")
    return parser


def _cmd_status() -> int:
    config = load_config()
    cursor = load_cursor(config.state_dir)
    summary = {
        "version": BUILD.version,
        "source_revision": BUILD.source_revision,
        "state_dir": str(config.state_dir),
        "auth_mode": config.auth_mode,
        "sources": {
            "wodup": bool(config.wodup),
            "withings": bool(config.withings),
        },
        "wiki": {
            "configured": bool(config.wiki),
            "slug": config.wiki_slug,
            "folder": config.wiki_folder,
        },
        "cursor": cursor.to_dict(),
    }
    print(json.dumps(summary, indent=2))
    return 0


def _cmd_health() -> int:
    config = load_config()
    config.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not os.access(config.state_dir, os.W_OK):
        print(json.dumps({"ok": False, "error": "state_dir_not_writable"}))
        return 1
    print(json.dumps({"ok": True, "version": BUILD.version, "source_revision": BUILD.source_revision}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "health":
            return _cmd_health()
        if args.command == "status":
            return _cmd_status()
        if args.command == "run":
            config = load_config()
            caller = FastMCPCaller(config)
            report = asyncio.run(
                run_sync(
                    config,
                    caller,
                    dry_run=bool(args.dry_run),
                    since_override=args.since,
                    seed_cursor_only=bool(args.seed_cursor_only),
                )
            )
            print(json.dumps(report.to_dict(), indent=2))
            return report.exit_code
    except ConfigError as exc:
        print(json.dumps({"error": "config_error", "detail": str(exc)}), file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
