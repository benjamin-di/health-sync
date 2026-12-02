"""Atomic, 0600-permissioned cursor persistence for incremental sync."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CURSOR_SCHEMA_VERSION = 1
MAX_FINGERPRINTS = 500


@dataclass
class WodupCursor:
    last_workout_date: str | None = None
    seen_workout_fingerprints: dict[str, str] = field(default_factory=dict)
    last_weigh_in_ts: str | None = None
    last_photo_date: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "last_workout_date": self.last_workout_date,
            "seen_workout_fingerprints": dict(self.seen_workout_fingerprints),
            "last_weigh_in_ts": self.last_weigh_in_ts,
            "last_photo_date": self.last_photo_date,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> WodupCursor:
        if not isinstance(raw, dict):
            return cls()
        fps_raw = raw.get("seen_workout_fingerprints")
        fps: dict[str, str] = {}
        if isinstance(fps_raw, dict):
            for k, v in fps_raw.items():
                if isinstance(k, str) and isinstance(v, str):
                    fps[k] = v
        return cls(
            last_workout_date=raw.get("last_workout_date") if isinstance(raw.get("last_workout_date"), str) else None,
            seen_workout_fingerprints=fps,
            last_weigh_in_ts=raw.get("last_weigh_in_ts") if isinstance(raw.get("last_weigh_in_ts"), str) else None,
            last_photo_date=raw.get("last_photo_date") if isinstance(raw.get("last_photo_date"), str) else None,
        )

    def prune_fingerprints(self, limit: int = MAX_FINGERPRINTS) -> None:
        if len(self.seen_workout_fingerprints) <= limit:
            return
        # Keys are prefixed with YYYY-MM-DD:, so lexicographic sort retains newest entries.
        keep = sorted(self.seen_workout_fingerprints.keys())[-limit:]
        self.seen_workout_fingerprints = {k: self.seen_workout_fingerprints[k] for k in keep}


@dataclass
class WithingsCursor:
    last_measured_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"last_measured_at": self.last_measured_at}

    @classmethod
    def from_dict(cls, raw: Any) -> WithingsCursor:
        if not isinstance(raw, dict):
            return cls()
        val = raw.get("last_measured_at")
        return cls(last_measured_at=val if isinstance(val, str) else None)


@dataclass
class SyncCursor:
    wodup: WodupCursor = field(default_factory=WodupCursor)
    withings: WithingsCursor = field(default_factory=WithingsCursor)
    last_submission: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": CURSOR_SCHEMA_VERSION,
            "wodup": self.wodup.to_dict(),
            "withings": self.withings.to_dict(),
            "last_submission": dict(self.last_submission) if isinstance(self.last_submission, dict) else None,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> SyncCursor:
        if not isinstance(raw, dict):
            return cls()
        last_sub = raw.get("last_submission")
        return cls(
            wodup=WodupCursor.from_dict(raw.get("wodup")),
            withings=WithingsCursor.from_dict(raw.get("withings")),
            last_submission=dict(last_sub) if isinstance(last_sub, dict) else None,
        )


def cursor_path(state_dir: Path) -> Path:
    return state_dir / "cursor.json"


def load_cursor(state_dir: Path) -> SyncCursor:
    path = cursor_path(state_dir)
    if not path.exists():
        return SyncCursor()
    data = json.loads(path.read_text(encoding="utf-8"))
    return SyncCursor.from_dict(data)


def save_cursor(state_dir: Path, cursor: SyncCursor) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        os.chmod(state_dir, 0o700)
    cursor.wodup.prune_fingerprints()
    path = cursor_path(state_dir)
    payload = (json.dumps(cursor.to_dict(), indent=2, sort_keys=True) + "\n").encode("utf-8")

    fd, tmp_name = tempfile.mkstemp(prefix=".cursor-", suffix=".tmp", dir=str(state_dir))
    tmp_path = Path(tmp_name)
    try:
        if os.name != "nt":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return path
