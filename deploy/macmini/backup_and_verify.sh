#!/usr/bin/env bash
# WAL-safe SQLite backup and automated Disaster Recovery restore drill (P0-14).
# Usage: ./deploy/macmini/backup_and_verify.sh [db-path] [backup-dir] [retention-days]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

DB_PATH="${1:-${REPO_ROOT}/data/signalloom.db}"
BACKUP_DIR="${2:-${REPO_ROOT}/backups}"
RETENTION_DAYS="${3:-14}"

if [ ! -f "${DB_PATH}" ]; then
  echo "ERROR: SQLite database not found at ${DB_PATH}" >&2
  exit 1
fi

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="${BACKUP_DIR}/signalloom-${STAMP}.db"

echo "[1/3] Creating WAL-safe online SQLite backup -> ${BACKUP_FILE}..."
python3 - "${DB_PATH}" "${BACKUP_FILE}" <<'PY'
import os
import sqlite3
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=30.0)
dst = sqlite3.connect(dst_path)
try:
    with dst:
        src.backup(dst, pages=256, sleep=0.05)
finally:
    dst.close()
    src.close()
os.chmod(dst_path, 0o600)
PY

# Back up optional AI provider config alongside DB (owner-only permissions)
DATA_DIR="$(dirname "${DB_PATH}")"
if [ -f "${DATA_DIR}/ai_providers.json" ]; then
  cp "${DATA_DIR}/ai_providers.json" "${BACKUP_DIR}/ai_providers-${STAMP}.json"
  chmod 600 "${BACKUP_DIR}/ai_providers-${STAMP}.json"
fi

echo "[2/3] Running automated DR restore verification drill..."
DRILL_DIR="$(mktemp -d)"
trap 'rm -rf "${DRILL_DIR}"' EXIT
DRILL_DB="${DRILL_DIR}/restored.db"
cp "${BACKUP_FILE}" "${DRILL_DB}"

python3 - "${DRILL_DB}" <<'PY'
import sqlite3
import sys

db_path = sys.argv[1]
conn = sqlite3.connect(db_path)
try:
    integrity = conn.execute("PRAGMA integrity_check;").fetchone()[0]
    if integrity != "ok":
        raise SystemExit(f"DRILL FAILED: PRAGMA integrity_check returned {integrity!r}")

    required_tables = ("orders", "kill_switch", "db_identity", "strategy_schedules")
    existing = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
    }
    missing = [t for t in required_tables if t not in existing]
    if missing:
        raise SystemExit(f"DRILL FAILED: missing core tables {missing}")

    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t};").fetchone()[0] for t in required_tables}
    print(f"DR restore drill PASSED: integrity=ok counts={counts}")
finally:
    conn.close()
PY

echo "[3/3] Pruning backups older than ${RETENTION_DAYS} days..."
find "${BACKUP_DIR}" -maxdepth 1 -type f \( -name 'signalloom-*.db' -o -name 'ai_providers-*.json' \) -mtime +"${RETENTION_DAYS}" -delete

echo "Backup and DR verification complete: ${BACKUP_FILE}"
