# Ontario Grid Load Forecasting & Peak Anomaly Analytics

Production-grade Python + DuckDB analytics engineering pipeline and Power BI (`PBIP` / TMDL) executive reporting suite that ingests live Ontario hourly electricity demand (IESO) and hourly weather (Open-Meteo), runs 12-month walk-forward backtested 7-day hourly demand forecasting, detects weather-adjusted peak load anomalies, and publishes a star-schema Gold layer for Power BI.

## Power BI Report Previews

Built as a standards-compliant Power BI Project (`powerbi/OntarioGridForecast.pbip`) with TMDL semantic model definitions, a custom light architectural theme (`OntarioGridArchitectural.json`), and 50 explicit DAX measures: 28 analytical measures across 5 display folders, plus 22 in `Report Support` for card subtitles, chart axes and table ranking.

These images are **rendered from Gold data via `render_previews.py` (not Power BI screenshots)**. The PBIP report pages in `powerbi/OntarioGridForecast.Report/definition` contain the real Power BI visuals bound to the semantic model; their layout and some figures can differ from the previews.

### 1. Grid Operations & 7-Day Forecast
14-day hourly actual demand transitioning into the 7-day weather-aware `HistGradientBoosting` forecast with a calibrated 90% prediction interval, 168-hour Seasonal Naive baseline comparison (`-1,579 MW` / `-8.9%` avg delta), U-shaped temperature sensitivity curve, and Ontario TOU 24-hour load profile. The interval averages about 2,816 MW wide.

![Grid Operations & 7-Day Forecast](docs/images/01-grid-overview-forecast.png)

### 2. Peak Anomaly Monitor
Weather-adjusted residual z-score timeline (`±2.5σ` threshold bands) isolating `1,134` anomalous hours (`516` surges, `618` drops) across `43,536` observed hours, highlighting verified Ontario grid events including the May 2022 Ontario Derecho (`-6,290 MW`, `z = -8.13`), Jan 2026 Cold Snap (`+2,512 MW`, `z = +4.01`), and Jun 2026 Summer Heatwave (`+2,684 MW`, `z = +3.82`).

![Peak Anomaly Monitor](docs/images/02-peak-anomaly-monitor.png)

### 3. Model Accuracy & Backtest Audit
12-month expanding-window walk-forward evaluation (`8,473` out-of-sample hours in 2026) of `HistGradientBoosting` against the 168-hour Seasonal Naive baseline (`6.57%` MAPE). Scored on archived forecast weather (realistic) with a 7-day rolling origin, the model reaches `4.50%` MAPE (`-31.5%` against the baseline; `-35.6%` during On-Peak hours). The image and the model accuracy measures in the report show this headline run. The page also has TOU/seasonal breakdowns and the `9 / 9 PASS` pipeline DQ scorecard.

![Model Accuracy & Backtest Audit](docs/images/03-model-accuracy-audit.png)

## Architecture

```mermaid
flowchart LR
    A[IESO Public Demand CSVs<br/>2022–2026] --> B[Bronze Layer<br/>Raw Snapshots + SHA-256 Manifest]
    W[Open-Meteo Archive,<br/>7-Day Forecast &<br/>Previous Runs APIs] --> B
    B --> C[Silver Layer<br/>DuckDB + Parquet<br/>DQ Gate -> silver_rejects<br/>HDD/CDD, Holidays, Lags]
    C --> D[Forecast & Anomaly Engine<br/>12m Walk-Forward Backtest<br/>on Archived Forecast Weather<br/>HistGradientBoosting vs SeasonalNaive<br/>7-Day Forecast + Rolling Z-Score]
    D --> E[Gold Star Schema<br/>DuckDB + 6 CSVs in data/gold/]
    E --> F[Power BI PBIP/TMDL<br/>Semantic Model & 3-Page Report]
```

## Power BI Semantic Model (`powerbi/`)

