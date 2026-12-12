separate phase-wise prompts, one coding-agent session per phase. This prevents the agent from trying to rebuild the whole forecasting system in one pass and makes each result testable before you move forward. A sound ML workflow moves through data understanding, feature engineering, baseline modelling, backtesting, API serving, and production monitoring.
Phase roadmap
Phase	Goal	Output before next phase
0	Audit current system	Findings + approved plan
1	Data quality and commodity mapping	Clean modelling views + coverage report
2	Leakage-safe features	Feature pipeline + validation tests
3	Baselines	Naive and seasonal-naive benchmark results
4	Commodity-state models	Trained models + experiment results
5	Honest backtesting	Walk-forward leaderboard + approval list
6	Forecast API	Protected forecast/accuracy endpoints
7	Frontend	Crop + location + forecast UI
8	Admin API	Admin controls, jobs, audit logs
9	Production readiness	Monitoring, retraining, deployment plan

Use a fresh session for every phase, commit each phase separately, and do not begin the next phase until the prior phase’s tests and deliverables are verified.

-------------------------------------------------------------------------------------------------------------------------------------------------------
Phase 0 — Audit

text
TASK: Phase 0 — Audit the CropFresh Future Price Intelligence forecasting system.
Do not write production code or change database data in this phase.

PROJECT CONTEXT
- Project: CropFresh Future Price Intelligence (FPI)
- Backend: FastAPI
- Frontend: Next.js dashboard
- Database: PostgreSQL database market_intel
- Main price table: market_intel.mandi_prices
- Mandi coordinates: mandi_geo
- Data period: 2020 to current available date
- Ubuntu/Linux environment

OBJECTIVE
Understand the current forecasting system and create a precise implementation plan
for a commodity-specific, state-aware, seasonality-aware forecasting engine.

INSPECT
1. Read AGENTS.md, PLAN.md, README.md, and all docs related to forecasting,
   market intelligence, API, database, and testing.
2. Inspect the FastAPI app structure, routers, services, database models,
   forecast logic, training scripts, tests, and Docker setup.
3. Inspect the Next.js dashboard pages:
   - /forecast
   - /futures
   - /accuracy
   - Any admin pages
4. Inspect the database schema:
   - market_intel.mandi_prices
   - mandi_geo
   - commodity-related tables
   - mandi-related tables
   - forecast-related tables
   - model or experiment tables, if any
5. Identify existing forecast endpoints, accuracy calculations, model versions,
   ingestion jobs, and admin functionality.

ANALYZE
1. Identify how the current forecast is generated.
2. Identify whether it is commodity-specific, state-specific, mandi-specific,
   or global.
3. Identify whether the current accuracy metric is based on a real walk-forward
   backtest or a misleading/static calculation.
4. Identify all possible future-data leakage in the current pipeline.
5. Identify missing data sources:
   - arrivals
   - weather
   - crop calendar
   - festival calendar
   - state-level market information
6. Identify commodity-name inconsistencies, especially for Ragi/Finger Millet.
7. Identify data gaps by commodity, state, district, mandi, and year.
8. Identify performance risks in querying the 28-million-row price table.

DELIVERABLES
Create a Markdown report at:
docs/forecasting/PHASE_0_AUDIT.md

The report must include:
1. Current system architecture
2. Current forecast flow
3. Current database schema
4. Current API endpoints
5. Current frontend pages
6. Current accuracy methodology
7. Data-quality risks
8. Leakage risks
9. Missing features and data sources
10. Proposed target architecture
11. Proposed phase-by-phase implementation plan
12. Open questions
13. Risks and assumptions

RULES
- Do not modify application code.
- Do not run destructive database commands.
- Do not claim anything is complete without evidence.
- Show exact file paths and relevant code snippets.
- Ask clarifying questions only if a decision blocks the plan.

FINAL OUTPUT
Provide:
1. Summary of findings
2. File list inspected
3. Current gaps
4. Proposed phase plan
5. Recommended first implementation phase

-------------------------------------------------------------------------------------------------------------------------------------------------------

Phase 1 — Data foundation

text
TASK: Phase 1 — Build the data-quality, commodity-master, and mandi-master
foundation for CropFresh Future Price Intelligence.

Use the findings from docs/forecasting/PHASE_0_AUDIT.md.

