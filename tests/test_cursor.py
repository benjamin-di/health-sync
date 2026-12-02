"""Tests for atomic cursor persistence and fingerprint pruning."""

from __future__ import annotations

import stat
from pathlib import Path

from health_sync.cursor import SyncCursor, cursor_path, load_cursor, save_cursor


def test_cursor_roundtrip_and_permissions(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    cur = SyncCursor()
    cur.wodup.last_workout_date = "2026-11-30"
    cur.wodup.seen_workout_fingerprints["2026-11-30:101"] = "abcdef1234567890"
    cur.withings.last_measured_at = "2026-12-01T08:00:00Z"

    saved = save_cursor(state_dir, cur)
    assert saved == cursor_path(state_dir)
    assert stat.S_IMODE(state_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600

    loaded = load_cursor(state_dir)
    assert loaded.wodup.last_workout_date == "2026-11-30"
    assert loaded.wodup.seen_workout_fingerprints == {"2026-11-30:101": "abcdef1234567890"}
    assert loaded.withings.last_measured_at == "2026-12-01T08:00:00Z"


def test_cursor_fingerprint_pruning(tmp_path: Path) -> None:
    cur = SyncCursor()
    for i in range(600):
        cur.wodup.seen_workout_fingerprints[f"2026-01-{i:04d}:w"] = f"fp-{i}"
    save_cursor(tmp_path, cur)
    loaded = load_cursor(tmp_path)
    assert len(loaded.wodup.seen_workout_fingerprints) == 500
    assert "2026-01-0599:w" in loaded.wodup.seen_workout_fingerprints
    assert "2026-01-0000:w" not in loaded.wodup.seen_workout_fingerprints
