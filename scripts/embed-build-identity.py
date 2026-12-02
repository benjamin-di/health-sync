#!/usr/bin/env python3
"""Stamp package version and git revision into src/health_sync/_build_meta.py."""

from __future__ import annotations

import pathlib
import sys


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: embed-build-identity.py <version> <vcs_ref>", file=sys.stderr)
        return 2
    version, vcs_ref = sys.argv[1], sys.argv[2]
    target = pathlib.Path("src/health_sync/_build_meta.py")
    target.write_text(
        f'"""Auto-generated build metadata."""\n\nVERSION = {version!r}\nSOURCE_REVISION = {vcs_ref!r}\n',
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
