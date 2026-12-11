# Safe Webuzo Deployment & Persistent Data Separation Guide

## Why Git Pull Conflicts & Data Loss Happened
Previously, generated caches (`__pycache__/*.pyc`), logs (`logs/crm.log`), compiled `staticfiles/`, uploaded `media/`, `.env`, and SQLite databases (`master_db.sqlite3`, `tenant_dbs/*.sqlite3`) were tracked in Git.
Running the server modified those files on disk, causing `git pull origin main` to abort — and running `git stash` reverted database files back to an older Git commit.

## Permanent Fix Architecture
1. **Git tracks code only**: Python modules, templates, `static/` sources, Django `migrations/`, `requirements.txt`, and `deploy/` scripts.
2. **Server runtime data lives outside the Git repo**: Set `APP_DATA_DIR=/home/<USERNAME>/appdata/SR-CRM` in server `.env`:
   - `MASTER_DB_PATH` -> `/home/<USERNAME>/appdata/SR-CRM/databases/master_db.sqlite3`
   - `TENANT_DB_DIR` -> `/home/<USERNAME>/appdata/SR-CRM/databases/tenants/`
   - `MEDIA_ROOT` -> `/home/<USERNAME>/appdata/SR-CRM/media/`
   - `LOGS_DIR` -> `/home/<USERNAME>/appdata/SR-CRM/logs/`
   - `BACKUP_DIR` -> `/home/<USERNAME>/appdata/SR-CRM/backups/`
3. **Startup DB guards**: WSGI/ASGI startup (`config/wsgi.py`, `config/asgi.py`), `runserver`, and `ensure_tenant_connection()` verify SQLite files read-only before opening connections so a misconfigured path fails safely instead of letting SQLite silently create an empty `.sqlite3` file.

---

## One-Time Webuzo Server Cutover (Zero Data Loss)
Run this once via SSH on your Webuzo server (replace `bilal` with your hosting username):

```bash
cd /home/bilal/almuqaddas-hajj-2027
export APP_DATA_DIR=/home/bilal/appdata/SR-CRM
export PYTHON_BIN=/usr/local/apps/python3/bin/python3

# 1. Stop or pause your Webuzo Python app in the Webuzo Panel first so DB writes settle.

# 2. Download/copy the backup & separation script OR run sqlite3 backup first:
bash deploy/setup_persistent_data.sh
```

Wait: if your server still hasn't pulled `deploy/setup_persistent_data.sh` yet because `git pull` is currently blocked, run these exact safe commands on Webuzo BEFORE pulling:

```bash
cd /home/bilal/almuqaddas-hajj-2027

# A. Create external directories & verified SQLite backups BEFORE any git command
export APP_DATA_DIR=/home/bilal/appdata/SR-CRM
STAMP=$(date +%Y%m%d_%H%M%S)
mkdir -p "$APP_DATA_DIR/databases/tenants" "$APP_DATA_DIR/media" "$APP_DATA_DIR/logs" "$APP_DATA_DIR/backups/pre_pull_$STAMP/databases"

/usr/local/apps/python3/bin/python3 - <<'PY'
import os, shutil, sqlite3
from pathlib import Path

repo = Path('/home/bilal/almuqaddas-hajj-2027')
app_data = Path(os.environ['APP_DATA_DIR'])
bkp = sorted((app_data / 'backups').glob('pre_pull_*'))[-1]

def backup_and_copy(src: Path, bkp_dst: Path, live_dst: Path):
    if not src.exists():
        return
    for dst in (bkp_dst, live_dst):
        dst.parent.mkdir(parents=True, exist_ok=True)
        sc = sqlite3.connect(f'file:{src.as_posix()}?mode=ro', uri=True)
        dc = sqlite3.connect(str(dst))
        with dc:
            sc.backup(dc)
        assert dc.execute('PRAGMA integrity_check;').fetchone()[0] == 'ok'
        dc.close(); sc.close()
        print('Verified:', dst, dst.stat().st_size)

backup_and_copy(repo / 'master_db.sqlite3', bkp / 'databases/master_db.sqlite3', app_data / 'databases/master_db.sqlite3')
for td in (repo / 'tenant_dbs').glob('*.sqlite3'):
    backup_and_copy(td, bkp / 'databases' / td.name, app_data / 'databases/tenants' / td.name)

for m in (repo / 'media/private', repo / 'media'):
    if m.exists():
        shutil.copytree(m, app_data / 'media', dirs_exist_ok=True)
        break
shutil.copy2(repo / '.env', bkp / '.env.backup') if (repo / '.env').exists() else None
PY

# B. Update server .env to point permanently outside the repo
# Add line to /home/bilal/almuqaddas-hajj-2027/.env:
#   APP_DATA_DIR=/home/bilal/appdata/SR-CRM

# C. Untrack cached runtime files on Webuzo WITHOUT deleting files, then clean stale in-repo copies only AFTER verifying external copies
git rm --cached --ignore-unmatch master_db.sqlite3 db.sqlite3 .env
git rm -r --cached --ignore-unmatch tenant_dbs logs media staticfiles
find . -name '*.pyc' -o -name '__pycache__' | xargs -r git rm -r --cached --ignore-unmatch 2>/dev/null || true

# D. Pull latest code cleanly
git pull origin main

# E. Verify external DBs, run Master + Tenant migrations, collect static, check
/usr/local/apps/python3/bin/python3 manage.py verify_databases --strict-external --quick-check
/usr/local/apps/python3/bin/python3 manage.py migrate --noinput
/usr/local/apps/python3/bin/python3 manage.py migrate_tenants
/usr/local/apps/python3/bin/python3 manage.py collectstatic --noinput
```

Then restart your Python App in the Webuzo Panel.

---

## Ongoing Future Deployments
Every future release on Webuzo simply runs:
```bash
cd /home/bilal/almuqaddas-hajj-2027
PYTHON_BIN=/usr/local/apps/python3/bin/python3 bash deploy/deploy.sh
```

## Optional: Git History Cleanup Strategy (Historical Database Blobs)
Removing `.sqlite3` with `git rm --cached` protects all future commits and pulls without rewriting shared Git history.
If you later want to purge old SQLite blobs from past commits (`16d2358`, `bddec64`, etc.) to shrink `.git/` size:
1. Ensure all teammates/servers are synced and backed up first.
2. Run `git filter-repo --invert-paths --path master_db.sqlite3 --path db.sqlite3 --path tenant_dbs/ --path backups/legacy_pre_saas_db.sqlite3` on a fresh mirror clone.
3. Force-push (`git push --force --all`) and re-clone on Webuzo (pointing `.env` to `APP_DATA_DIR` so live server DBs remain untouched).
*Do not rewrite shared Git history unless you explicitly intend to force-push `origin/main`.*