- **Entry point**: `powerbi/OntarioGridForecast.pbip` (references `OntarioGridForecast.Report` and `OntarioGridForecast.SemanticModel`).
- **Portable data source**: parameterized M expression `DataFolder = "../data/gold"` in `definition/expressions.tmdl`.
- **Star-schema relationships** (`definition/relationships.tmdl`, single-direction many-to-one):
  - `dim_date[date_key]` → `fact_hourly_load[date_key]` and `fact_forecast_7d[date_key]`
  - `dim_hour[hour_num]` → `fact_hourly_load[hour_num]` and `fact_forecast_7d[hour_num]`
  - Disconnected `fact_backtest_summary` and `fact_pipeline_checks` tables for model audit and DQ scorecard visuals.
  - Disconnected calculated table `report_timeline`: the shared hourly axis for the 14-day actuals and 7-day forecast chart.
- **Zero implicit aggregations**: all numeric fact columns use `summarizeBy: none`; every KPI is defined explicitly in `_Measures.tmdl` (exported for review in `powerbi/Measures.dax`):
  - **Demand**: `Peak Demand MW`, `Avg Hourly Demand MW`, `Total Energy GWh`, `YoY Demand Delta %`, `On-Peak Share %`
  - **Forecast**: `7-Day Forecast Peak MW`, `Forecast Avg MW`, `Baseline Avg MW`, `90% Band Width MW`, `Forecast vs Baseline MW`, `Forecast vs Baseline %`
  - **Anomalies**: `Anomaly Hours`, `Surge Hours`, `Drop Hours`, `Severe Anomaly Hours`, `Max Positive Residual MW`, `Max Negative Residual MW`, `Anomaly Rate %`
  - **Model Accuracy**: `Model MAPE %`, `Baseline MAPE %`, `Model WAPE %`, `Model RMSE MW`, `MAPE Improvement %`, `On-Peak MAPE Improvement %`
  - **Pipeline Health**: `Pipeline Checks Passed`, `Pipeline Total Checks`, `Pipeline Pass Rate %`, `Pipeline Health Label`
  - **Report Support**: 22 helper measures used only by the report pages
- **PBIR Enhanced Report Format**: three pages in `OntarioGridForecast.Report/definition/`. `powerbi/scripts/validate_pbir.py` checks every file against its declared Microsoft JSON schema (needs `jsonschema`); `powerbi/scripts/check_bindings.py` checks every field reference against the TMDL model; `powerbi/scripts/check_visualtypes.py [--report DIR]` checks that every visual is a built-in type with valid query roles.
- **Custom Theme**: `powerbi/theme-ontario-grid-architectural.json` (registered in `OntarioGridForecast.Report/StaticResources/RegisteredResources/OntarioGridArchitectural.json`).

## Data Sources (Live, Zero API Key)

| Source | Endpoint | Coverage |
|---|---|---|
| Ontario IESO Hourly Demand | `https://reports-public.ieso.ca/public/Demand/PUB_Demand_YYYY.csv` & `PUB_Demand.csv` | `2022-01-01` to `2026-12-20` (43,536 valid hourly rows) |
| Open-Meteo Historical Archive | `https://archive-api.open-meteo.com/v1/archive` (Toronto `43.6532, -79.3832`, `America/Toronto`) | `2022-01-01` to `2026-12-20` |
| Open-Meteo 7-Day Forecast | `https://api.open-meteo.com/v1/forecast` | Recent reanalysis bridge + 7-day forward hourly forecast (`2026-12-21` to `2026-12-27`) |
| Open-Meteo Previous Runs | `https://previous-runs-api.open-meteo.com/v1/forecast` | Archived forecasts at leads of 1 to 7 days, `2026-01-01` to `2026-12-20` (8,496 hours; fixed pull, committed to the repository) |

## Verified Walk-Forward Backtest Results

12-month expanding-window walk-forward evaluation (`2026-01` through `2026-12`, `8,473` hourly rows). The headline result scores the model on the weather that was forecast at the time, 1 to 7 days ahead, because that is what the live forecast has to work with. Every row below covers the same 8,473 hours.

