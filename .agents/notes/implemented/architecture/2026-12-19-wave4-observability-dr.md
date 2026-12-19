# Agent Note: Wave 4 24/7 Observability, Disaster Recovery, and Security Hardening

Status: implemented

## Problem

Running SignalLoom unattended on a home Mac Mini exposed five operational blind spots identified in the operational hardening audit (`P0-14`, `P1-12`..`P1-16`):
1. `GET /health` returned `200 ok` unconditionally, hiding dead scheduler loops or locked SQLite connections from Docker healthchecks.
2. Failed Mattermost/Telegram alerts during transient outages were logged and dropped permanently, and there was no external dead-man's switch heartbeat hook.
3. No WAL-safe SQLite backup or automated Disaster Recovery restore drill existed for `data/signalloom.db`, and high-frequency operational tables (`workflow_runs`, `schedule_claims`, `alert_outbox`) had no retention pruning.
4. `deploy/macmini/deploy.sh` had no automatic rollback to prior local container images if a newly deployed release failed readiness checks.
5. Backend `/api/v1/*` routes relied solely on the Tailscale network boundary without optional application-level bearer token authentication or sliding-window rate limits on sensitive POST endpoints.

## Decision

1. **Liveness vs. readiness probes (`P1-12`)**: Keep `/health` and `/health/live` fast; add `/health/ready` verifying `StateStore.ping()` and `StrategyScheduler.is_running` + heartbeat freshness (`<= max(60s, tick_seconds * 4)`), returning `503` when degraded. Point `docker-compose.yml` backend healthcheck and `deploy.sh` at `/health/ready`.
2. **Durable SQLite alert outbox & dead-man's switch (`P1-13`)**: Add `alert_outbox` table and `DurableOutboxNotifier` wrapping channel delivery with exponential-backoff retry drained by `StrategyScheduler`, plus optional `HEARTBEAT_PING_URL` outbound liveness ping.
3. **WAL-safe backup, DR drill, and retention pruning (`P0-14`, `P1-15`)**: Add `deploy/macmini/backup_and_verify.sh` using Python `sqlite3.Connection.backup()` followed by a temporary-directory `PRAGMA integrity_check` + core-table restore drill and age-based backup pruning. Add hourly `StateStore.prune_operational_history()` for operational tables while preserving all `orders` audit rows.
4. **Rollback-capable deployment (`P1-14`)**: Snapshot running container image IDs prior to `docker compose pull` / `up` in `deploy/macmini/deploy.sh` and automatically roll back to `:rollback` tags if `/health/ready` or frontend proxy verification fails.
5. **Optional API auth token & sensitive POST rate limiter (`P1-16`)**: Add `API_AUTH_TOKEN` (constant-time `hmac.compare_digest` check on `/api/v1/*`, forwarded automatically by Next.js `api-proxy.ts` via `SIGNALLOOM_API_AUTH_TOKEN`) and a configurable per-client sliding-window rate limit (`API_RATE_LIMIT_PER_MINUTE`) on order, kill-switch, copilot, and provider-test POST endpoints.

## Alternatives considered

- **Running `cp data/signalloom.db backups/` via cron**: Rejected because copying a live SQLite WAL file without the SQLite Online Backup API risks torn pages or missing WAL frames.
- **Requiring mandatory `API_AUTH_TOKEN` immediately without default opt-in**: Rejected to preserve backwards compatibility with existing Tailscale-only single-operator deployments; operators can enable `API_AUTH_TOKEN` in `.env` at any time without code changes.

## Consequences

- Docker automatically surfaces silent scheduler stalls or DB failures via `/health/ready`.
- Critical trading alerts survive transient Mattermost/network blips via SQLite outbox retries.
- Operators can schedule `deploy/macmini/backup_and_verify.sh` daily via cron/launchd with verified restore integrity.
- All Wave 4 controls are covered by `backend/tests/test_wave4_observability_dr.py`.