PROJECT CONTEXT
- Database: PostgreSQL database market_intel
- Main table: market_intel.mandi_prices
- Coordinates table: mandi_geo
- Data period: 2020 to current available date
- Do not delete or destructively modify raw data.

OBJECTIVE
Create a reliable data foundation so forecasts can be trained separately for
each commodity and state, with mandi-level detail where data quality allows.

REQUIREMENTS
1. Create or update these tables/views:
   - commodity_master
   - mandi_master
   - state_master
   - district_master
   - commodity_mandi_data_quality
   - daily_mandi_price_aggregates

2. Ensure each commodity has a stable canonical name and ID.
   Example:
   - Ragi / Finger Millet must map to one canonical commodity.

3. Ensure each mandi has:
   - mandi_id
   - mandi_name
   - district
   - state
   - latitude
   - longitude
   - active status
   - data-quality status

4. Create data-quality checks for:
   - Missing dates
   - Duplicate records
   - Zero or negative prices
   - Extreme outliers
   - Missing modal/minimum/maximum prices
   - Inconsistent units
   - Inconsistent commodity names
   - Inconsistent mandi names
   - Stale data
   - Commodities with too little history

5. Create a daily aggregate table/view with:
   - commodity_id
   - state_id
   - district_id
   - mandi_id
   - price_date
   - min_price
   - max_price
   - modal_price
   - arrival_quantity, if available
   - observation_count
   - data_quality_score
   - is_outlier
   - is_stale

6. Optimize queries with appropriate indexes.
   Do not create unnecessary indexes without measuring query performance.

7. Create SQL or Python-based audit reports for:
   - Ragi in Karnataka
   - Tomato in Karnataka
   - Onion in Karnataka
   - Beans in Karnataka

8. For each commodity-state pair, report:
   - First date
   - Last date
   - Total observations
   - Missing-day percentage
   - Number of mandis
   - Number of active mandis
   - Latest available price date
   - Data-quality score

TESTING
1. Add tests for:
   - Commodity-name normalization
   - Duplicate detection
   - Outlier detection
   - Missing-date detection
   - Daily aggregation correctness
   - Ragi canonical mapping
   - Karnataka commodity coverage report

2. Run all tests and show actual results.

DELIVERABLES
1. SQL migrations or SQLAlchemy models
2. Data-quality pipeline
3. Daily aggregate pipeline
4. Coverage report
5. Updated documentation:
   docs/forecasting/PHASE_1_DATA_FOUNDATION.md

COMMITS
1. feat(data): add commodity and mandi master data
2. feat(data): add data-quality checks and daily aggregates
3. test: add data-quality and aggregation tests
4. docs: add Phase 1 data foundation report

Before coding, show:
- Current schema
- Proposed schema
- Proposed indexes
- Commodity-name mapping rules
- Data-quality rules
- Test plan

Then wait for approval.

-------------------------------------------------------------------------------------------------------------------------------------------------------

Phase 2 — Feature pipeline

text
TASK: Phase 2 — Build a leakage-safe feature pipeline for commodity-specific,
state-aware mandi-price forecasting.

Use the data foundation created in Phase 1.

PROJECT CONTEXT
- Forecast target: daily modal mandi price
- Minimum modelling unit: commodity + state
- Preferred modelling unit: commodity + state + mandi
- Database: PostgreSQL market_intel
- Data: 2020 to current available date
- Ubuntu/Linux environment

CRITICAL RULE
No future leakage is allowed.
Every feature must be computable using only data available before the forecast
issue date.

FEATURE REQUIREMENTS
Create a feature table keyed by:
commodity_id + state_id + district_id + mandi_id + price_date

Include:

A. Price-history features
- Lag 1, 3, 7, 14, 30, 90, and 365 days
- Rolling mean for 7, 14, 30, 90, and 365 days
- Rolling standard deviation
- Rolling minimum and maximum
- Price change percentage
- Momentum indicators
- Volatility indicators
- Days since last observation

B. Seasonality features
- Day of week
- Day of month
- Day of year
- Week of year
- Month
- Quarter
- Indian financial year
- Harvest-season indicator
- Sowing-season indicator
- Crop-specific marketing-window indicator
- Major Indian festival indicators
- State-specific festival indicators

C. Arrivals features, if available
- Current arrivals
- Lagged arrivals
- 7-day and 30-day arrival averages
- Arrival change
- Arrival volatility
- Missing-arrival indicator

