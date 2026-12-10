#!/usr/bin/env bash
# CropFresh FPI — enforce backup retention for the Nirvana single-VM deploy.
#
# Usage:
#   ./deploy/nirvana/prune-backups.sh [BACKUP_DIR]
#
# Keeps the newest 7 dumps (daily), the newest dump of each of the last 4 ISO
# weeks, and the newest dump of each of the last 3 calendar months — at most
# 14 files. `services/forecast/scripts/backup.sh` only prunes dumps older than
# 3 months, which is too loose for a 100 GB boot volume; this wrapper makes
# the documented 7/4/3 retention real for the cloud deployment.
#
# Safe to run repeatedly. Only files matching fpi-db-*.sql.gz are touched.
set -euo pipefail

DIR="${1:-${FPI_BACKUP_DIR:-/opt/cropfresh/backups}}"

shopt -s nullglob
files=( "$DIR"/fpi-db-*.sql.gz )
if [ "${#files[@]}" -eq 0 ]; then
    echo "retention: no fpi-db-*.sql.gz files in $DIR"
    exit 0
fi

# Newest first. The filenames are generated locally, never user input.
mapfile -t sorted < <(ls -1t "${files[@]}")

declare -A keep=()
for f in "${sorted[@]:0:7}"; do
    keep["$f"]=1
done

pick_buckets() {
    local kind="$1" max="$2" f base stamp bucket
    local -A seen=()
    local n=0
    for f in "${sorted[@]}"; do
        base="${f##*/}"
        stamp="${base#fpi-db-}"
        stamp="${stamp%%-*}"
        if [ "$kind" = "week" ]; then
            bucket="$(date -d "${stamp:0:4}-${stamp:4:2}-${stamp:6:2}" +%G-W%V 2>/dev/null || echo "$stamp")"
        else
            bucket="${stamp:0:6}"
        fi
        [ -n "${seen[$bucket]:-}" ] && continue
        seen["$bucket"]=1
        keep["$f"]=1
        n=$((n + 1))
        [ "$n" -ge "$max" ] && break
    done
    return 0
}

pick_buckets week 4
pick_buckets month 3

removed=0
for f in "${sorted[@]}"; do
    [ -n "${keep[$f]:-}" ] && continue
    rm -f -- "$f"
    removed=$((removed + 1))
done

echo "retention: kept ${#keep[@]} of ${#files[@]}, removed $removed from $DIR"
