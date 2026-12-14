-- 030_grade_group_td2_faq.down.sql — removes exactly the row the up file adds.
\set ON_ERROR_STOP on

BEGIN;

DELETE FROM market_intel.grade_group_map
 WHERE grade_norm = 'td 2(faq)' AND grade_group = 'faq_local';

COMMIT;
