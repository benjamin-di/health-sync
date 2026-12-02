"""Deterministic MCP-to-Wiki incremental sync workload."""

from __future__ import annotations

from .build_identity import BUILD

__version__ = BUILD.version

__all__ = ["BUILD", "__version__"]
