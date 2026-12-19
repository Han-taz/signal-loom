#!/usr/bin/env bash
# Idempotent deployment script for the home Mac Mini (Docker Compose over Tailscale).
# Usage: ./deploy/macmini/deploy.sh [image-tag]
set -euo pipefail

# Non-interactive macOS SSH shells omit /usr/local/bin and Homebrew/OrbStack paths.
export PATH="/usr/local/bin:/opt/homebrew/bin:${HOME}/.orbstack/bin:${PATH}"

TAG="${1:-latest}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

cd "${REPO_ROOT}"

if [ ! -f backend/.env ]; then
  echo "ERROR: backend/.env is missing on this host. Copy backend/.env.example and populate KIS keys first." >&2
  exit 1
fi

mkdir -p data

LOCK_DIR="${REPO_ROOT}/.deploy.lock"
if ! mkdir "${LOCK_DIR}" 2>/dev/null; then
  echo "ERROR: Another deployment is already in progress (${LOCK_DIR})." >&2
  exit 1
fi
trap 'rmdir "${LOCK_DIR}" 2>/dev/null || true' EXIT

echo "[1/4] Pulling SignalLoom images (tag=${TAG})..."
SIGNALLOOM_TAG="${TAG}" docker compose pull

echo "[2/4] Starting updated containers..."
SIGNALLOOM_TAG="${TAG}" docker compose up -d --remove-orphans

echo "[3/4] Waiting for backend health check..."
BACKEND_OK=false
for _ in $(seq 1 20); do
  if curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
    BACKEND_OK=true
    break
  fi
  sleep 2
done
if [ "${BACKEND_OK}" != "true" ]; then
  echo "ERROR: Backend did not become healthy within 40s. Check 'docker compose logs backend'." >&2
  exit 1
fi

echo "[4/4] Verifying frontend and /api/v1 proxy..."
FRONTEND_OK=false
for _ in $(seq 1 20); do
  if curl -fsS http://127.0.0.1:3000/ >/dev/null 2>&1 \
    && curl -fsS http://127.0.0.1:3000/api/v1/system/status >/dev/null 2>&1; then
    FRONTEND_OK=true
    break
  fi
  sleep 2
done
if [ "${FRONTEND_OK}" != "true" ]; then
  echo "ERROR: Frontend or API proxy did not become healthy within 40s. Check 'docker compose logs frontend'." >&2
  exit 1
fi

echo "SignalLoom backend + frontend + proxy healthy (tag=${TAG})."