D. Weather features, if available
- Rainfall
- Temperature
- Humidity
- Extreme-weather flags
- Correctly lagged weather variables
- Growing-season and harvest-window weather aggregates

E. Location features
- State
- District
- Mandi
- Regional cluster
- Distance-based neighbour signals, only using already-known historical prices

F. Market-structure features
- Variety
- Grade
- Mandi type
- Data completeness
- Data-freshness indicator

IMPLEMENTATION RULES
1. Use trailing windows only.
2. Do not use centered rolling windows.
3. Do not use full-dataset statistics.
4. Do not use future weather, future arrivals, or future prices.
5. Ensure train data always precedes validation and test data.
6. Handle missing data explicitly; do not silently fill future values.
7. Save feature definitions, transformations, and column metadata.
8. Make the feature pipeline reproducible.

TESTING
1. Add leakage tests:
   - A feature at date T must not use data after T.
   - Rolling features must use only trailing windows.
   - Lag features must use only earlier dates.
2. Add tests for:
   - Missing dates
   - Duplicate dates
   - Ragi Karnataka feature generation
   - Tomato Karnataka feature generation
   - Feature schema validation
   - Feature metadata persistence

DELIVERABLES
1. Feature-generation pipeline
2. Feature-store table or materialized view
3. Feature metadata documentation
4. Unit tests
5. Documentation:
   docs/forecasting/PHASE_2_FEATURE_PIPELINE.md

COMMITS
1. feat(features): add leakage-safe price-history features
2. feat(features): add seasonality and calendar features
3. feat(features): add arrivals and weather feature support
4. test: add feature leakage and validation tests
5. docs: add Phase 2 feature pipeline documentation

Before coding, show:
- Feature list
- Feature availability date for each feature
- Missing-data strategy
- Proposed table schema
- Test plan

Then wait for approval.

-------------------------------------------------------------------------------------------------------------------------------------------------------

Phase 3 — Baselines

text
TASK: Phase 3 — Implement honest baseline forecasts for CropFresh Future Price
Intelligence.

Use the leakage-safe feature pipeline from Phase 2.

OBJECTIVE
Create baseline forecasts that every future ML model must beat before it can be
approved for production.

BASELINES
Implement and evaluate:

1. Naive forecast
   - Next predicted price equals the latest observed price.

2. Seasonal naive forecast
   - For daily data, use the value from the same week in the previous year.
   - Also evaluate same-date-last-year where appropriate.

3. Moving-average forecast
   - 7-day moving average
   - 30-day moving average

4. Linear trend plus seasonality baseline
   - Use a simple statistical model suitable for daily mandi prices.

EVALUATION REQUIREMENTS
1. Use rolling-origin walk-forward backtesting.
2. Do not use random train-test splits.
3. Do not shuffle time-series rows.
4. Evaluate separately for:
   - 1-day horizon
   - 7-day horizon
   - 14-day horizon
   - 30-day horizon

5. Evaluate separately for:
   - Commodity
   - State
   - District
   - Mandi
   - Harvest versus non-harvest period
   - Data-availability tier

6. Calculate:
   - MAE
   - RMSE
   - MAPE
   - WAPE
   - Directional accuracy
   - Prediction-interval coverage, if applicable
   - Number of test observations
   - Data coverage

7. Save every prediction and actual value for auditability.

8. Generate a baseline leaderboard for:
   - Ragi + Karnataka
   - Tomato + Karnataka
   - Onion + Karnataka
   - Beans + Karnataka

DELIVERABLES
1. Baseline forecasting module
2. Walk-forward backtesting module
3. Metric-calculation module
4. Backtest result storage
5. CSV outputs:
   - predictions
   - actuals
   - metrics
6. Markdown report:
   docs/forecasting/PHASE_3_BASELINES.md

COMMITS
1. feat(evaluation): add walk-forward backtesting framework
2. feat(models): add naive and seasonal-naive baselines
3. feat(models): add moving-average and statistical baselines
4. test: add baseline and metric tests
5. docs: add Phase 3 baseline results

Before coding, show:
- Backtesting windows
- Train/validation/test cutoffs
- Metric definitions
- Output schema
- Test plan

Then wait for approval.

-------------------------------------------------------------------------------------------------------------------------------------------------------

Phase 4 — Commodity-state models

text
TASK: Phase 4 — Train commodity-specific, state-aware forecasting models for
CropFresh Future Price Intelligence.

