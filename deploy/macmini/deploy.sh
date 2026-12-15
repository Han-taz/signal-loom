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

echo "[1/3] Pulling SignalLoom images (tag=${TAG})..."
SIGNALLOOM_TAG="${TAG}" docker compose pull

echo "[2/3] Starting updated containers..."
SIGNALLOOM_TAG="${TAG}" docker compose up -d --remove-orphans

echo "[3/3] Waiting for backend health check..."
for i in $(seq 1 20); do
  if curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
    echo "SignalLoom backend healthy (tag=${TAG})."
    exit 0
  fi
  sleep 2
done

echo "ERROR: Backend did not become healthy within 40s. Check 'docker compose logs backend'." >&2
exit 1
