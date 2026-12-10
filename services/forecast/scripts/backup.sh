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
# Keep the newest 7 dumps, then the newest dump of each of the last 4 ISO
# weeks, then the newest of each of the last 3 calendar months (at most 14).
# Arrays keep paths with spaces intact (the repo path contains one on the dev
# host); `for f in $(ls ...)` would split them.
mapfile -t sorted < <(ls -1t "$OUT_DIR"/fpi-db-*.sql.gz)
keep=("${sorted[@]:0:7}")

pick_buckets() {
    local kind="$1" max="$2" f base stamp bucket n=0
    local -a seen=()
    for f in "${sorted[@]}"; do
        base="${f##*/}"
        stamp="${base#fpi-db-}"; stamp="${stamp%%-*}"
        if [ "$kind" = "week" ]; then
            bucket=$(date -d "${stamp:0:4}-${stamp:4:2}-${stamp:6:2}" +%G-W%V 2>/dev/null || echo "$stamp")
        else
            bucket="${stamp:0:6}"
        fi
        local dup=0 s
        for s in "${seen[@]}"; do
            [ "$s" = "$bucket" ] && dup=1 && break
        done
        [ "$dup" -eq 1 ] && continue
        seen+=("$bucket")
        keep+=("$f")
        n=$((n + 1))
        [ "$n" -ge "$max" ] && break
    done
    return 0
}
pick_buckets week 4
pick_buckets month 3

for f in "${sorted[@]}"; do
    kept=0
    for k in "${keep[@]}"; do
        [ "$f" = "$k" ] && kept=1 && break
    done
    [ "$kept" -eq 1 ] && continue
    rm -f -- "$f"
done