| Model | Weather used for scoring | MAPE (%) | WAPE (%) | RMSE (MW) | On-Peak MAPE (%) | Months beating baseline |
|---|---|---:|---:|---:|---:|---:|
| **HistGradientBoosting (headline)** | **Archived forecast weather (realistic), 7-day rolling origin** | **4.50%** | **4.61%** | **1,060.86** | **5.01%** | **11 of 12** |
| HistGradientBoosting (sensitivity check) | Archived forecast weather, day-of-month leads | 4.68% | 4.78% | 1,066.47 | 5.28% | 10 of 12 |
| HistGradientBoosting | Observed weather (upper bound) | 3.56% | 3.58% | 753.05 | 3.83% | 11 of 12 |
| SeasonalNaive_168h (same hour, prior week) | None | 6.57% | 6.64% | 1,495.86 | 7.78% | n/a |
| **Headline vs Seasonal Naive** | | **-31.5%** | **-30.6%** | **-29.1%** | **-35.6%** | |

The observed-weather run assumes a perfect weather forecast, so live accuracy should not be expected to reach it. In the headline run the model loses to the baseline only in December 2026 (3.90% vs 3.48%), and October is close (3.77% vs 3.94%). The sensitivity check loses both months (October 4.09%, December 4.10%).

**How forecast weather is matched to each hour.** Training is the same in all runs: each monthly model learns from observed weather in earlier months. Only the scoring weather changes. Open-Meteo's `previous_dayN` value is the weather predicted about N days before the hour.

- **7-day rolling origin (headline):** the year is cut into consecutive 7-day blocks starting `2026-01-01`. With the origin at the end of day D, days D+1 to D+7 use leads 1 to 7, as in the live forecast. The same monthly models are used, so a block that crosses a month end is partly scored by a model trained on a few days after its origin.
- **Day-of-month leads (sensitivity check):** lead = day of month, capped at 7. Days 1 to 7 use `previous_day1` to `previous_day7`; day 8 onward uses `previous_day7`, the longest lead archived. The month is predicted in one shot, so the true horizon on those later days is 8 to 31 days and the weather there is somewhat optimistic. 6,745 of the 8,473 rows use lead 7. It shows how the result holds up when most hours use the longest lead.

No scored hour was missing from the archive, so none fell back to observed weather. The archive is a fixed pull ending `2026-12-20`; later hours fall back to observed weather and are counted in `data/gold/realistic_backtest_report.json`. Extend the pull as the backtest window moves on, or the forecast-weather scores will drift toward the upper bound.

**90% prediction interval coverage** (share of hours where the actual fell inside the interval):

| Interval calibrated on | Scored on | Coverage | Coverage, held-out month |
|---|---|---:|---:|
| **Forecast-weather residuals (used for the live forecast)** | **Headline run: 7-day rolling origin** | **92.0%** | n/a |
| Forecast-weather residuals (used for the live forecast) | Sensitivity check: day-of-month leads (the calibration run) | 89.8% | 88.5% |
| Observed-weather residuals (previous method) | Sensitivity check: day-of-month leads | 78.2% | n/a |
| Observed-weather residuals | Observed weather (upper bound) | 89.8% | 88.9% |

The old interval was too narrow for real forecast weather, so live intervals now use the forecast-weather residuals. The offsets are the 5th and 95th percentiles, by hour of day, of the residuals from the day-of-month run. The 92.0% applies those offsets to the headline run's 8,473 hours. It is not an independent test: both runs share the same hours and models, and differ only in weather lead. It sits above 90% because most calibration rows use the longest lead. The 89.8% figures are measured on the same residuals used for calibration, so they are optimistic. The held-out column calibrates on the other 11 months and was measured only within each calibration run.

## Weather-Adjusted Anomaly Detection

- Out-of-sample `expected_demand_mw` computed via walk-forward / year-block cross-validation across all 43,536 hours.
- Trailing 30-day (720h) shifted residual z-score flags hours with `|residual_zscore| >= 2.5`.
- **Detected anomalies**: `1,134` hours (`516` surges, `618` drops; `207` severe, `927` moderate).
- Notable real events captured automatically:
  - **2022-05-21 Hour 16 (15:00 local)** — Ontario Derecho outage: actual `14,287 MW` vs expected `20,576.6 MW` (`z = -8.13`).
  - **2026-01-25 Hour 13 (12:00 local)** — Winter cold snap heating spike (`-7.5°C`): actual `20,849 MW` vs expected `18,336.6 MW` (`z = +4.01`).
  - **2026-06-30 Hour 19 (18:00 local)** — Summer heatwave cooling spike (`29.8°C`): actual `23,526 MW` vs expected `20,841.5 MW` (`z = +3.82`).

