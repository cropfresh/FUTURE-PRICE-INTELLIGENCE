-- 030_grade_group_td2_faq.up.sql — the missing member of an existing family.
--
-- grade_group_map already groups the FAQ grades of tur dal: td 1(faq) and
-- td 3(faq) -> faq_local; td 4(non-faq), td 5(non-faq) -> non_faq. The 2026-09
-- backfill stored one row of "TD 2 (FAQ)" (2026-09-17, 1 row), whose fpi_norm()
-- is td 2(faq), and that spelling had no group — so
-- test_every_grade_in_prices_has_a_group is red until the map knows it.
-- One row, no price data touched; idempotent.
\set ON_ERROR_STOP on

BEGIN;

INSERT INTO market_intel.grade_group_map (grade_norm, grade_group, note)
VALUES ('td 2(faq)', 'faq_local',
        'TD 2 (FAQ): FAQ grade of tur dal; same family as td 1(faq)/td 3(faq) (030)')
ON CONFLICT (grade_norm) DO NOTHING;

COMMIT;