Use the Phase 2 feature pipeline and Phase 3 baseline framework.

CORE RULE
Train separate models for each commodity-state pair.
Do not train one global model across all commodities.

MODEL STRUCTURE
1. Create separate model configurations for:
   - Ragi + Karnataka
   - Tomato + Karnataka
   - Onion + Karnataka
   - Beans + Karnataka

2. For each commodity-state pair:
   - Train a baseline-compatible model
   - Train a gradient-boosted tree model using LightGBM, XGBoost, or CatBoost
   - Compare against naive and seasonal-naive baselines

3. For mandis with sufficient history, create mandi-level models or
   mandi-level residual adjustments.

4. For sparse mandis, use:
   state-level base model
   + district adjustment
   + mandi-level residual adjustment

5. Do not overfit a single mandi with very little data.

MODEL FEATURES
Use only leakage-safe features from Phase 2:
- Price history
- Seasonality
- Crop calendar
- Arrivals
- Weather
- Location
- Market structure

MODEL OUTPUT
For each forecast date, return:
- Predicted modal price
- Lower bound
- Upper bound
- Forecast horizon
- Model version
- Training cutoff date
- Confidence level

Use quantile regression or a validated uncertainty method for prediction
intervals. Do not present unsupported confidence values.

MODEL REGISTRY
Create or use a model registry that stores:
- model_id
- commodity_id
- state_id
- district_id
- mandi_id
- model_type
- model_version
- feature list
- hyperparameters
- training start date
- training end date
- training data hash or snapshot reference
- backtest metrics
- approval status
- created_by
- created_at

TESTING
1. Add tests for:
   - Commodity-state model selection
   - Training pipeline reproducibility
   - Feature alignment
   - Prediction output schema
   - Prediction interval validity
   - Model registry persistence
   - Ragi Karnataka training
   - Tomato Karnataka training

2. Run training experiments for:
   - Ragi + Karnataka
   - Tomato + Karnataka
   - Onion + Karnataka
   - Beans + Karnataka

3. Compare each model against:
   - Naive
   - Seasonal naive
   - 7-day moving average
   - 30-day moving average

DELIVERABLES
1. Training pipeline
2. Model registry
3. Experiment results
4. Model artefacts
5. Documentation:
   docs/forecasting/PHASE_4_MODELS.md

COMMITS
1. feat(models): add commodity-state model training framework
2. feat(models): add gradient-boosted forecasting model
3. feat(models): add hierarchical mandi-level adjustment
4. feat(models): add prediction intervals
5. feat(models): add model registry
6. test: add model training and registry tests
7. docs: add Phase 4 model results

Before coding, show:
- Model candidates
- Hyperparameter search space
- Training windows
- Feature list
- Approval criteria
- Test plan

Then wait for approval.

-------------------------------------------------------------------------------------------------------------------------------------------------------

Phase 5 — Backtesting gate

text
TASK: Phase 5 — Run a complete, honest walk-forward backtest and create a model
approval gate for CropFresh Future Price Intelligence.

Use the models from Phase 4 and baselines from Phase 3.

OBJECTIVE
Determine which commodity-state-horizon models are actually good enough to serve
to farmers. Do not deploy a model merely because it produces a forecast.

BACKTEST REQUIREMENTS
1. Use rolling-origin walk-forward validation.
2. Use expanding training windows.
3. Ensure all training data precedes each test window.
4. Evaluate forecasts for:
   - 1-day horizon
   - 7-day horizon
   - 14-day horizon
   - 30-day horizon

5. Evaluate separately by:
   - Commodity
   - State
   - District
   - Mandi
   - Harvest versus non-harvest period
   - Data-availability tier

6. Compare every model against:
   - Naive
   - Seasonal naive
   - 7-day moving average
   - 30-day moving average

7. Calculate:
   - MAE
   - RMSE
   - MAPE
   - WAPE
   - Directional accuracy
   - Prediction-interval coverage
   - Number of test observations
   - Data coverage

8. Save:
   - Every prediction
   - Every actual value
   - Forecast issue date
   - Target date
   - Model version
   - Baseline prediction
   - Error metrics

APPROVAL GATE
A model is approved only if:
1. It beats naive and seasonal-naive baselines on the selected primary metric.
2. It has enough test observations.
3. Its data coverage meets the minimum threshold.
4. Its prediction intervals are valid.
5. Its performance is stable across multiple walk-forward windows.

