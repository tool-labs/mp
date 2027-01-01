#!/bin/bash
# Daily public SQL dump. May run again after a failure (retry in toolforge_jobs.yaml)
# and does nothing if today's dump already exists and looks complete.
# The table mentor_auth (password hashes) is never included, mentees_recentchanges only
# without its rows (30 days copy of the wiki; may contain what was hidden there later).
set -euo pipefail

DB="s51391__mp"
OUTPUT_DIR="$HOME/public_html/sql-dumps"
OUTPUT_FILE="$OUTPUT_DIR/wpmp-$(date +%F).sql.bz2"
TMP_FILE="$OUTPUT_FILE.tmp"
MIN_SIZE=100000

if [ -f "$OUTPUT_FILE" ] && [ "$(stat -c %s "$OUTPUT_FILE")" -ge "$MIN_SIZE" ]; then
  exit 0
fi

trap 'rm -f "$TMP_FILE"' EXIT
dump() {
  mariadb-dump --defaults-file="$HOME/replica.my.cnf" --host=tools.db.svc.wikimedia.cloud --single-transaction "$@"
}
{
  dump --ignore-table="$DB.mentor_auth" --ignore-table="$DB.mentees_recentchanges" "$DB"
  dump --no-data "$DB" mentees_recentchanges
} | bzip2 > "$TMP_FILE"

SIZE=$(stat -c %s "$TMP_FILE")
if [ "$SIZE" -lt "$MIN_SIZE" ]; then
  echo "Dump too small ($SIZE bytes), not published" >&2
  exit 1
fi
mv "$TMP_FILE" "$OUTPUT_FILE"
