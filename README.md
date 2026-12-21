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

12-month expanding-window walk-forward evaluation (`2026-01` through `2026-12`, `8,473` hourly rows). All features are strictly available at a 7-day forecast horizon (calendar, Ontario statutory holidays, HDD/CDD & weather, and 7-day/14-day demand lags).

| Model | MAPE (%) | WAPE (%) | RMSE (MW) | On-Peak MAPE (%) |
|---|---:|---:|---:|---:|
| **HistGradientBoosting (Weather-Aware)** | **3.56%** | **3.58%** | **753.05** | **3.83%** |
| SeasonalNaive_168h (Same Hour, Prior Week) | 6.57% | 6.64% | 1,495.86 | 7.78% |
| **Relative Improvement** | **-45.8%** | **-46.0%** | **-49.7%** | **-50.8%** |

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
