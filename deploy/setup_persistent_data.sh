#!/usr/bin/env bash
# One-time safe migration on Webuzo to separate persistent runtime data outside the Git repository.
# Never deletes or overwrites active databases; creates and verifies consistent SQLite backups first.
set -euo pipefail

APP_REPO="${APP_REPO:-$PWD}"
USERNAME="${USERNAME:-$(whoami)}"
APP_DATA_DIR="${APP_DATA_DIR:-/home/${USERNAME}/appdata/SR-CRM}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

STAMP="$(date +%Y%m%d_%H%M%S)"
BACKUP_DIR="${APP_DATA_DIR}/backups/pre_separation_${STAMP}"
DB_DIR="${APP_DATA_DIR}/databases"
TENANT_DIR="${DB_DIR}/tenants"
MEDIA_DST="${APP_DATA_DIR}/media"
LOGS_DST="${APP_DATA_DIR}/logs"

echo "==> [1/5] Preparing external persistent directories under: ${APP_DATA_DIR}"
mkdir -p "${BACKUP_DIR}/databases" "${BACKUP_DIR}/media" "${TENANT_DIR}" "${MEDIA_DST}" "${LOGS_DST}"

export APP_REPO BACKUP_DIR DB_DIR TENANT_DIR
echo "==> [2/5] Creating verified SQLite backups + migrating DBs via sqlite3.backup() API..."
"${PYTHON_BIN}" - <<'PY'
import os, shutil, sqlite3
from pathlib import Path

repo = Path(os.environ['APP_REPO']).resolve()
backup_root = Path(os.environ['BACKUP_DIR']).resolve()
db_dir = Path(os.environ['DB_DIR']).resolve()
tenant_dir = Path(os.environ['TENANT_DIR']).resolve()

def safe_sqlite_copy(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(f'file:{src.resolve().as_posix()}?mode=ro', uri=True)
    dst_conn = sqlite3.connect(str(dst))
    try:
        with dst_conn:
            src_conn.backup(dst_conn)
        qc = dst_conn.execute('PRAGMA integrity_check;').fetchone()
        if not qc or qc[0] != 'ok':
            raise RuntimeError(f'Integrity check failed for {dst}: {qc}')
    finally:
        dst_conn.close()
        src_conn.close()
    print(f'  OK: {src.name} -> {dst} ({dst.stat().st_size} bytes, integrity=ok)')

master_src = repo / 'master_db.sqlite3'
if master_src.exists():
    safe_sqlite_copy(master_src, backup_root / 'databases' / 'master_db.sqlite3')
    if not (db_dir / 'master_db.sqlite3').exists():
        safe_sqlite_copy(master_src, db_dir / 'master_db.sqlite3')
    else:
        print(f'  SKIP copy: {db_dir / "master_db.sqlite3"} already exists (preserved).')

for td in sorted((repo / 'tenant_dbs').glob('*.sqlite3')) if (repo / 'tenant_dbs').exists() else []:
    safe_sqlite_copy(td, backup_root / 'databases' / td.name)
    target = tenant_dir / td.name
    if not target.exists():
        safe_sqlite_copy(td, target)
    else:
        print(f'  SKIP copy: {target} already exists (preserved).')

media_src = repo / 'media' / 'private'
if not media_src.exists():
    media_src = repo / 'media'
if media_src.exists():
    shutil.copytree(media_src, backup_root / 'media', dirs_exist_ok=True)
    shutil.copytree(media_src, Path(os.environ['APP_DATA_DIR']) / 'media', dirs_exist_ok=True)
    print(f'  OK: Media backed up and copied to {os.environ["APP_DATA_DIR"]}/media')

env_src = repo / '.env'
if env_src.exists():
    shutil.copy2(env_src, backup_root / '.env.backup')
    print(f'  OK: .env backed up to {backup_root / ".env.backup"}')
PY

echo "==> [3/5] Untracking local runtime files in repo index (preserving files on disk)..."
cd "${APP_REPO}"
git rm --cached --ignore-unmatch master_db.sqlite3 db.sqlite3 .env >/dev/null 2>&1 || true
git rm -r --cached --ignore-unmatch tenant_dbs logs media staticfiles >/dev/null 2>&1 || true

echo "==> [4/5] Next: Set APP_DATA_DIR=${APP_DATA_DIR} inside ${APP_REPO}/.env"
echo "==> [5/5] Then pull safely: git pull --ff-only origin main && ${PYTHON_BIN} manage.py verify_databases --strict-external"
