# Agent Note: GHCR multi-arch images and Tailscale Mac Mini CD

Status: implemented

## Problem

Merging to `main` previously verified tests and optionally created a GitHub Release, but produced no deployable runtime artifacts and had no defined deployment target. An auto-trading platform requires reproducible container images for both open-source users (`amd64`/`arm64`) and a secure, controlled deployment path to the operator's home Mac Mini without exposing trading controls to the public internet or restarting live trading unexpectedly on every merge.

## Decision

1. **Multi-arch GHCR container pipeline (`.github/workflows/cd-release.yml`):** Every `main` merge and `v*.*.*` tag re-runs the full deterministic verification suite and builds/pushes `linux/amd64` + `linux/arm64` images for `backend` (`python:3.12-slim` + `uv`) and `frontend` (Next.js `standalone`) to `ghcr.io/han-taz/signal-loom-{backend,frontend}` tagged with `latest`, `sha-<7>`, and SemVer tags.
2. **Explicit deployment gate for Mac Mini over Tailscale:** `deploy-macmini` executes only on `v*.*.*` tags or explicit `workflow_dispatch(deploy_to_macmini=true)`, connecting via `tailscale/github-action@v3` and running `./deploy/macmini/deploy.sh <image-tag>` over SSH.
3. **Loopback-only container bindings:** `docker-compose.yml` binds ports `8000` and `3000` to `127.0.0.1` only, relying on Tailscale Serve for private HTTPS access and keeping `backend/.env` and SQLite `./data` strictly on the host filesystem.

## Alternatives considered

- **Auto-deploying to the Mac Mini on every `main` merge:** Rejected because unexpected container restarts during market hours can interrupt open-order monitoring or scheduled workflows; explicit tag or `workflow_dispatch` triggers keep production restarts operator-controlled.
- **Deploying to a public cloud PaaS (Fly.io / Railway / Render):** Rejected as primary target because KIS credentials and trading controls are safer on a private Tailnet host with zero recurring cloud cost, while multi-arch GHCR images still allow any user to deploy to a cloud VPS if desired.
- **Non-Docker `git pull` + `launchd` deployment:** Rejected because building Python/Node dependencies directly on the host introduces environment drift and prevents clean single-command image rollbacks (`./deploy/macmini/deploy.sh sha-<prev>`).

## Consequences

- **Bought:** Reproducible `arm64`/`amd64` GHCR artifacts on every `main` merge, zero-public-port Tailscale security, one-command immutable-tag rollbacks, and easy `docker compose up` onboarding for open-source users.
- **Cost:** `main` merges take ~2-4 minutes for multi-arch QEMU Docker builds in GitHub Actions (mitigated by GHA BuildKit layer caching), and enabling remote Mac Mini deploys requires setting 5 GitHub Actions secrets once ([docs/deployment.md](../../../../docs/deployment.md)).
