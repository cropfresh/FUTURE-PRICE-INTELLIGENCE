#!/usr/bin/env bash
# CropFresh FPI — restore the production snapshot into market_intel, then
# enforce the district-inclusive business key.
#
# On the VM, after pg18-abs.sh:
#   sudo -u postgres bash deploy/nirvana/restore-fpi.sh /srv/incoming/fpi-live.dump
#
# The dump is produced on the source cluster with:
#   pg_dump -Fc -Z6 -d market_intel -f fpi-live-$(date +%Y%m%d).dump
set -euo pipefail

DUMP="${1:-}"
DB_NAME="${FPI_DB_NAME:-market_intel}"
DB_ROLE="${FPI_DB_ROLE:-cropfresh}"
JOBS="${RESTORE_JOBS:-4}"

die() { echo "ERROR: $*" >&2; exit 1; }
log() { echo "==> $*"; }

[ -n "$DUMP" ] || die "usage: $0 <dump-file>"
[ -r "$DUMP" ] || die "cannot read $DUMP"
command -v pg_restore >/dev/null || die "pg_restore not found"

PSQL="psql -v ON_ERROR_STOP=1 -d $DB_NAME"

log "dump: $DUMP ($(du -h "$DUMP" | cut -f1))"
log "target: $($PSQL -Atc 'select version()')"

# Refuse to restore over a non-empty database: this is a one-shot load.
# to_regclass first: a CASE cannot guard a reference to a missing relation,
# because the whole statement is parsed before it is evaluated.
ROWS=0
if [ "$($PSQL -Atc "select to_regclass('market_intel.mandi_prices') is not null")" = "t" ]; then
  ROWS="$($PSQL -Atc 'select count(*) from market_intel.mandi_prices')"
fi
[ "$ROWS" = "0" ] || die "market_intel.mandi_prices already holds $ROWS rows; refusing to double-load"

log "restoring (jobs=$JOBS) ..."
pg_restore -d "$DB_NAME" --no-owner --no-privileges --exit-on-error -j "$JOBS" "$DUMP"

# ------------------------------------------------- district business key --
# The source table carries no uniqueness on the business key; the live cluster
# holds a handful of duplicate groups. Dedupe them (keep one row per key), then
# enforce the key so ingestion cannot reintroduce duplicates.
log "deduplicating on (state_name, district_name, market_name, arrival_date, commodity_name, variety, grade)"
$PSQL <<'SQL'
WITH dup AS (
  SELECT state_name, district_name, market_name, arrival_date,
         commodity_name, variety, grade, min(ctid) AS keep
  FROM market_intel.mandi_prices
  GROUP BY 1,2,3,4,5,6,7
  HAVING count(*) > 1
)
DELETE FROM market_intel.mandi_prices t
USING dup d
WHERE (t.state_name, t.district_name, t.market_name, t.arrival_date,
       t.commodity_name, t.variety, t.grade)
    = (d.state_name, d.district_name, d.market_name, d.arrival_date,
       d.commodity_name, d.variety, d.grade)
  AND t.ctid <> d.keep;
SQL

# NULLS NOT DISTINCT: a NULL variety/grade is one value, not a free pass.
log "creating unique business-key index"
$PSQL -c "CREATE UNIQUE INDEX IF NOT EXISTS ux_mandi_prices_business_key
          ON market_intel.mandi_prices
             (state_name, district_name, market_name, arrival_date,
              commodity_name, variety, grade)
          NULLS NOT DISTINCT"

log "analyzing"
$PSQL -c "ANALYZE market_intel.mandi_prices"

log "verification"
$PSQL -f "$(dirname "$0")/verify-db.sql"
