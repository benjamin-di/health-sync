"""Build identity metadata stamped at image build time."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BuildIdentity:
    name: str
    version: str
    source_revision: str


try:
    from ._build_meta import SOURCE_REVISION, VERSION
except ImportError:
    VERSION = "0.1.0"
    SOURCE_REVISION = "dev"

BUILD = BuildIdentity(name="health-sync", version=VERSION, source_revision=SOURCE_REVISION)
