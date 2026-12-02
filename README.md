# health-sync

Deterministic, zero-LLM incremental sync workload that pulls new workouts, weigh-ins, and progress photo metadata from **WodUp MCP** and body measurements from **Withings MCP**, then submits a single atomic bundle to **Wiki Hub** (`wiki_ingest`).

## Why

- **Exact cursor state (`cursor.json`, mode `0600`)** — tracks workout canonical fingerprints over a configurable overlap window (catching coach edits or late weight updates without duplicating unchanged sessions) and exact UTC timestamps for Withings readings.
- **True zero-cost no-op** — if nothing changed since the last run, `wiki_ingest` is never called.
- **Single atomic bundle** — when both sources have new data, submits one `wiki_ingest` bundle with a deterministic `submission_id` so retries are idempotent and wiki pages update together in one commit.
- **Least-privilege authentication** — supports OAuth 2.0 `private_key_jwt` (via `fastmcp`'s `PrivateKeyJWTOAuthProvider`, enforcing an owned `0600` regular PEM key file with `O_NOFOLLOW`) or bearer token auth.
- **Partial-failure resilience** — if one source's session expires, the other still syncs and the process exits with code `2` (and pings `<HEARTBEAT_URL>/fail` if configured) without advancing the failed source's cursor.

## Usage

```bash
# First-time adoption when your wiki is already up to date (initializes cursor.json without ingesting):
health-sync run --seed-cursor-only

# Dry run (shows computed deltas, no wiki_ingest, no cursor write):
health-sync run --dry-run

# Normal incremental sync:
health-sync run

# Inspect cursor & non-secret config:
health-sync status
```

## Configuration

| Variable | Default | Description |
|---|---|---|
| `HEALTH_SYNC_STATE_DIR` | `/state` | Writable `0700` state directory for `cursor.json` |
| `HEALTH_SYNC_AUTH_MODE` | `private_key_jwt` | `private_key_jwt` or `bearer` |
| `HEALTH_SYNC_OIDC_ISSUER` | — | OIDC issuer URL (for `private_key_jwt`) |
| `HEALTH_SYNC_CLIENT_ID` | — | OIDC client ID (for `private_key_jwt`) |
| `HEALTH_SYNC_PRIVATE_KEY_FILE` | — | Path to owned `0600` PEM private key |
| `HEALTH_SYNC_BEARER_TOKEN` | — | Bearer token (only when `auth_mode=bearer`) |
| `HEALTH_SYNC_WODUP_URL` | — | WodUp MCP endpoint URL (optional) |
| `HEALTH_SYNC_WODUP_SCOPE` | `wodup:use` | OAuth scope for WodUp MCP |
| `HEALTH_SYNC_WITHINGS_URL` | — | Withings MCP endpoint URL (optional) |
| `HEALTH_SYNC_WITHINGS_SCOPE` | `withings:use` | OAuth scope for Withings MCP |
| `HEALTH_SYNC_WIKI_URL` | — | Wiki Hub MCP endpoint URL |
| `HEALTH_SYNC_WIKI_SCOPE` | `wiki:access` | OAuth scope for Wiki Hub MCP |
| `HEALTH_SYNC_WIKI_SLUG` | `health` | Target wiki slug |
| `HEALTH_SYNC_WIKI_FOLDER` | `raw/fitness` | Target folder under `raw/` |
| `HEALTH_SYNC_WIKI_INSTRUCTIONS` | *(generic)* | Optional filing instructions for `wiki_ingest` |
| `HEALTH_SYNC_INCLUDE_WODUP_WEIGH_INS` | `non_withings` | `non_withings`, `all`, or `none` |
| `HEALTH_SYNC_INITIAL_LOOKBACK_DAYS` | `7` | Lookback window when `cursor.json` is empty |
| `HEALTH_SYNC_OVERLAP_DAYS` | `3` | Overlap days for detecting edits to recent workouts |
| `HEALTH_SYNC_HEARTBEAT_URL` | — | Optional Healthchecks ping URL |

## Exit Codes

- `0` — all configured sources synced cleanly (including no-op).
- `1` — configuration error or unexpected transport/ingest failure.
- `2` — one or more sources reported expired authentication (healthy sources still synced).

## Development

```bash
make lock
make check
```

## License

MIT