If a model fails:
- Mark it as blocked.
- Do not expose its forecast through the public API.
- Return latest actual price and historical seasonal information instead.

REPORTS
Generate:
1. CSV: all predictions and actuals
2. CSV: metric results by commodity, state, mandi, and horizon
3. CSV: approved and blocked models
4. Markdown report:
   docs/forecasting/PHASE_5_BACKTEST_RESULTS.md

The report must clearly show:
- Which models outperform baselines
- Which models fail
- Which horizons are reliable
- Which commodity-state pairs lack enough data
- Which models are approved for API serving

TESTING
1. Add tests for:
   - Walk-forward window generation
   - Metric calculation
   - Baseline comparison
   - Approval/rejection logic
   - Missing-data handling
   - Report generation

2. Run backtests for:
   - Ragi + Karnataka
   - Tomato + Karnataka
   - Onion + Karnataka
   - Beans + Karnataka

DELIVERABLES
1. Backtest runner
2. Approval-gate module
3. Result storage
4. Reports
5. Documentation:
   docs/forecasting/PHASE_5_BACKTEST_RESULTS.md

COMMITS
1. feat(evaluation): add full walk-forward backtest runner
2. feat(evaluation): add model approval and rejection gate
3. feat(reports): add backtest reports and leaderboards
4. test: add backtesting and approval tests
5. docs: add Phase 5 backtest results

Before coding, show:
- Backtest schedule
- Approval thresholds
- Primary metric
- Output schema
- Test plan

Then wait for approval.

-------------------------------------------------------------------------------------------------------------------------------------------------------

Phase 6 — Forecast API

text
TASK: Phase 6 — Expose approved commodity-specific forecasts through secure,
production-ready FastAPI endpoints.

Use only models approved in Phase 5.

API REQUIREMENTS
1. Add or improve:
   GET /forecast
   Parameters:
   - commodity
   - state
   - district, optional
   - mandi, optional
   - days, maximum 30

2. The endpoint must return:
   - commodity
   - state
   - mandi, if applicable
   - forecast date
   - predicted modal price
   - lower bound
   - upper bound
   - forecast horizon
   - model version
   - training cutoff date
   - confidence level
   - data-freshness status
   - baseline comparison result
   - approval status

3. Add:
   GET /forecast/accuracy
   Parameters:
   - commodity
   - state
   - mandi, optional
   - horizon

4. The accuracy endpoint must return real walk-forward backtest metrics from
   Phase 5. It must not return hardcoded or misleading scores.

5. Add:
   GET /forecast/available
   Parameters:
   - state, optional
   - commodity, optional

6. This endpoint must return only approved commodity-state combinations.

7. If no approved model exists, return:
   - HTTP 200 with forecast_available = false
   - A clear reason
   - Latest actual price, if available
   - Historical seasonal pattern, if available

8. Do not fabricate forecasts.

PERFORMANCE
1. Use cached model artefacts or efficient model loading.
2. Do not reload large models on every request unless necessary.
3. Use database indexes and daily aggregates.
4. Add request validation and clear error messages.
5. Add rate limiting for public endpoints.

TESTING
1. Add tests for:
   - Valid forecast request
   - Unknown commodity
   - Unknown state
   - Invalid horizon
   - Blocked model
   - Missing data
   - Accuracy endpoint
   - Available-model endpoint
   - API response schema

2. Run:
   - Backend tests
   - API integration tests
   - Next.js build
   - Playwright test for /forecast on Linux

DELIVERABLES
1. Forecast API endpoints
2. Accuracy API endpoint
3. Available-model endpoint
4. API documentation
5. Tests
6. Documentation:
   docs/forecasting/PHASE_6_API.md

COMMITS
1. feat(api): add approved-model forecast endpoint
2. feat(api): add forecast accuracy endpoint
3. feat(api): add available-model endpoint
4. test: add forecast API tests
5. docs: add Phase 6 API documentation

Before coding, show:
- API contract
- Error responses
- Caching strategy
- Test plan

Then wait for approval.

-------------------------------------------------------------------------------------------------------------------------------------------------------

Phase 7 — Frontend

text
TASK: Phase 7 — Upgrade the CropFresh /forecast frontend into a farmer-friendly,
location-aware commodity price and forecast page.

