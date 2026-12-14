#!/usr/bin/env bash
# K2 dry run — apply db/migrations/019..022 inside ONE transaction and roll it
# back, twice, with the R1-R8 assertions between the passes.
#
# Nothing is persisted: the last statement is ROLLBACK, and the exit status is
# the psql exit status.
#
#   services/forecast/lab/k2/run_k2.sh            # all migrations + assertions
#   services/forecast/lab/k2/run_k2.sh 019 020    # a prefix, no assertions
#
# The .up.sql files carry their own BEGIN;/COMMIT; so they are safe to apply by
# hand; this runner strips exactly those two lines and supplies its own.
set -euo pipefail

cd "$(dirname "$0")/../../../.."          # repository root
here=services/forecast/lab/k2

[[ -n "${DATABASE_URL:-}" ]] || { set -a; . ./.env; set +a; }

mapfile -t all < <(ls db/migrations/0{19,20,21,22}_*.up.sql 2>/dev/null | sort)
files=()
if (( $# )); then
    for want in "$@"; do
        for f in "${all[@]}"; do [[ $f == db/migrations/${want}* ]] && files+=("$f"); done
    done
else
    files=("${all[@]}")
fi
(( ${#files[@]} )) || { echo "no migrations matched" >&2; exit 2; }

full=0
for f in "${files[@]}"; do [[ $f == *022_price_identity_view* ]] && full=1; done

printf 'dry-run migrations (%s):\n' "$([[ $full == 1 ]] && echo with || echo without) assertions"
printf '  %s\n' "${files[@]}"

tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
{
    echo 'SET client_min_messages = warning;'
    echo "SET work_mem = '512MB';"
    echo 'SET max_parallel_workers_per_gather = 4;'
    echo 'BEGIN;'
    echo '\echo == pass 1'
    for f in "${files[@]}"; do
        grep -vE '^(BEGIN|COMMIT);[[:space:]]*$' "$f"
        echo "\\echo   applied $f"
    done

    if [[ $full == 1 ]]; then
        echo "\\i $here/assertions.sql"
        echo "\\i $here/snapshot.sql"
        echo '\echo == pass 2 (idempotency)'
        for f in "${files[@]}"; do
            grep -vE '^(BEGIN|COMMIT);[[:space:]]*$' "$f"
        done
        echo "\\i $here/assertions.sql"
        echo "\\i $here/compare.sql"
    else
        echo '\echo == business-key duplicates'
        echo 'SELECT count(*) AS dup_keys FROM (SELECT 1 FROM market_intel.mandi_prices'
        echo '  GROUP BY state_name, district_name, market_name, arrival_date,'
        echo '           commodity_name, variety, grade HAVING count(*) > 1) d;'
    fi

    echo 'ROLLBACK;'
} > "$tmp"

exec psql "$DATABASE_URL" -X -v ON_ERROR_STOP=1 -f "$tmp"
