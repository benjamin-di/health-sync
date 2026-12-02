"""Configuration loading and strict private-key validation."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

AuthMode = Literal["private_key_jwt", "bearer"]
WeighInMode = Literal["non_withings", "all", "none"]

MAX_PRIVATE_KEY_BYTES = 16_384


class ConfigError(ValueError):
    """Invalid or incomplete workload configuration."""


@dataclass(frozen=True, slots=True)
class EndpointConfig:
    url: str
    scope: str


@dataclass(frozen=True, slots=True)
class SyncConfig:
    state_dir: Path
    auth_mode: AuthMode
    oidc_issuer: str | None
    client_id: str | None
    private_key_file: Path | None
    bearer_token: str | None
    wodup: EndpointConfig | None
    withings: EndpointConfig | None
    wiki: EndpointConfig | None
    wiki_slug: str
    wiki_folder: str
    wiki_instructions: str
    include_wodup_weigh_ins: WeighInMode
    initial_lookback_days: int
    overlap_days: int
    heartbeat_url: str | None
    request_timeout_s: float

    def validate_for_run(self, *, seed_cursor_only: bool = False) -> None:
        if self.wodup is None and self.withings is None:
            raise ConfigError(
                "At least one source endpoint (HEALTH_SYNC_WODUP_URL or HEALTH_SYNC_WITHINGS_URL) is required."
            )
        if not seed_cursor_only and self.wiki is None:
            raise ConfigError("HEALTH_SYNC_WIKI_URL is required unless --seed-cursor-only is set.")
        if self.auth_mode == "private_key_jwt":
            if not self.oidc_issuer or not self.client_id or self.private_key_file is None:
                raise ConfigError(
                    "private_key_jwt auth requires HEALTH_SYNC_OIDC_ISSUER, "
                    "HEALTH_SYNC_CLIENT_ID, and HEALTH_SYNC_PRIVATE_KEY_FILE."
                )
        elif self.auth_mode == "bearer":
            if not self.bearer_token:
                raise ConfigError("bearer auth requires HEALTH_SYNC_BEARER_TOKEN.")
        else:
            raise ConfigError(f"Unsupported auth mode: {self.auth_mode!r}")


def _clean_env(name: str) -> str | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped or None


def _parse_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = _clean_env(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if value < minimum or value > maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}")
    return value


def _parse_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = _clean_env(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number") from exc
    if value < minimum or value > maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}")
    return value


def load_config() -> SyncConfig:
    state_dir = Path(_clean_env("HEALTH_SYNC_STATE_DIR") or "/state")
    raw_auth = (_clean_env("HEALTH_SYNC_AUTH_MODE") or "private_key_jwt").lower()
    if raw_auth not in ("private_key_jwt", "bearer"):
        raise ConfigError(f"HEALTH_SYNC_AUTH_MODE must be 'private_key_jwt' or 'bearer', got {raw_auth!r}")
    auth_mode: AuthMode = raw_auth  # type: ignore[assignment]

    raw_weigh_ins = (_clean_env("HEALTH_SYNC_INCLUDE_WODUP_WEIGH_INS") or "non_withings").lower()
    if raw_weigh_ins not in ("non_withings", "all", "none"):
        raise ConfigError("HEALTH_SYNC_INCLUDE_WODUP_WEIGH_INS must be 'non_withings', 'all', or 'none'")
    weigh_in_mode: WeighInMode = raw_weigh_ins  # type: ignore[assignment]

    wodup_url = _clean_env("HEALTH_SYNC_WODUP_URL")
    withings_url = _clean_env("HEALTH_SYNC_WITHINGS_URL")
    wiki_url = _clean_env("HEALTH_SYNC_WIKI_URL")

    key_raw = _clean_env("HEALTH_SYNC_PRIVATE_KEY_FILE")
    key_file = Path(key_raw) if key_raw else None

    return SyncConfig(
        state_dir=state_dir,
        auth_mode=auth_mode,
        oidc_issuer=_clean_env("HEALTH_SYNC_OIDC_ISSUER"),
        client_id=_clean_env("HEALTH_SYNC_CLIENT_ID"),
        private_key_file=key_file,
        bearer_token=_clean_env("HEALTH_SYNC_BEARER_TOKEN"),
        wodup=EndpointConfig(wodup_url, _clean_env("HEALTH_SYNC_WODUP_SCOPE") or "wodup:use") if wodup_url else None,
        withings=(
            EndpointConfig(withings_url, _clean_env("HEALTH_SYNC_WITHINGS_SCOPE") or "withings:use")
            if withings_url
            else None
        ),
        wiki=EndpointConfig(wiki_url, _clean_env("HEALTH_SYNC_WIKI_SCOPE") or "wiki:access") if wiki_url else None,
        wiki_slug=_clean_env("HEALTH_SYNC_WIKI_SLUG") or "health",
        wiki_folder=_clean_env("HEALTH_SYNC_WIKI_FOLDER") or "raw/fitness",
        wiki_instructions=_clean_env("HEALTH_SYNC_WIKI_INSTRUCTIONS")
        or (
            "Incremental fitness and body-composition sync bundle. Update the relevant training log and "
            "body-composition tracking pages, deduplicating any overlapping entries and preserving existing notes."
        ),
        include_wodup_weigh_ins=weigh_in_mode,
        initial_lookback_days=_parse_int("HEALTH_SYNC_INITIAL_LOOKBACK_DAYS", 7, minimum=1, maximum=365),
        overlap_days=_parse_int("HEALTH_SYNC_OVERLAP_DAYS", 3, minimum=0, maximum=30),
        heartbeat_url=_clean_env("HEALTH_SYNC_HEARTBEAT_URL"),
        request_timeout_s=_parse_float("HEALTH_SYNC_REQUEST_TIMEOUT_S", 60.0, minimum=5.0, maximum=300.0),
    )


def read_private_key_strict(path: Path) -> str:
    """Read a PEM private key only if it is an owned regular 0600 file (no symlinks)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ConfigError(f"Cannot open private key file {path}: {exc.strerror or exc}") from exc

    owned_fd = True
    try:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode):
            raise ConfigError(f"Private key path {path} must be a regular file")
        if hasattr(os, "getuid") and meta.st_uid != os.getuid():
            raise ConfigError(f"Private key file {path} must be owned by current uid")
        if os.name != "nt" and stat.S_IMODE(meta.st_mode) != 0o600:
            raise ConfigError(f"Private key file {path} must have mode 0600")
        if meta.st_size <= 0 or meta.st_size > MAX_PRIVATE_KEY_BYTES:
            raise ConfigError(f"Private key file {path} size must be 1..{MAX_PRIVATE_KEY_BYTES} bytes")
        owned_fd = False
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            content = handle.read()
    finally:
        if owned_fd:
            os.close(fd)
    if "PRIVATE KEY" not in content:
        raise ConfigError(f"Private key file {path} does not appear to contain a PEM private key")
    return content
