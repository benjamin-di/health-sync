"""End-to-end synthetic tests for deterministic incremental sync."""

from __future__ import annotations

import base64
import json
from datetime import date
from pathlib import Path
from typing import Any

from health_sync.config import EndpointConfig, SyncConfig
from health_sync.cursor import load_cursor
from health_sync.mcp_client import MCPToolError
from health_sync.sync import run_sync


class FakeMCPCaller:
    def __init__(self, responses: dict[str, Any]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def call(self, endpoint: EndpointConfig, tool: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((endpoint.url, tool, arguments))
        val = self.responses.get(tool)
        if isinstance(val, Exception):
            raise val
        if callable(val):
            return val(arguments)
        return val


def _make_config(tmp_path: Path) -> SyncConfig:
    return SyncConfig(
        state_dir=tmp_path / "state",
        auth_mode="bearer",
        oidc_issuer=None,
        client_id=None,
        private_key_file=None,
        bearer_token="synthetic-token",
        wodup=EndpointConfig("https://mcp.example.com/wodup/mcp", "wodup:use"),
        withings=EndpointConfig("https://mcp.example.com/withings/mcp", "withings:use"),
        wiki=EndpointConfig("https://wiki.example.com/mcp", "wiki:access"),
        wiki_slug="health",
        wiki_folder="raw/fitness",
        wiki_instructions="Synthetic sync instructions.",
        include_wodup_weigh_ins="non_withings",
        initial_lookback_days=7,
        overlap_days=3,
        heartbeat_url=None,
        request_timeout_s=30.0,
    )


def _sample_responses() -> dict[str, Any]:
    return {
        "wodup_get_timeline": {
            "workouts": [
                {
                    "date": "2026-11-30",
                    "wod_id": "1001",
                    "name": "Strength A",
                    "results": [{"component": "A1", "load_kg": 100}],
                }
            ]
        },
        "wodup_get_weigh_ins": {
            "weigh_ins": [
                {"id": "w1", "taken_at": "2026-11-29T01:00:00Z", "weight": 80.1, "notes": "Withings"},
                {"id": "w2", "taken_at": "2026-11-30T04:00:00Z", "weight": 80.5, "notes": "GYM INBODY"},
            ]
        },
        "wodup_get_progress_photos": {
            "photos": [
                {"id": "p1", "taken_on": "2026-11-30", "angle": "front", "url": "https://bcdn.example.com/1.jpg"}
            ]
        },
        "withings_list_body_measures": {
            "count": 2,
            "records": [
                {"measured_at": "2026-11-29T00:30:00.000Z", "weight_kg": 80.1},
                {"measured_at": "2026-12-01T00:20:00.000Z", "weight_kg": 79.8},
            ],
        },
        "wiki_ingest": {"id": "job-abc123", "status": "queued"},
    }


async def test_first_sync_bundles_atomically_and_second_run_is_noop(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    caller = FakeMCPCaller(_sample_responses())

    rep1 = await run_sync(cfg, caller, today=date(2026, 12, 2))
    assert rep1.exit_code == 0
    assert rep1.ingested is True
    assert rep1.wiki_job_id == "job-abc123"
    assert rep1.bundle_name == "2026-12-02_weekly-fitness-sync"
    assert rep1.wodup_counts == {"workouts": 1, "results": 1, "weigh_ins": 1, "progress_photos": 1}
    assert rep1.withings_counts == {"records": 2}

    # Verify exactly 1 wiki_ingest call with primary + 1 attachment, and Withings weigh-in excluded from WodUp delta.
    ingest_calls = [c for c in caller.calls if c[1] == "wiki_ingest"]
    assert len(ingest_calls) == 1
    args = ingest_calls[0][2]
    assert args["wiki"] == "health"
    assert args["folder"] == "raw/fitness"
    assert args["bundle_name"] == "2026-12-02_weekly-fitness-sync"
    assert len(args["attachments"]) == 1
    wodup_decoded = json.loads(base64.b64decode(args["content_base64"]).decode("utf-8"))
    assert len(wodup_decoded["weigh_ins"]) == 1
    assert wodup_decoded["weigh_ins"][0]["notes"] == "GYM INBODY"

    # Second run with identical upstream data must be a strict zero-ingest no-op.
    caller2 = FakeMCPCaller(_sample_responses())
    rep2 = await run_sync(cfg, caller2, today=date(2026, 12, 2))
    assert rep2.exit_code == 0
    assert rep2.ingested is False
    assert rep2.wodup_counts == {"workouts": 0, "results": 0, "weigh_ins": 0, "progress_photos": 0}
    assert rep2.withings_counts == {"records": 0}
    assert not [c for c in caller2.calls if c[1] == "wiki_ingest"]


async def test_workout_edit_within_overlap_window_triggers_sync(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    caller1 = FakeMCPCaller(_sample_responses())
    await run_sync(cfg, caller1, today=date(2026, 12, 2))

    # Coach edits workout 1001 (adds a note / changes load) without changing the date.
    edited = _sample_responses()
    edited["wodup_get_timeline"]["workouts"][0]["results"][0]["load_kg"] = 105
    caller2 = FakeMCPCaller(edited)
    rep2 = await run_sync(cfg, caller2, today=date(2026, 12, 3))
    assert rep2.exit_code == 0
    assert rep2.ingested is True
    assert rep2.wodup_counts["workouts"] == 1
    assert rep2.withings_counts["records"] == 0
    # Single source -> no bundle_name / attachments.
    ingest_args = [c[2] for c in caller2.calls if c[1] == "wiki_ingest"][0]
    assert "attachments" not in ingest_args


async def test_partial_auth_failure_still_syncs_healthy_source_and_exits_2(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    responses = _sample_responses()
    responses["wodup_get_timeline"] = MCPToolError("session_expired", auth_expired=True)
    caller = FakeMCPCaller(responses)

    rep = await run_sync(cfg, caller, today=date(2026, 12, 2))
    assert rep.exit_code == 2
    assert "wodup" in rep.auth_errors
    assert rep.ingested is True
    assert rep.withings_counts == {"records": 2}

    cur = load_cursor(cfg.state_dir)
    assert cur.wodup.last_workout_date is None
    assert cur.withings.last_measured_at == "2026-12-01T00:20:00.000Z"


async def test_wiki_ingest_failure_does_not_advance_cursors(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    responses = _sample_responses()
    responses["wiki_ingest"] = MCPToolError("upstream 503", auth_expired=False)
    caller = FakeMCPCaller(responses)

    rep = await run_sync(cfg, caller, today=date(2026, 12, 2))
    assert rep.exit_code == 1
    assert rep.ingested is False
    assert "wiki" in rep.errors

    cur = load_cursor(cfg.state_dir)
    assert cur.wodup.last_workout_date is None
    assert cur.withings.last_measured_at is None


async def test_seed_cursor_only_saves_watermarks_without_ingesting(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    caller = FakeMCPCaller(_sample_responses())

    rep = await run_sync(cfg, caller, seed_cursor_only=True, today=date(2026, 12, 2))
    assert rep.exit_code == 0
    assert rep.ingested is False
    assert not [c for c in caller.calls if c[1] == "wiki_ingest"]

    cur = load_cursor(cfg.state_dir)
    assert cur.wodup.last_workout_date == "2026-11-30"
    assert cur.withings.last_measured_at == "2026-12-01T00:20:00.000Z"
