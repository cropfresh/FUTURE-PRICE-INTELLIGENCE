-- 032 down — remove the reconciliation log (story 1.4).
\set ON_ERROR_STOP on

DROP TABLE IF EXISTS market_intel.reconciliation_log;