## Gold Star Schema (`data/gold/` & DuckDB)

| Table | Grain | Rows | Description |
|---|---|---:|---|
| `dim_date.csv` | 1 row per calendar date (`date_key`) | 1,822 | Calendar attributes, Ontario statutory holidays, seasons (`2022-01-01` to `2026-12-27`) |
| `dim_hour.csv` | 1 row per IESO hour (`hour_num` 1–24) | 24 | Hour labels and Ontario TOU peak periods (`Off-Peak`, `Mid-Peak`, `On-Peak`) |
| `fact_hourly_load.csv` | 1 row per `(date_key, hour_num)` | 43,536 | Actual Ontario/Market MW, weather, HDD/CDD, expected MW, residual z-score, anomaly flags & drivers |
| `fact_forecast_7d.csv` | 1 row per forecast `(date_key, hour_num)` | 168 | 7-day forward hourly forecast with calibrated 90% prediction intervals and 168h baseline |
| `fact_backtest_summary.csv` | 1 row per `(eval_month, season, hour_group, model_name)` | 196 | Monthly, seasonal, peak-period, and `ALL` walk-forward accuracy metrics for the four models below |
| `fact_pipeline_checks.csv` | 1 row per DQ check | 9 | Automated Bronze, Silver, Gold, Forecast, and Anomaly quality-gate outcomes |

`model_name` identifies the weather used, so the table's columns did not change:

| `model_name` | Meaning |
|---|---|
| `HistGradientBoosting_ForecastWeather_7dOrigin` | **Headline**, listed first: archived forecast weather (realistic), 7-day rolling origin |
| `HistGradientBoosting_ForecastWeather` | Sensitivity check: archived forecast weather, day-of-month leads |
| `HistGradientBoosting` | Observed weather (upper bound) |
| `SeasonalNaive_168h` | Baseline, uses no weather |

`data/gold/realistic_backtest_report.json` holds the interval coverage, months won, lead counts, and forecast-weather data-quality counts.

Quarantined records are stored in DuckDB table `silver_rejects` and `data/silver/silver_rejects.parquet` (`24` missing-hour gaps captured on live run).

## Operational Value: What the Accuracy Gain Means

The backtest gains are model metrics. They are quoted here for the headline run: archived forecast weather (realistic), 7-day rolling origin. Here is what they mean for the decisions a grid or utility operations team makes from a day-ahead to week-ahead demand forecast. No dollar savings are claimed; the value is framed in forecast error and operational readiness.

- **Tighter reserve and commitment planning.** Across 8,473 out-of-sample hours, RMSE fell from 1,495.86 MW to 1,060.86 MW (-29.1%). Smaller forecast misses leave less uncertainty to cover with operating reserve or last-minute supply adjustments.
- **Better forecasts in the hours that cost the most to get wrong.** During On-Peak hours (IESO hours 12–17), MAPE fell from 7.78% to 5.01% (-35.6%). On-peak errors drive decisions about committing peaking resources and scheduling imports or exports, so accuracy matters most in exactly this window.
- **Stronger summer peak readiness.** Summer MAPE fell from 9.60% to 6.23% (-35.1%), the largest seasonal gain in percentage points. Summer is also where weather forecast error costs the most: the observed weather (upper bound) figure is 3.94%. Summer peaks are driven by cooling load, which a prior-week baseline cannot anticipate when temperatures shift. The model uses forecast temperature directly.
- **A forecast range, not just a point.** Each of the 168 forecast hours carries a calibrated 90% interval based on forecast-weather backtest residuals for that hour of day (average band width about 2,816 MW). Planners can size contingency against the upper band instead of the point forecast alone.
- **A baseline on every row.** `fact_forecast_7d` stores the 168-hour Seasonal Naive value beside each forecast, so reviewers can see where the model departs from "same hour last week" (average delta -1,579 MW, -8.9%, over the published week).

