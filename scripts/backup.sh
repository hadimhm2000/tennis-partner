#!/usr/bin/env bash
# پشتیبان‌گیری روزانه دیتابیس PostgreSQL (بخش ۲ سند) — در crontab سرور:
#   0 3 * * *  /srv/app/scripts/backup.sh >> /var/log/tennis-backup.log 2>&1
set -euo pipefail

CONTAINER="${1:-tennis-partner-db-1}"     # نام کانتینر دیتابیس
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
DIR="$(cd "$(dirname "$0")/.." && pwd)/backups"
mkdir -p "$DIR"

STAMP="$(date +%Y%m%d-%H%M%S)"
FILE="$DIR/tennis-$STAMP.sql.gz"

docker exec "$CONTAINER" pg_dump -U tennis tennis | gzip > "$FILE"
echo "[$(date)] backup: $FILE ($(du -h "$FILE" | cut -f1))"

# حذف پشتیبان‌های کهنه
find "$DIR" -name "tennis-*.sql.gz" -mtime "+$KEEP_DAYS" -delete
echo "[$(date)] old backups cleaned (older than $KEEP_DAYS days)"
