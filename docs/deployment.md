# Deployment Guide (GHCR + Home Mac Mini over Tailscale)

SignalLoom ships multi-architecture (`linux/amd64`, `linux/arm64`) Docker images to GitHub Container Registry (GHCR) and deploys to a self-hosted Apple Silicon Mac Mini over Tailscale.

## CD trigger policy

| Trigger | `verify-release-candidate` | `build-and-push-images` (GHCR) | `publish-release` | `deploy-macmini` |
|---|---|---|---|---|
| Push / merge to `main` | Yes | Yes (`latest`, `sha-<7>`) | No | **No** (manual or tag only) |
| Tag `vX.Y.Z` on `main` | Yes | Yes (`latest`, `sha-<7>`, `vX.Y.Z`) | Yes | Yes |
| Manual `workflow_dispatch` | Yes | Yes | If `release_tag` set | If `deploy_to_macmini=true` |

Plain merges into `main` never restart a running trading host unexpectedly. Production updates happen only when explicitly requested via `workflow_dispatch` or a SemVer release tag.

## Published GHCR images

- `ghcr.io/han-taz/signal-loom-backend` (FastAPI + KISAdapter + SQLite WAL in `/app/data`)
- `ghcr.io/han-taz/signal-loom-frontend` (Next.js standalone production server on port `3000`)

Both containers bind `127.0.0.1` only in [docker-compose.yml](../docker-compose.yml) so trading controls are never exposed directly to the public internet.

## Mac Mini one-time host setup

1. Clone the repository on the Mac Mini (e.g., `~/signal-loom`) and create `backend/.env` from `backend/.env.example` with `TRADING_MODE=paper` (or explicitly opted-in `live`) and `MATTERMOST_WEBHOOK_URL`.
2. Ensure Docker / OrbStack is running and logged into GHCR if packages are private (`docker login ghcr.io`).
3. Expose the local dashboard privately inside your Tailnet using Tailscale Serve (pick an unused port such as `8444` if `443` is already serving Mattermost):
   ```sh
   tailscale serve --bg --https=8444 http://127.0.0.1:3000
   ```
   The Next.js frontend proxies `/api/v1/*` server-side to `BACKEND_INTERNAL_URL` (`http://backend:8000` inside Compose), so remote Tailnet browsers work over a single HTTPS origin without CORS or mixed-content issues.
4. Test a manual deployment locally on the Mac Mini:
   ```sh
   ./deploy/macmini/deploy.sh latest
   ```

## GitHub Actions secrets & variables (for automated Mac Mini deploy)

Configure these in **GitHub Repository Settings -> Secrets and variables -> Actions**:

| Name | Kind | Purpose |
|---|---|---|
| `TS_OAUTH_CLIENT_ID` | Secret | Tailscale OAuth client ID (authorized for `tag:ci`) |
| `TS_OAUTH_SECRET` | Secret | Tailscale OAuth client secret |
| `MACMINI_SSH_HOST` | Secret | Mac Mini Tailscale MagicDNS hostname (e.g., `macmini-home.tail...ts.net`) |
| `MACMINI_SSH_USER` | Secret | SSH username on the Mac Mini |
| `MACMINI_SSH_PRIVATE_KEY` | Secret | Dedicated Ed25519 private key authorized on the Mac Mini |
| `MACMINI_DEPLOY_DIR` | Secret (optional) | Repo directory on the Mac Mini (default `~/signal-loom`) |
| `FRONTEND_API_BASE_URL` | Variable (optional) | Public/Tailnet API URL baked into the Next.js frontend image |

## Upgrade

Run these on the Mac Mini, in the repository directory:

1. `./deploy/macmini/backup_and_verify.sh` copies the database and proves that the copy opens. Note its path.
2. `docker tag ghcr.io/han-taz/signal-loom-backend:sha-<current> ghcr.io/han-taz/signal-loom-backend:pre-<new>`, and the same for `-frontend`, so that the current version stays on this host.
3. `docker compose stop backend`. A version before the desktop redesign does not know the lease, so both must not run at once.
4. `git pull --ff-only`, then `./deploy/macmini/deploy.sh sha-<new>`. It returns to the previous images when the health checks fail.
5. Read 할 일 on 오늘. It lists the strategies whose settings the upgrade changed.

## Rollback

Every `main` commit publishes an immutable `sha-<7>` image tag (and every release publishes `vX.Y.Z`). Roll back on the Mac Mini in one command:

```sh
./deploy/macmini/deploy.sh sha-<previous-7-chars>
```

The first run after an upgrade reads the broker's order list back to each strategy's purchase, up to 89 days. A strategy whose purchase is older, or whose shares were sold outside the app, sells nothing of the doubtful part until the owner [says how many shares are left](subsystems/ownership.md#what-the-owner-is-told).

Older versions open the database of a newer one: new columns and tables are only added. Before you go back to `a1a4ff0` or earlier while strategies are active:

1. Pause every strategy with a `universe_rank` or `formula_condition` node. The old version refuses to run it, so its stops would not run. All others keep running.
2. Decide about each strategy that trades a stock you or another program also hold. The old version does not know "sell only shares this strategy bought" and sells the whole position. Pause it if that is not wanted.
3. Let open sales fill or cancel them. The old version does not follow them up.
4. Stop the running container before the other one starts. Two versions at once can send the same sale twice, because the old one does not know the lease.

`scripts/verify_rollback.py` proves that a strategy saved by the current version still runs and stops on `a1a4ff0`.
