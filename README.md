# Ontario Grid Load Forecasting & Peak Anomaly Analytics

Production-grade Python + DuckDB analytics engineering pipeline and Power BI (`PBIP` / TMDL) executive reporting suite that ingests live Ontario hourly electricity demand (IESO) and hourly weather (Open-Meteo), runs 12-month walk-forward backtested 7-day hourly demand forecasting, detects weather-adjusted peak load anomalies, and publishes a star-schema Gold layer for Power BI.

## Power BI Report Previews

Built as a standards-compliant Power BI Project (`powerbi/OntarioGridForecast.pbip`) with TMDL semantic model definitions, a custom light architectural theme (`OntarioGridArchitectural.json`), and 28 explicit DAX measures across 5 display folders. All three preview pages below are rendered directly from the verified Gold CSVs (`1920x1080`).

### 1. Grid Operations & 7-Day Forecast
14-day hourly actual demand transitioning into the 7-day weather-aware `HistGradientBoosting` forecast with a calibrated 90% prediction interval, 168-hour Seasonal Naive baseline comparison (`-1,579 MW` / `-8.9%` avg delta), U-shaped temperature sensitivity curve, and Ontario TOU 24-hour load profile.

![Grid Operations & 7-Day Forecast](docs/images/01-grid-overview-forecast.png)

### 2. Peak Anomaly Monitor
Weather-adjusted residual z-score timeline (`±2.5σ` threshold bands) isolating `1,134` anomalous hours (`516` surges, `618` drops) across `43,536` observed hours, highlighting verified Ontario grid events including the May 2022 Ontario Derecho (`-6,290 MW`, `z = -8.13`), Jan 2026 Cold Snap (`+2,512 MW`, `z = +4.01`), and Jun 2026 Summer Heatwave (`+2,684 MW`, `z = +3.82`).

![Peak Anomaly Monitor](docs/images/02-peak-anomaly-monitor.png)

### 3. Model Accuracy & Backtest Audit
12-month expanding-window walk-forward evaluation (`8,473` out-of-sample hours in 2026) comparing `HistGradientBoosting` (`3.56%` MAPE) against the 168-hour Seasonal Naive baseline (`6.57%` MAPE, `-45.8%` error reduction; `-50.8%` during On-Peak hours), paired with TOU/seasonal breakdowns and the live `9 / 9 PASS` pipeline DQ scorecard.

![Model Accuracy & Backtest Audit](docs/images/03-model-accuracy-audit.png)

## Architecture

```mermaid
flowchart LR
    A[IESO Public Demand CSVs<br/>2022–2026] --> B[Bronze Layer<br/>Raw Snapshots + SHA-256 Manifest]
    W[Open-Meteo Archive &<br/>7-Day Forecast API] --> B
    B --> C[Silver Layer<br/>DuckDB + Parquet<br/>DQ Gate -> silver_rejects<br/>HDD/CDD, Holidays, Lags]
    C --> D[Forecast & Anomaly Engine<br/>12m Walk-Forward Backtest<br/>HistGradientBoosting vs SeasonalNaive<br/>7-Day Forecast + Rolling Z-Score]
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
- **Zero implicit aggregations**: all numeric fact columns use `summarizeBy: none`; every KPI is defined explicitly in `_Measures.tmdl` (exported for review in `powerbi/Measures.dax`):
  - **Demand**: `Peak Demand MW`, `Avg Hourly Demand MW`, `Total Energy GWh`, `YoY Demand Delta %`, `On-Peak Share %`
  - **Forecast**: `7-Day Forecast Peak MW`, `Forecast Avg MW`, `Baseline Avg MW`, `90% Band Width MW`, `Forecast vs Baseline MW`, `Forecast vs Baseline %`
  - **Anomalies**: `Anomaly Hours`, `Surge Hours`, `Drop Hours`, `Severe Anomaly Hours`, `Max Positive Residual MW`, `Max Negative Residual MW`, `Anomaly Rate %`
  - **Model Accuracy**: `Model MAPE %`, `Baseline MAPE %`, `Model WAPE %`, `Model RMSE MW`, `MAPE Improvement %`, `On-Peak MAPE Improvement %`
  - **Pipeline Health**: `Pipeline Checks Passed`, `Pipeline Total Checks`, `Pipeline Pass Rate %`, `Pipeline Health Label`
- **Custom Theme**: `powerbi/theme-ontario-grid-architectural.json` (registered in `OntarioGridForecast.Report/StaticResources/RegisteredResources/OntarioGridArchitectural.json`).

## Data Sources (Live, Zero API Key)

| Source | Endpoint | Coverage |
|---|---|---|
| Ontario IESO Hourly Demand | `https://reports-public.ieso.ca/public/Demand/PUB_Demand_YYYY.csv` & `PUB_Demand.csv` | `2022-01-01` to `2026-12-20` (43,536 valid hourly rows) |
| Open-Meteo Historical Archive | `https://archive-api.open-meteo.com/v1/archive` (Toronto `43.6532, -79.3832`, `America/Toronto`) | `2022-01-01` to `2026-12-20` |
| Open-Meteo 7-Day Forecast | `https://api.open-meteo.com/v1/forecast` | Recent reanalysis bridge + 7-day forward hourly forecast (`2026-12-21` to `2026-12-27`) |

