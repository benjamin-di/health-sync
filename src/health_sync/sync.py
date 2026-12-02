"""Core deterministic incremental sync engine for WodUp + Withings -> Wiki Hub."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx

from . import __version__
from .config import SyncConfig, WeighInMode
from .cursor import SyncCursor, load_cursor, save_cursor
from .mcp_client import MCPCaller, MCPToolError


@dataclass
class SourceDelta:
    source: str
    filename: str
    payload: dict[str, Any]
    item_counts: dict[str, int]


@dataclass
class SyncReport:
    synced_at: str
    dry_run: bool
    seed_cursor_only: bool
    wodup_counts: dict[str, int] = field(default_factory=dict)
    withings_counts: dict[str, int] = field(default_factory=dict)
    auth_errors: dict[str, str] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    ingested: bool = False
    bundle_name: str | None = None
    submission_id: str | None = None
    wiki_job_id: str | None = None

    @property
    def exit_code(self) -> int:
        if self.errors:
            return 1
        if self.auth_errors:
            return 2
        return 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "synced_at": self.synced_at,
            "dry_run": self.dry_run,
            "seed_cursor_only": self.seed_cursor_only,
            "wodup": self.wodup_counts,
            "withings": self.withings_counts,
            "ingested": self.ingested,
            "bundle_name": self.bundle_name,
            "submission_id": self.submission_id,
            "wiki_job_id": self.wiki_job_id,
            "auth_errors": self.auth_errors,
            "errors": self.errors,
            "exit_code": self.exit_code,
        }


def canonical_json_bytes(obj: Any) -> bytes:
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)).encode("utf-8")


def workout_key(workout: dict[str, Any]) -> str:
    w_date = str(workout.get("date") or "unknown")
    w_id = str(workout.get("wod_id") or workout.get("id") or workout.get("name") or "unnamed")
    return f"{w_date}:{w_id}"


def workout_fingerprint(workout: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json_bytes(workout)).hexdigest()[:16]


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _is_withings_mirrored_weigh_in(entry: dict[str, Any]) -> bool:
    for field_name in ("notes", "source", "device"):
        val = entry.get(field_name)
        if isinstance(val, str) and "withings" in val.lower():
            return True
    return False


def _filter_wodup_weigh_ins(
    items: list[dict[str, Any]],
    *,
    last_ts: datetime | None,
    mode: WeighInMode,
) -> tuple[list[dict[str, Any]], str | None]:
    if mode == "none":
        return [], None
    kept: list[dict[str, Any]] = []
    max_dt = last_ts
    max_raw: str | None = None
    for item in items:
        if not isinstance(item, dict):
            continue
        if mode == "non_withings" and _is_withings_mirrored_weigh_in(item):
            continue
        raw_ts = item.get("taken_at") or item.get("takenAt") or item.get("date")
        dt = _parse_iso_utc(str(raw_ts) if raw_ts is not None else None)
        if dt is not None and (last_ts is None or dt > last_ts):
            kept.append(item)
            if max_dt is None or dt > max_dt:
                max_dt = dt
                max_raw = dt.isoformat().replace("+00:00", "Z")
    return kept, max_raw


def _filter_wodup_photos(
    items: list[dict[str, Any]],
    *,
    last_photo_date: str | None,
) -> tuple[list[dict[str, Any]], str | None]:
    kept: list[dict[str, Any]] = []
    max_date = last_photo_date
    for item in items:
        if not isinstance(item, dict):
            continue
        taken_on = item.get("taken_on") or item.get("takenOn")
        if not isinstance(taken_on, str) or not taken_on:
            continue
        if last_photo_date is None or taken_on > last_photo_date:
            kept.append(item)
            if max_date is None or taken_on > max_date:
                max_date = taken_on
    return kept, max_date


async def _collect_wodup(
    caller: MCPCaller,
    config: SyncConfig,
    cursor: SyncCursor,
    *,
    today: date,
    since_override: date | None,
) -> tuple[SourceDelta | None, dict[str, str], str | None, str | None, str | None]:
    assert config.wodup is not None
    if since_override is not None:
        window_start = since_override
    elif cursor.wodup.last_workout_date:
        last_d = date.fromisoformat(cursor.wodup.last_workout_date)
        window_start = last_d - timedelta(days=config.overlap_days)
    else:
        window_start = today - timedelta(days=config.initial_lookback_days)

    timeline = await caller.call(
        config.wodup,
        "wodup_get_timeline",
        {
            "start_date": window_start.isoformat(),
            "end_date": today.isoformat(),
            "response_format": "detailed",
            "limit": 100,
        },
    )
    workouts_raw = list((timeline.get("workouts") if isinstance(timeline, dict) else None) or [])

    new_or_changed_workouts: list[dict[str, Any]] = []
    updated_fps = dict(cursor.wodup.seen_workout_fingerprints)
    max_workout_date = cursor.wodup.last_workout_date

    for w in workouts_raw:
        if not isinstance(w, dict):
            continue
        key = workout_key(w)
        fp = workout_fingerprint(w)
        if updated_fps.get(key) != fp:
            new_or_changed_workouts.append(w)
            updated_fps[key] = fp
        w_date = w.get("date")
        if isinstance(w_date, str) and len(w_date) == 10 and (max_workout_date is None or w_date > max_workout_date):
            max_workout_date = w_date

    weigh_ins_resp = await caller.call(config.wodup, "wodup_get_weigh_ins", {"limit": 50})
    weigh_ins_raw = list((weigh_ins_resp.get("weigh_ins") if isinstance(weigh_ins_resp, dict) else None) or [])
    last_wi_dt = _parse_iso_utc(cursor.wodup.last_weigh_in_ts)
    if since_override is not None and last_wi_dt is None:
        last_wi_dt = datetime(since_override.year, since_override.month, since_override.day, tzinfo=UTC)
    new_weigh_ins, max_wi_ts = _filter_wodup_weigh_ins(
        weigh_ins_raw, last_ts=last_wi_dt, mode=config.include_wodup_weigh_ins
    )

    photos_resp = await caller.call(config.wodup, "wodup_get_progress_photos", {"limit": 50})
    photos_raw = list((photos_resp.get("photos") if isinstance(photos_resp, dict) else None) or [])
    photo_floor = cursor.wodup.last_photo_date or (since_override.isoformat() if since_override else None)
    new_photos, max_photo_date = _filter_wodup_photos(photos_raw, last_photo_date=photo_floor)

    total_results = sum(len(w.get("results") or []) for w in new_or_changed_workouts)
    counts = {
        "workouts": len(new_or_changed_workouts),
        "results": total_results,
        "weigh_ins": len(new_weigh_ins),
        "progress_photos": len(new_photos),
    }

    if not any(counts.values()):
        return None, updated_fps, max_workout_date, max_wi_ts or cursor.wodup.last_weigh_in_ts, max_photo_date

    payload: dict[str, Any] = {
        "schema_version": 1,
        "source": "wodup",
        "exporter": f"health-sync/{__version__}",
        "window": {"start_date": window_start.isoformat(), "end_date": today.isoformat()},
        "counts": counts,
        "workouts": new_or_changed_workouts,
        "weigh_ins": new_weigh_ins,
        "progress_photos": new_photos,
    }
    delta = SourceDelta(
        source="wodup",
        filename=f"{today.isoformat()}_wodup-delta.json",
        payload=payload,
        item_counts=counts,
    )
    return delta, updated_fps, max_workout_date, max_wi_ts or cursor.wodup.last_weigh_in_ts, max_photo_date


async def _collect_withings(
    caller: MCPCaller,
    config: SyncConfig,
    cursor: SyncCursor,
    *,
    today: date,
    since_override: date | None,
) -> tuple[SourceDelta | None, str | None]:
    assert config.withings is not None
    last_dt = _parse_iso_utc(cursor.withings.last_measured_at)
    if since_override is not None:
        after_date = since_override.isoformat()
    elif last_dt is not None:
        after_date = last_dt.date().isoformat()
    else:
        after_date = (today - timedelta(days=config.initial_lookback_days)).isoformat()

    resp = await caller.call(
        config.withings,
        "withings_list_body_measures",
        {
            "after": after_date,
            "all_pages": True,
            "limit": 100,
            "response_format": "json",
        },
    )
    records_raw = list((resp.get("records") if isinstance(resp, dict) else None) or [])

    new_records: list[dict[str, Any]] = []
    max_dt = last_dt
    max_raw = cursor.withings.last_measured_at

    for rec in records_raw:
        if not isinstance(rec, dict):
            continue
        raw_ts = rec.get("measured_at") or rec.get("date")
        dt = _parse_iso_utc(str(raw_ts) if raw_ts is not None else None)
        if dt is None:
            continue
        if last_dt is None or dt > last_dt:
            new_records.append(rec)
            if max_dt is None or dt > max_dt:
                max_dt = dt
                max_raw = str(raw_ts)

    if not new_records:
        return None, max_raw

    payload: dict[str, Any] = {
        "schema_version": 1,
        "source": "withings",
        "exporter": f"health-sync/{__version__}",
        "after": after_date,
        "count": len(new_records),
        "records": new_records,
    }
    delta = SourceDelta(
        source="withings",
        filename=f"{today.isoformat()}_withings-delta.json",
        payload=payload,
        item_counts={"records": len(new_records)},
    )
    return delta, max_raw


async def _ping_heartbeat(url: str, *, ok: bool) -> None:
    target = url.rstrip("/") if ok else f"{url.rstrip('/')}/fail"
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        await client.get(target)


async def run_sync(
    config: SyncConfig,
    caller: MCPCaller,
    *,
    dry_run: bool = False,
    since_override: date | None = None,
    seed_cursor_only: bool = False,
    today: date | None = None,
) -> SyncReport:
    config.validate_for_run(seed_cursor_only=seed_cursor_only)
    now_utc = datetime.now(UTC)
    run_day = today or now_utc.date()
    report = SyncReport(
        synced_at=now_utc.isoformat().replace("+00:00", "Z"),
        dry_run=dry_run,
        seed_cursor_only=seed_cursor_only,
    )

    cursor = load_cursor(config.state_dir)
    deltas: list[SourceDelta] = []

    pending_wodup: tuple[dict[str, str], str | None, str | None, str | None] | None = None
    pending_withings_ts: str | None = None

    if config.wodup is not None:
        try:
            wodup_delta, fps, max_w_date, max_wi_ts, max_photo_date = await _collect_wodup(
                caller, config, cursor, today=run_day, since_override=since_override
            )
            pending_wodup = (fps, max_w_date, max_wi_ts, max_photo_date)
            if wodup_delta is not None:
                report.wodup_counts = wodup_delta.item_counts
                deltas.append(wodup_delta)
            else:
                report.wodup_counts = {"workouts": 0, "results": 0, "weigh_ins": 0, "progress_photos": 0}
        except MCPToolError as exc:
            if exc.auth_expired:
                report.auth_errors["wodup"] = str(exc)
            else:
                report.errors["wodup"] = str(exc)
        except Exception as exc:
            report.errors["wodup"] = f"{type(exc).__name__}: {exc}"

    if config.withings is not None:
        try:
            withings_delta, max_measured_at = await _collect_withings(
                caller, config, cursor, today=run_day, since_override=since_override
            )
            pending_withings_ts = max_measured_at
            if withings_delta is not None:
                report.withings_counts = withings_delta.item_counts
                deltas.append(withings_delta)
            else:
                report.withings_counts = {"records": 0}
        except MCPToolError as exc:
            if exc.auth_expired:
                report.auth_errors["withings"] = str(exc)
            else:
                report.errors["withings"] = str(exc)
        except Exception as exc:
            report.errors["withings"] = f"{type(exc).__name__}: {exc}"

    if deltas and not dry_run and not seed_cursor_only:
        assert config.wiki is not None
        bundle_bytes = canonical_json_bytes([{"filename": d.filename, "payload": d.payload} for d in deltas])
        payload_sha = hashlib.sha256(bundle_bytes).hexdigest()
        submission_id = f"health-sync-{payload_sha[:24]}"
        bundle_name = f"{run_day.isoformat()}_weekly-fitness-sync" if len(deltas) > 1 else None

        primary = deltas[0]
        primary_b64 = base64.b64encode((json.dumps(primary.payload, indent=2) + "\n").encode("utf-8")).decode("ascii")
        attachments = [
            {
                "filename": d.filename,
                "content_base64": base64.b64encode((json.dumps(d.payload, indent=2) + "\n").encode("utf-8")).decode(
                    "ascii"
                ),
            }
            for d in deltas[1:]
        ]

        ingest_args: dict[str, Any] = {
            "wiki": config.wiki_slug,
            "folder": config.wiki_folder,
            "filename": primary.filename,
            "content_base64": primary_b64,
            "instructions": config.wiki_instructions,
            "submission_id": submission_id,
        }
        if attachments:
            ingest_args["attachments"] = attachments
            ingest_args["bundle_name"] = bundle_name

        try:
            ingest_resp = await caller.call(config.wiki, "wiki_ingest", ingest_args)
            report.ingested = True
            report.bundle_name = bundle_name
            report.submission_id = submission_id
            if isinstance(ingest_resp, dict):
                job_id = ingest_resp.get("id") or ingest_resp.get("job_id")
                report.wiki_job_id = str(job_id) if job_id else None
            cursor.last_submission = {
                "submitted_at": report.synced_at,
                "bundle_name": bundle_name or primary.filename,
                "submission_id": submission_id,
                "job_id": report.wiki_job_id,
                "payload_sha256": payload_sha,
            }
        except MCPToolError as exc:
            if exc.auth_expired:
                report.auth_errors["wiki"] = str(exc)
            else:
                report.errors["wiki"] = str(exc)
            # Do not advance source cursors if wiki_ingest failed.
            pending_wodup = None
            pending_withings_ts = None
        except Exception as exc:
            report.errors["wiki"] = f"{type(exc).__name__}: {exc}"
            pending_wodup = None
            pending_withings_ts = None

    if not dry_run:
        changed_cursor = False
        if pending_wodup is not None:
            fps, max_w_date, max_wi_ts, max_photo_date = pending_wodup
            cursor.wodup.seen_workout_fingerprints = fps
            cursor.wodup.last_workout_date = max_w_date
            cursor.wodup.last_weigh_in_ts = max_wi_ts
            cursor.wodup.last_photo_date = max_photo_date
            changed_cursor = True
        if pending_withings_ts is not None:
            cursor.withings.last_measured_at = pending_withings_ts
            changed_cursor = True
        if changed_cursor or report.ingested:
            save_cursor(config.state_dir, cursor)

    if config.heartbeat_url and not dry_run and not seed_cursor_only:
        try:
            await _ping_heartbeat(config.heartbeat_url, ok=(report.exit_code == 0))
        except Exception:
            pass

    return report