Use the Phase 6 API.

USER FLOW
The user must be able to:
1. Select a commodity or crop, such as Ragi, Tomato, Onion, or Beans.
2. Select a state, district, city, or mandi manually.
3. Optionally use browser geolocation.
4. Select nearby-market radius: 25 km, 50 km, 75 km, or 100 km.
5. Select forecast horizon: 7 days, 14 days, or 30 days.
6. See the latest actual mandi price.
7. See nearby APMC markets and mandis within the selected radius.
8. See forecast results only for approved commodity-state models.

EXAMPLE
User selects:
- Commodity: Ragi
- Location: Kolar, Karnataka
- Radius: 100 km
- Horizon: 7 days

The page should show:
- Latest Ragi price in Kolar APMC
- Nearby mandis including Bangarpet, Malur, and Chikkaballapur where data exists
- Distance, latest price, price date, and 7-day change for each mandi
- A 7-day Ragi price forecast
- Forecast confidence and accuracy versus baseline
- Clear warning if forecast quality is insufficient

UI REQUIREMENTS
1. Update services/dashboard/app/forecast/page.jsx.
2. Add a searchable commodity selector.
3. Add manual location selection:
   State → District → City/Mandi
4. Add a “Use my location” button using browser geolocation.
5. Add radius selector.
6. Add forecast horizon selector.
7. Show:
   - Today’s/latest actual price
   - Nearby mandi table
   - Forecast chart
   - Prediction range
   - Last updated date
   - Confidence label
   - Accuracy versus baseline
8. Show clear empty and error states.
9. Make the UI mobile-friendly and simple for farmers.
10. Use clear, simple language. Kannada-friendly wording may be added later.

DATA RULES
1. Show actual recorded prices separately from forecasts.
2. Do not show a forecast if the API says forecast is unavailable.
3. Show “No recent data” for mandis without recent prices.
4. Do not invent prices for missing mandis.
5. Clearly display the price date for every mandi.

TESTING
1. Add Playwright tests for:
   - Select Ragi
   - Select Kolar
   - Select 100 km
   - View nearby mandis
   - Select 7-day forecast
   - View forecast chart
   - Handle no-data state

2. Run:
   - Next.js build
   - Playwright tests on Linux
   - API integration checks

DELIVERABLES
1. Updated /forecast page
2. Reusable UI components
3. API integration layer
4. Playwright tests
5. Documentation:
   docs/forecasting/PHASE_7_FRONTEND.md

COMMITS
1. feat(dashboard): add commodity and location selectors
2. feat(dashboard): add nearby mandi rates table
3. feat(dashboard): add forecast chart and confidence UI
4. test: add Playwright forecast UI tests
5. docs: add Phase 7 frontend documentation

Before coding, show:
- UI wireframe
- Component list
- API calls
- Loading/error states
- Test plan

Then wait for approval.

-------------------------------------------------------------------------------------------------------------------------------------------------------

Phase 8 — Admin API

text
TASK: Phase 8 — Create a secure admin API for CropFresh Future Price
Intelligence.

Use the existing FastAPI service and database.

ADMIN SCOPE
The admin API must manage:
- Commodities
- Mandis
- Data ingestion
- Forecast jobs
- Model approval
- System health
- Audit logs

AUTHENTICATION
1. Implement JWT-based admin authentication.
2. Add:
   POST /admin/login
   GET /admin/me

3. Passwords must be hashed using bcrypt or argon2.
4. JWT secret must come from environment variables.
5. Access tokens should expire after 60 minutes.
6. Do not expose public admin signup.

ROLES
Implement:
- super_admin
- admin
- viewer

ENDPOINTS
Add:
- GET /admin/commodities
- POST /admin/commodities
- PATCH /admin/commodities/{id}
- GET /admin/mandis
- POST /admin/mandis
- PATCH /admin/mandis/{id}
- POST /admin/ingest/run
- POST /admin/forecast/run
- GET /admin/jobs/{job_id}
- GET /admin/model/performance
- GET /admin/system/health
- GET /admin/audit-logs

JOB RULES
1. Ingestion and forecast endpoints must create a job record.
2. Long-running work must run in the background.
3. The API must return job_id and status immediately.
4. Job status must be queryable through:
   GET /admin/jobs/{job_id}

5. Add job types:
   - mandi_price_ingestion
   - forecast_generation
   - model_training
   - backtest_run

