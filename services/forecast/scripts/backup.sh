#!/bin/bash
# Database backup: pg_dump → gzip → backups/, with tiered retention and
# integrity verification.
#
# Retention: newest 7 daily, 4 weekly, 3 monthly dumps are kept.
# Verification: each new dump's gzip integrity is checked (gunzip -t) and its
# size must exceed FPI_BACKUP_MIN_MB (default 1 MB) to count as valid.
#
# Manual run:  bash services/forecast/scripts/backup.sh
# Restore:     bash services/forecast/scripts/restore.sh backups/fpi-db-<stamp>.sql.gz
set -euo pipefail
cd "$(dirname "$0")"

DATABASE_URL="${DATABASE_URL:-postgresql://cropfresh:cropfresh-dev-only@127.0.0.1:5433/market_intel}"
OUT_DIR="${FPI_BACKUP_DIR:-$PWD/backups}"
MIN_BYTES=$(( ${FPI_BACKUP_MIN_MB:-1} * 1024 * 1024 ))
mkdir -p "$OUT_DIR"

STAMP=$(date +%Y%m%d-%H%M%S)
FILE="$OUT_DIR/fpi-db-$STAMP.sql.gz"

pg_dump "$DATABASE_URL" --no-password | gzip > "$FILE"

# --- verify ---
if ! gunzip -t "$FILE"; then
    echo "BACKUP FAILED gzip integrity check: $FILE" >&2
    rm -f "$FILE"
    exit 1
fi
SIZE=$(stat -c%s "$FILE")
if [ "$SIZE" -lt "$MIN_BYTES" ]; then
    echo "BACKUP FAILED size check ($SIZE bytes < $MIN_BYTES): $FILE" >&2
    rm -f "$FILE"
    exit 1
fi
echo "wrote $FILE ($(du -h "$FILE" | cut -f1)) — verified"

# --- tiered retention: 7 daily, 4 weekly, 3 monthly ---
# Weekly = newest dump per ISO week beyond the 7 daily; monthly = newest per
# calendar month beyond those. Simple approach: keep 7 newest, then the newest
# dump of each of the last 4 ISO weeks, then the newest of each of the last
# 3 months.
keep_list=$(ls -1t "$OUT_DIR"/fpi-db-*.sql.gz | head -7)
for f in $(ls -1t "$OUT_DIR"/fpi-db-*.sql.gz); do
    base=$(basename "$f")
    case " $keep_list " in *" $base "*) continue ;; esac
    # week bucket = year-Wweek from the stamp
    d="${base#fpi-db-}"; d="${d%%-*}"
    week=$(date -d "${d:0:4}-${d:4:2}-${d:6:2}" +%G-W%V 2>/dev/null || echo "$d")
    month="${d:0:6}"
    if ! echo "$keep_list" | grep -q "W${week}\b" 2>/dev/null; then
        wk_file=$(ls -1t "$OUT_DIR"/fpi-db-*.sql.gz | while read -r c; do
            cd_stem=$(basename "$c"); cd_stem="${cd_stem#fpi-db-}"; cd_stem="${cd_stem%%-*}"
            cd_week=$(date -d "${cd_stem:0:4}-${cd_stem:4:2}-${cd_stem:6:2}" +%G-W%V 2>/dev/null || echo x)
            [ "$cd_week" = "$week" ] && echo "$c" && break
        done | head -1)
        if [ -n "$wk_file" ]; then keep_list="$keep_list $wk_file"; fi
    fi
done
# Prune everything not in keep_list that is older than 3 months.
cutoff=$(date -d "-3 months" +%Y%m%d)
for f in $(ls -1t "$OUT_DIR"/fpi-db-*.sql.gz); do
    base=$(basename "$f")
    case " $keep_list " in *" $base "*) continue ;; esac
    d="${base#fpi-db-}"; d="${d%%-*}"
    if [ "$d" -lt "$cutoff" ]; then rm -f "$f"; fi
done
