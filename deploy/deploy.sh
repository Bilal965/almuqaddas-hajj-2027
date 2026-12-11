#!/usr/bin/env bash
# Zero-data-loss deployment script for Webuzo / Linux production servers.
set -euo pipefail

APP_REPO="${APP_REPO:-$PWD}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
BRANCH="${BRANCH:-main}"

cd "${APP_REPO}"

echo "==> [1/7] Checking Git working tree cleanliness (never using destructive git stash)..."
if ! git diff --quiet || ! git diff --cached --quiet; then
    echo "ERROR: Tracked files have local modifications in ${APP_REPO}."
    echo "Resolve tracked changes safely before deploying (do NOT run git reset --hard)."
    git status --short
    exit 1
fi

echo "==> [2/7] Verifying configured Master & Tenant databases BEFORE code pull..."
"${PYTHON_BIN}" manage.py verify_databases --strict-external --quick-check

echo "==> [3/7] Backing up Master & Tenant SQLite databases prior to pull..."
"${PYTHON_BIN}" - <<'PY'
import datetime, os, sqlite3
from pathlib import Path
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()
from django.conf import settings

stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
dest_root = Path(settings.BACKUP_DIR) / f'pre_deploy_{stamp}'
dest_root.mkdir(parents=True, exist_ok=True)

def backup_sqlite(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    sc = sqlite3.connect(f'file:{src.resolve().as_posix()}?mode=ro', uri=True)
    dc = sqlite3.connect(str(dst))
    try:
        with dc:
            sc.backup(dc)
        qc = dc.execute('PRAGMA integrity_check;').fetchone()
        if not qc or qc[0] != 'ok':
            raise RuntimeError(f'Backup failed integrity_check: {dst}')
    finally:
        dc.close()
        sc.close()
    print(f'  Backup OK: {dst} ({dst.stat().st_size} bytes)')

master_cfg = settings.DATABASES['default']
if master_cfg['ENGINE'] == 'django.db.backends.sqlite3':
    backup_sqlite(Path(master_cfg['NAME']), dest_root / 'master_db.sqlite3')

for td in sorted(Path(settings.TENANT_DB_DIR).glob('*.sqlite3')):
    backup_sqlite(td, dest_root / 'tenants' / td.name)
PY

echo "==> [4/7] Pulling code updates fast-forward from origin/${BRANCH}..."
git pull --ff-only origin "${BRANCH}"

echo "==> [5/7] Running Master & Tenant database migrations..."
"${PYTHON_BIN}" manage.py migrate --noinput
"${PYTHON_BIN}" manage.py migrate_tenants --skip-backup

echo "==> [6/7] Verifying post-migration databases and staticfiles..."
"${PYTHON_BIN}" manage.py verify_databases --strict-external --quick-check
"${PYTHON_BIN}" manage.py collectstatic --noinput

echo "==> [7/7] Running Django deploy system checks..."
"${PYTHON_BIN}" manage.py check --deploy

echo "Deployment completed safely. Now restart the Python App in Webuzo."
