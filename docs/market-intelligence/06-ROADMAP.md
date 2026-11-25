# FUTURE PRICE INTELLIGENCE — ROADMAP

**Project:** CropFresh Agritech Pvt Ltd
**Module:** Market Intelligence
**Version:** 1.0
**Date:** 2026-11-19
**STATUS:** IN PROGRESS — Phases 0–5 implemented (see phase notes for verified numbers)
**LAST UPDATED:** 2026-11-20
**STATUS EVIDENCE:** Phase 5 verified 2026-11-20 by exercising `POST /admin/amic/bulletin` and `POST /admin/amic/forecast` end-to-end against the dev DB (see PLAN.md §5 for the full evidence line).

---

## Phase 0 — Setup (this ticket's first step)
Docker Compose stack, schema, empty ingestion stubs. Done when `docker compose up` runs and tables exist.

## Phase 1 — Data ingestion
`mandi-daily` (data.gov.in) + `ncdex-eod` (bhavcopy) with idempotent upserts. Backfill as much history as data.gov.in exposes. Done when ≥ 90 days of history stored for launch commodities.

## Phase 2 — Baseline forecasting
SARIMA/ETS per pair; store forecasts with CI; MLflow tracking; daily evaluation loop. Done when forecasts + accuracy numbers are served by the API. **Benchmark: AMIC's reported 86.54–96.38% accuracy.**

## Phase 3 — Dashboard v1
All four pages (current/history, forecast, futures, accuracy), mobile-first, freshness labels, stale flagging. Done when acceptance criteria in FPI-001 pass.

## Phase 4 — Model improvement ✅ (2026-11-19)
LightGBM with lag (1/2/3/7/14/28d) + rolling + calendar features added to the ladder (`app/forecasting/engine.py`, min 90d history). Walk-forward harness (`scripts/backtest.py`) compares all four models per series. Verified: 349 series with ≥90d history; baseline best-model MAPE 16.23% vs 12% AMIC benchmark (gate passed); with LightGBM in the ladder overall best-model MAPE 15.95%, LightGBM winning 41/200 tested series. Ladder still short of the 12% target — binding constraint is stale data (backfill of recent months required), not model choice.

## Phase 5 — AMIC integration — implemented (2026-11-20)
Bulletin upload + manual keying of verified seasonal forecasts (11 crops, no perishables). PDF auto-parsing deferred. Evidence: `POST /admin/amic/bulletin` and `POST /admin/amic/forecast` live in `services/forecast/app/amic.py` + `main.py`; ledger table `amic_keyed_forecasts` in `db/init/001_schema.sql`; end-to-end verified 2026-11-20 (upload → key → public `/api/v1/forecasts` read showed `model='angrau-amic'`; idempotent re-key and crop-guard 422 confirmed; test rows then deleted).

## Phase 6 — Platform integration
Mount the forecast service behind the main CropFresh platform backend once that backend is defined; add token auth; expose price intelligence to other CropFresh modules (e.g. farmer sell-timing hints) — **this touches the 0% commission / 4–8% margin business model only as advisory data, never settlement logic.**

## Phase 7 (optional, gated) — Deep learning / weather features
TFT or similar only if Phase 4 plateaus and data volume justifies it.

---

## Document index

| Doc | Content |
|---|---|
| `docs/market-intelligence/01-TECH-STACK.md` | Chosen stack, rationale, deferrals, deployment shape |
| `docs/market-intelligence/02-ARCHITECTURE.md` | Components, data flows, non-functionals |
| `docs/market-intelligence/03-DATA-MODEL.md` | Tables, indexes, cache keys, price-category mapping |
| `docs/market-intelligence/04-API-CONTRACT.md` | REST endpoints, error codes, conventions |
| `docs/market-intelligence/05-TICKET-FPI-001.md` | MVP ticket — **STATUS: Phases 0–4 implemented** |
| `docs/market-intelligence/06-ROADMAP.md` | This file — phases and index |