### Extreme-weather and outage review

The anomaly monitor compares actual demand with a weather-adjusted expectation and flags hours where the residual z-score reaches ±2.5. It flagged 1,134 anomalous hours (2.60% of 43,536), including these real events:

| Event | Hour (local) | Actual vs expected | Residual | z-score | Operational reading |
|---|---|---|---:|---:|---|
| May 2022 Ontario Derecho | 2022-05-21 15:00 | 14,287 MW vs 20,576.6 MW | -6,290 MW | -8.13 | Demand collapsed far below what the weather implied, consistent with storm-driven outages. Flags of this kind support post-event review of outage impact. |
| January 2026 cold snap | 2026-01-25 12:00 | 20,849 MW vs 18,336.6 MW at -7.5 °C | +2,512 MW | +4.01 | Heating demand ran well above the weather-adjusted expectation, the pattern reserve planners watch during cold snaps. |
| June 2026 heatwave | 2026-06-30 18:00 | 23,526 MW vs 20,841.5 MW at 29.8 °C | +2,684 MW | +3.82 | Cooling demand exceeded expectation during the evening peak, relevant to heatwave readiness. |

Each flag carries a driver label (for example `Cold Snap Heating Spike` or `Heatwave Cooling Spike`), so an analyst can triage surges and drops by likely cause. The labels are rule-based hints, not confirmed causes. The Derecho hour, for instance, is labelled `Mild / Post-Storm Cooling Dip` by the rules even though the drop reflects outages.

## Architecture Decisions & FinOps Trade-Offs

The short version of the design choices. The full reasoning, with file and run references, is in [docs/architecture-decisions.md](docs/architecture-decisions.md).

- **DuckDB + Parquet + GitHub Actions, not Spark or an always-on warehouse.** The dataset is 43,536 hourly rows refreshed once a day. On the two successful GitHub Actions runs, the pipeline step took 52–56 seconds and the full job, including dependency install and tests, took 86–91 seconds. An in-process engine on a runner that exists only during the job avoids cluster start-up and idle capacity. The repository is public, and GitHub does not bill standard-runner minutes for public repositories.
- **When to migrate.** Revisit Spark, Fabric, or a served warehouse if granularity or volume outgrows one machine, many consumers need concurrent access, the organization standardizes on a governed platform, or the workload becomes streaming. The Bronze/Silver/Gold layout matches lakehouse medallion designs, so a migration would move layers rather than redesign them.
- **HistGradientBoosting over a naive baseline, and over deep learning for now.** With 25 features, the model reached 4.50% MAPE on archived forecast weather (7-day rolling origin) against 6.57% for Seasonal Naive (3.56% on observed weather, the upper bound). It trains quickly on a CPU runner, uses a fixed seed, and keeps an explicit, auditable feature set. No deep learning model was benchmarked here; one would need to beat 4.50% on the same forecast-weather backtest by enough to justify the added complexity. The model beat the baseline in 11 of 12 backtest months, losing in December 2026.
- **Guards against silent drift.** Bronze records a SHA-256 manifest of every source file. Silver quarantines invalid or missing hours in `silver_rejects` (24 missing-hour gaps on the verified run) instead of dropping them. Silver and Gold tables are rebuilt with `CREATE OR REPLACE`, so reruns do not duplicate rows. Gold publishes 9 quality checks, and the `pytest` step that follows in the daily workflow fails the run if any check fails.

## Local Run & Verification

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .

# Run full Bronze -> Silver -> Forecast/Anomaly -> Gold pipeline
python -m ontario_grid.pipeline

# Run automated schema, DQ, backtest, and consistency tests
pytest -v

# Re-render the 3 publication-grade 1920x1080 Power BI preview PNGs from data/gold/
python3 powerbi/scripts/render_previews.py
```

## Automation

`.github/workflows/daily-refresh.yml` runs daily at `08:30 America/Toronto` (and on `workflow_dispatch`), refreshing live IESO + Open-Meteo data, executing `pytest -v`, and uploading Gold CSV artifacts.
