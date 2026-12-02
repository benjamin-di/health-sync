"""Tests for configuration loading and strict private-key file validation."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from health_sync.config import ConfigError, load_config, read_private_key_strict


def test_read_private_key_strict_rejects_bad_mode_and_symlink(tmp_path: Path) -> None:
    key_file = tmp_path / "key.pem"
    key_file.write_text("-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n", encoding="utf-8")
    os.chmod(key_file, 0o644)

    with pytest.raises(ConfigError, match="mode 0600"):
        read_private_key_strict(key_file)

    os.chmod(key_file, 0o600)
    assert "BEGIN PRIVATE KEY" in read_private_key_strict(key_file)

    link = tmp_path / "key-link.pem"
    link.symlink_to(key_file)
    with pytest.raises(ConfigError, match="Cannot open private key"):
        read_private_key_strict(link)


def test_read_private_key_strict_rejects_non_pem(tmp_path: Path) -> None:
    bad = tmp_path / "bad.pem"
    bad.write_text("not a key", encoding="utf-8")
    os.chmod(bad, 0o600)
    with pytest.raises(ConfigError, match="PEM private key"):
        read_private_key_strict(bad)


def test_load_config_validation(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for k in list(os.environ):
        if k.startswith("HEALTH_SYNC_"):
            monkeypatch.delenv(k, raising=False)

    monkeypatch.setenv("HEALTH_SYNC_STATE_DIR", str(tmp_path))
    cfg = load_config()
    with pytest.raises(ConfigError, match="At least one source endpoint"):
        cfg.validate_for_run()

    monkeypatch.setenv("HEALTH_SYNC_WODUP_URL", "https://mcp.example.com/wodup/mcp")
    cfg = load_config()
    with pytest.raises(ConfigError, match="HEALTH_SYNC_WIKI_URL"):
        cfg.validate_for_run()

    # seed_cursor_only does not require wiki URL, still requires auth.
    with pytest.raises(ConfigError, match="private_key_jwt auth requires"):
        cfg.validate_for_run(seed_cursor_only=True)

    monkeypatch.setenv("HEALTH_SYNC_AUTH_MODE", "bearer")
    monkeypatch.setenv("HEALTH_SYNC_BEARER_TOKEN", "test-token")
    cfg = load_config()
    cfg.validate_for_run(seed_cursor_only=True)