AUDIT LOGS
Every write action must create an audit-log entry:
- Admin user ID
- Action
- Resource type
- Resource ID
- Request data
- IP address
- Timestamp

MODEL APPROVAL
Add an admin endpoint to:
- View model performance
- Approve a model
- Block a model
- View baseline comparison
- View last training date
- View data coverage

Only approved models may be served by the public forecast API.

TESTING
1. Add tests for:
   - Login success and failure
   - Invalid token
   - Expired token
   - Role-based access
   - Commodity creation
   - Mandi creation
   - Job creation
   - Job status
   - Audit logging
   - Model approval and blocking

2. Run:
   - Backend tests
   - Next.js build
   - Playwright admin login and protected-route test on Linux

DELIVERABLES
1. Admin authentication
2. Admin routers
3. Job queue/background-worker support
4. Audit logging
5. Admin dashboard pages
6. Documentation:
   docs/forecasting/PHASE_8_ADMIN_API.md

COMMITS
1. feat(api): add admin authentication and roles
2. feat(api): add admin reference-data endpoints
3. feat(api): add ingestion and forecast job endpoints
4. feat(api): add model approval and audit logs
5. feat(dashboard): add admin login and protected pages
6. test: add admin API and UI tests
7. docs: add Phase 8 admin API documentation

Before coding, show:
- Current auth implementation
- Proposed roles
- API contract
- Job architecture
- Audit-log schema
- Test plan

Then wait for approval.

-------------------------------------------------------------------------------------------------------------------------------------------------------

Phase 9 — Production readiness

text
TASK: Phase 9 — Make the CropFresh Future Price Intelligence forecasting system
production-ready, observable, and safe to operate.

Use all completed phases.

REQUIREMENTS
1. Add monitoring for:
   - API latency
   - Error rate
   - Forecast request volume
   - Model inference failures
   - Database query performance
   - Data-freshness delays
   - Missing commodity data
   - Forecast accuracy degradation

2. Add scheduled jobs for:
   - Daily mandi-price ingestion
   - Daily feature update
   - Daily forecast generation
   - Weekly model backtest
   - Monthly model retraining review

3. Add model-version control:
   - Every forecast response must include model_version.
   - Every model version must link to its training data, features, code version,
     and backtest results.

4. Add a rollback plan:
   - If a new model underperforms, revert to the previous approved model.
   - Keep the previous approved model available.

5. Add alerting for:
   - Ingestion failure
   - Stale data beyond the allowed threshold
   - Forecast API failure
   - Model accuracy degradation
   - Missing approved models for key commodities

6. Add documentation:
   - System architecture
   - Data flow
   - API reference
   - Model lifecycle
   - Retraining policy
   - Incident-response plan
   - Deployment runbook

7. Add production deployment configuration:
   - Docker Compose or equivalent
   - Environment-variable template
   - Database migration process
   - Backup and restore process
   - Health checks
   - Logging

TESTING
1. Run:
   - Full backend test suite
   - Full frontend test suite
   - Playwright end-to-end tests
   - API load smoke test
   - Database migration test on a copy/staging database

2. Do not deploy until:
   - All critical tests pass
   - Backups are verified
   - Rollback process is documented
   - Monitoring and alerts are configured

DELIVERABLES
1. Deployment configuration
2. Monitoring and alerting setup
3. Scheduled-job configuration
4. Operational runbook
5. Documentation:
   docs/forecasting/PHASE_9_PRODUCTION.md

COMMITS
1. feat(ops): add scheduled ingestion and forecast jobs
2. feat(ops): add monitoring, alerting, and health checks
3. feat(ops): add deployment and rollback configuration
4. docs: add production runbook and model lifecycle documentation
5. test: add production readiness checks

Before coding, show:
- Deployment architecture
- Monitoring metrics
- Alert rules
- Retraining schedule
- Rollback process
- Backup strategy

Then wait for approval.

How to run it

For each phase:

    Start a new coding-agent session.

    Paste only that phase’s prompt.

    Ask it to first inspect the current code and present a plan.

    Approve only that phase.

    Require tests, actual command output, and a separate Git commit.

    Review the phase report before starting the next phase.

This approach matches a controlled ML lifecycle: explore and validate data before modelling, engineer leakage-safe features, establish baselines, validate chronologically, then deploy with monitoring and version control.
