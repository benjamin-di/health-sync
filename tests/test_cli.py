"""CLI smoke tests for health, status, and config error exit codes."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from health_sync.cli import main


def test_cli_health_and_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for k in list(os.environ):
        if k.startswith("HEALTH_SYNC_"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HEALTH_SYNC_STATE_DIR", str(tmp_path / "state"))

    assert main(["health"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True

    assert main(["status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["wiki"]["slug"] == "health"
    assert status["cursor"]["schema_version"] == 1

    # run with no endpoints returns exit 1 cleanly.
    assert main(["run"]) == 1
    err = json.loads(capsys.readouterr().err)
    assert err["error"] == "config_error"