## Verified Walk-Forward Backtest Results

12-month expanding-window walk-forward evaluation (`2026-01` through `2026-12`, `8,473` hourly rows). Calendar features, Ontario statutory holidays, and the 7-day/14-day demand lags are all available at a 7-day forecast horizon. The weather features (including HDD/CDD) are not: the backtest uses observed weather, mainly from the Open-Meteo archive, while the live 7-day forecast uses Open-Meteo forecast weather.

| Model | MAPE (%) | WAPE (%) | RMSE (MW) | On-Peak MAPE (%) |
|---|---:|---:|---:|---:|
| **HistGradientBoosting (Weather-Aware)** | **3.56%** | **3.58%** | **753.05** | **3.83%** |
| SeasonalNaive_168h (Same Hour, Prior Week) | 6.57% | 6.64% | 1,495.86 | 7.78% |
| **Relative Improvement** | **-45.8%** | **-46.0%** | **-49.7%** | **-50.8%** |

**Note:** Because the backtest uses observed weather, these metrics are an upper bound on live accuracy. Live forecasts use Open-Meteo forecast weather, which carries its own error.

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
| `fact_backtest_summary.csv` | 1 row per `(eval_month, season, hour_group, model_name)` | 98 | Monthly, seasonal, peak-period, and `ALL` walk-forward accuracy metrics |
| `fact_pipeline_checks.csv` | 1 row per DQ check | 9 | Automated Bronze, Silver, Gold, Forecast, and Anomaly quality-gate outcomes |

Quarantined records are stored in DuckDB table `silver_rejects` and `data/silver/silver_rejects.parquet` (`24` missing-hour gaps captured on live run).

## Operational Value: What the Accuracy Gain Means

The backtest gains are model metrics. Here is what they mean for the decisions a grid or utility operations team makes from a day-ahead to week-ahead demand forecast. No dollar savings are claimed; the value is framed in forecast error and operational readiness.

- **Tighter reserve and commitment planning.** Across 8,473 out-of-sample hours, RMSE fell from 1,495.86 MW to 753.05 MW (-49.7%). A typical forecast miss of roughly half the size leaves less uncertainty to cover with operating reserve or last-minute supply adjustments.
- **Better forecasts in the hours that cost the most to get wrong.** During On-Peak hours (IESO hours 12–17), MAPE fell from 7.78% to 3.83% (-50.8%). On-peak errors drive decisions about committing peaking resources and scheduling imports or exports, so accuracy matters most in exactly this window.
- **Stronger summer peak readiness.** Summer MAPE fell from 9.60% to 3.94% (-59.0%), the largest seasonal improvement. Summer peaks are driven by cooling load, which a prior-week baseline cannot anticipate when temperatures shift. The model uses temperature directly: observed values in the backtest, and Open-Meteo forecast values in the live forecast.
- **A forecast range, not just a point.** Each of the 168 forecast hours carries a calibrated 90% interval based on walk-forward residuals for that hour of day (average band width about 1,998 MW). Planners can size contingency against the upper band instead of the point forecast alone.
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
- **HistGradientBoosting over a naive baseline, and over deep learning for now.** With 25 features, the model reached 3.56% MAPE in the backtest against 6.57% for Seasonal Naive. The calendar and demand-lag features are known 7 days ahead; the weather features in the backtest are observed values, so live error is likely to be higher. It trains quickly on a CPU runner, uses a fixed seed, and keeps an explicit, auditable feature set. No deep learning model was benchmarked here; one would need to beat 3.56% by enough to justify the added complexity. The model beat the baseline in 11 of 12 backtest months; in December 2026 it scored 3.60% against 3.48%.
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
