#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p backups
STAMP=$(date +%Y%m%d-%H%M%S)
docker compose exec -T app python - <<PYEOF
import sqlite3
src = sqlite3.connect('/data/erp.db')
dst = sqlite3.connect('/data/backup-$STAMP.db')
src.backup(dst); dst.close(); src.close()
PYEOF
docker compose cp "app:/data/backup-$STAMP.db" "backups/erp-$STAMP.db"
docker compose exec -T app rm -f "/data/backup-$STAMP.db"
# ৩০ দিনের পুরোনো Backup মুছুন
find backups -name 'erp-*.db' -mtime +30 -delete
echo "Backup হয়েছে: backups/erp-$STAMP.db"
