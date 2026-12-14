#!/usr/bin/env bash
# K2 round trip — apply 019..022, then undo them 022..019, inside ONE
# transaction that ends in ROLLBACK.
#
# Why: the four .down.sql scripts are the rollback path K3 relies on, and they
# cannot be exercised on an un-applied database. Running up then down in a
# single transaction proves each down script executes against the schema its up
# script produced and that the two together return the database to the numbers
# it started with. Nothing is persisted.
#
#   services/forecast/lab/k2/roundtrip.sh
#
# Exit status is psql's; every statement runs under ON_ERROR_STOP.
set -euo pipefail

cd "$(dirname "$0")/../../../.."          # repository root

[[ -n "${DATABASE_URL:-}" ]] || { set -a; . ./.env; set +a; }

# The migration files carry their own BEGIN;/COMMIT;; this runner supplies one
# outer transaction, so exactly those two lines are removed from each file.
strip() { sed -e '/^BEGIN;[[:space:]]*$/d' -e '/^COMMIT;[[:space:]]*$/d' "$1"; }

tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT

{
    echo "\\set ON_ERROR_STOP on"
    echo "SET client_min_messages = warning;"
    echo "BEGIN;"

    echo "\\echo '== baseline'"
    echo "SELECT count(*) AS rows_before FROM market_intel.mandi_prices;"

    for n in 19 20 21 22; do
        f=$(ls db/migrations/0${n}_*.up.sql)
        echo "\\echo '== up $f'"
        strip "$f"
        echo ";"
    done

    echo "\\echo '== after up'"
    echo "SELECT count(*) AS rows_after_up FROM market_intel.mandi_prices;"
    echo "SELECT count(*) AS clean_cols_after_up FROM information_schema.columns"
    echo " WHERE table_schema = 'market_intel' AND table_name = 'v_mandi_prices_clean';"

    for n in 22 21 20 19; do
        f=$(ls db/migrations/0${n}_*.down.sql)
        echo "\\echo '== down $f'"
        strip "$f"
        echo ";"
    done

    echo "\\echo '== after down'"
    echo "SELECT count(*) AS rows_after_down FROM market_intel.mandi_prices;"
    echo "SELECT count(*) AS clean_cols_after_down FROM information_schema.columns"
    echo " WHERE table_schema = 'market_intel' AND table_name = 'v_mandi_prices_clean';"
    echo "SELECT to_regclass('market_intel.mandi_prices_dupe_archive')  AS dupe_archive,"
    echo "       to_regclass('market_intel.market_master')              AS market_master,"
    echo "       to_regclass('market_intel.market_alias')               AS market_alias,"
    echo "       to_regclass('market_intel.commodity_category')         AS commodity_category,"
    echo "       to_regclass('market_intel.commodity_master_added')     AS commodity_master_added,"
    echo "       to_regclass('market_intel.grade_group_map')            AS grade_group_map,"
    echo "       to_regclass('market_intel.ux_mandi_prices_business_key') AS ux_business_key;"
    echo "SELECT count(*) AS master_rows_added FROM public.commodity_master"
    echo " WHERE commodity_norm IN (public.fpi_norm('Avocado'),"
    echo "                          public.fpi_norm('Khandsari (Desi Khand)'),"
    echo "                          public.fpi_norm('Strawberry'));"
    echo "SELECT count(*) AS aliases_022 FROM public.commodity_alias"
    echo " WHERE match_rule = 'manual' AND raw_name IN"
    echo "       ('Avocado', 'Khandsari (Desi Khand)', 'Rayee', 'Strawberry');"

    echo "ROLLBACK;"
} > "$tmp"

psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "$tmp"
