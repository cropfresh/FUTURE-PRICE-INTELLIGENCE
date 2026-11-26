-- Compatibility view: the curated table (market_intel.mandi_prices) exposed
-- with the old public.mandi_prices column names, so legacy tools/queries that
-- expect (commodity, mandi, state, ...) keep working against the curated data.
--   psql "postgres://cropfresh@127.0.0.1:5433/market_intel" \
--     -f scripts/sql/004_compatibility_view.sql
CREATE OR REPLACE VIEW public.mandi_prices_curated AS
SELECT commodity_name      AS commodity,
       market_name         AS mandi,
       state_name          AS state,
       district_name       AS district,
       variety,
       grade,
       arrival_date,
       min_price,
       max_price,
       modal_price,
       source_file         AS source,
       loaded_at           AS ingested_at
FROM market_intel.mandi_prices;
