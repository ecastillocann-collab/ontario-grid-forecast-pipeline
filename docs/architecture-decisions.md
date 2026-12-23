# Architecture Decisions & FinOps Trade-Offs

This note explains the engineering and cost choices behind the Ontario Grid Load Forecasting & Peak Anomaly Pipeline. Every number below comes from files in this repository: the Gold CSVs in `data/gold/`, the pipeline code in `src/ontario_grid/`, the workflow in `.github/workflows/daily-refresh.yml`, and the run history of that workflow on GitHub Actions.

## 1. Why DuckDB + Parquet + GitHub Actions instead of Spark, Databricks, or an always-on warehouse

**The workload is small and batch-shaped.**

| Fact | Value | Where to verify |
|---|---|---|
| Observed hourly rows | 43,536 (`2022-01-01` to `2026-12-20`) | `data/gold/fact_hourly_load.csv`, `fact_pipeline_checks.csv` (`fact_hourly_load_row_count`) |
| Largest Gold table on disk | `fact_hourly_load.csv`, about 4.9 MB | repository file size |
| Silver Parquet | `silver_hourly_load.parquet`, about 1.9 MB (generated locally, not committed) | local run |
| DuckDB database | `ontario_grid.duckdb`, about 7.6 MB (generated locally, not committed) | local run |
| Sources | 4 public endpoints, no API key: IESO demand CSVs, Open-Meteo archive, Open-Meteo forecast, Open-Meteo Previous Runs | `src/ontario_grid/config.py` |
| Refresh cadence | Once per day at `08:30 America/Toronto` (EST), plus manual `workflow_dispatch` | `.github/workflows/daily-refresh.yml` |

**Measured run times on GitHub Actions** (hosted `ubuntu-latest` runner, before the forecast-weather backtest was added; that backtest reuses the same 12 monthly models and only adds scoring):

| Run | Trigger | Pipeline step | Full job (incl. dependency install, pytest, artifact upload) |
|---|---|---|---|
| [50801031452](https://github.com/ecastillocann-collab/ontario-grid-forecast-pipeline/actions/runs/50801031452) | `workflow_dispatch` | 52 s | 86 s |
| [50906550228](https://github.com/ecastillocann-collab/ontario-grid-forecast-pipeline/actions/runs/50906550228) | `schedule` | 56 s | 91 s |

**The cost decision.** DuckDB runs in-process on the runner, Parquet stores the Silver layer as columnar files, and GitHub Actions starts a runner only when the daily job runs. Nothing stays provisioned between runs. A Spark cluster, a Databricks workspace, or an always-on cloud warehouse would add cluster start-up time, idle capacity, and platform administration to process a dataset that fits comfortably in memory on one machine. For one daily batch over roughly 43.5k rows, that overhead buys nothing.

**Cost caveat, stated plainly.** This repository is public, and GitHub does not bill Actions minutes for standard runners on public repositories. The "$0" claim rests on that, not on a measured invoice. On a private repository, the same job would draw from the account's included minutes.

**Why DuckDB specifically.**
- It queries Parquet and pandas DataFrames directly, so Silver and Gold are written once to `ontario_grid.duckdb` and exported to CSV for Power BI without a separate load step (`silver.py`, `gold.py`).
- The test suite opens the same database read-only and checks that each Gold CSV matches its DuckDB table row for row (`tests/test_pipeline.py`).
- It is a single pip dependency (`requirements.txt`), so the CI setup is one `pip install` step.

## 2. When I would move to Spark, Fabric, or a cloud warehouse

The current design is right-sized, not a claim that DuckDB is always better. I would re-evaluate when one of these becomes true:

1. **Data volume or granularity outgrows one machine.** For example, moving from province-wide hourly demand to five-minute telemetry across many delivery points or feeders, where the working set no longer fits comfortably in memory.
2. **Many concurrent consumers.** If analysts, applications, and other pipelines need to query the warehouse at the same time, a single-file embedded database becomes a contention point. A served warehouse or lakehouse fits better.
3. **Platform standardization.** If the organization already runs Fabric, Databricks, or a cloud warehouse with governed access, lineage, and shared scheduling, fitting into that platform matters more than the per-run cost of one small job.
4. **Streaming or near-real-time needs.** The pipeline is a daily batch. Sub-hourly ingestion would call for a different design.
5. **Heavy distributed feature engineering or model training.** If the model work grew to large hyperparameter sweeps or many parallel backtests, distributed compute would start to pay for itself.

The medallion layout (Bronze raw snapshots, Silver validated and feature-engineered tables, Gold star schema) is deliberately the same pattern used in lakehouse platforms, so a migration would move layers rather than redesign them. The companion project, [Northbank 311](https://github.com/ecastillocann-collab/northbank-311-fabric-analytics), shows the same medallion pattern implemented on Microsoft Fabric with PySpark and Delta Lake.

## 3. Why HistGradientBoostingRegressor with a walk-forward backtest

**Model.** `sklearn.ensemble.HistGradientBoostingRegressor` with `max_iter=350`, `learning_rate=0.05`, `max_leaf_nodes=63`, `min_samples_leaf=20`, `l2_regularization=1.0`, and `random_state=42` (`forecast.py`). The fixed seed keeps reruns reproducible.

**Features (25; calendar and demand-history features are known at a 7-day horizon, weather features are not).**
- Calendar: hour, day of week, month, day of year, weekend flag, Ontario statutory holiday flag, and flags for the day before and after a holiday.
- Cyclical encodings: sine and cosine of hour and day of year.
- Weather: temperature, apparent temperature, relative humidity, wind speed, heating and cooling degree days (base 18 °C) and their squares, 24-hour rolling mean temperature, and 24-hour lagged temperature.
- Demand history: 168-hour and 336-hour lags (same hour, one and two weeks earlier) and a 168-hour rolling mean shifted by 168 hours.

Silver also computes `lag_24h` and a 24-hour rolling demand mean, but neither is in the model's feature list. At a 7-day horizon those values are not yet observed for most of the forecast window, so leaving them out avoids leakage.

**Evaluation.** A 12-month expanding-window walk-forward backtest: for each month from `2026-01` to `2026-12`, the model trains only on earlier months and predicts that month. That gives 8,473 out-of-sample hours. Each monthly model is scored on the same hours with archived forecast weather and with observed weather (an upper bound, because it assumes a perfect weather forecast). The headline is the archived forecast weather (realistic) run with a 7-day rolling origin, because its leads of 1 to 7 days match the live forecast. A second forecast-weather run with day-of-month leads is kept as a sensitivity check.

| Slice (MAPE unless noted) | Headline: archived forecast weather, 7-day rolling origin | Seasonal Naive (168h) | Headline vs Naive | Observed weather (upper bound) |
|---|---:|---:|---:|---:|
| All hours | 4.50% | 6.57% | -31.5% | 3.56% |
| On-Peak hours | 5.01% | 7.78% | -35.6% | 3.83% |
| Summer (Jun–Aug, row-weighted) | 6.23% | 9.60% | -35.1% | 3.94% |
| Winter (row-weighted) | 3.07% | 5.14% | -40.2% | 3.07% |
| Spring (row-weighted) | 4.13% | 6.02% | -31.4% | 3.61% |
| Fall (row-weighted) | 4.34% | 5.28% | -17.8% | 3.54% |
| WAPE (all hours) | 4.61% | 6.64% | -30.6% | 3.58% |
| RMSE (all hours) | 1,060.86 MW | 1,495.86 MW | -29.1% | 753.05 MW |

**Limitation.** In the headline run the model beat the baseline in 11 of the 12 backtest months. It lost in `2026-12` (3.90% vs 3.48%), and `2026-10` was close (3.77% vs 3.94%). The day-of-month sensitivity check won 10 of 12, losing `2026-10` (4.09%) and `2026-12` (4.10%). On observed weather it lost only in `2026-12` (3.60% vs 3.48%). The overall gain is real, but it is not uniform month to month.

### Scoring on archived forecast weather

**Source.** The Open-Meteo Previous Runs API gives, for each hour, the value predicted about N days earlier (`<variable>_previous_dayN`). Bronze caches one fixed pull for `2026-01-01` to `2026-12-20`: 8,496 hours, four variables, leads 1 to 7, plus the lead-0 values for reference. It has no nulls and covers all 8,473 scored hours. Lead 8 is empty in the API, so 7 days is the longest lead available. The file is committed so the result can be reproduced.

**Training does not change.** Each monthly model is fitted once, on observed weather from earlier months, and scored on each weather version (`forecast.py`, `forecast_weather.py`).

**Lead mapping, 7-day rolling origin (headline).** The live forecast has its origin at the last observed day and covers the next 7 days. This run copies that: consecutive 7-day blocks start on `2026-01-01`, and with the origin at the end of day D, days D+1 to D+7 get leads 1 to 7. Starting on the first scored day covers every row; the last block has 4 days. Leads 1 to 7 have between 1,200 and 1,224 rows each. It scores 4.50% MAPE, 4.61% WAPE, 1,060.86 MW RMSE, and 5.01% On-Peak MAPE, and beats the baseline in 11 of 12 months. Error grows with lead, from 3.97% at lead 1 to 5.35% at lead 7. The monthly models are reused, so a block that crosses a month end is partly scored by a model trained on up to 6 days after its origin.

**Lead mapping, day of month (sensitivity check).** Lead = min(day of month, 7).

| Day of month | Forecast used | Scored rows |
|---|---|---:|
| 1 to 6 | `previous_day1` to `previous_day6` | 288 each |
| 7 and later | `previous_day7` | 6,745 |

A month is predicted in one shot, so the horizon on day 8 and later is 8 to 31 days, longer than the 7-day lead used. That makes the weather somewhat optimistic for a true month-ahead forecast. The demand lags have the same limit: they look back 7 and 14 days, so later in the month they use demand from inside that month. This run is best read as a mostly 7-day-ahead forecast from a model refitted monthly, not as a month-ahead forecast. It scores 4.68% MAPE, 4.78% WAPE, 1,066.47 MW RMSE, and 5.28% On-Peak MAPE, and beats the baseline in 10 of 12 months. It is kept as a sensitivity check because 80% of its rows use the longest lead.

**Weather features.** Degree days, their squares, the 24-hour rolling mean, and the 24-hour lag are all rebuilt from the lead-mapped series on a continuous hourly timeline. For the first 24 hours of the pull, observed temperatures from `2025-12-31` supply the lag and fill the rolling window. On the first day of each later month or block, these two features come from the previous day's lead-7 forecast, although a live run would already have that day's observed temperature. This is slightly pessimistic: using observed values there would change MAPE by 0.05 points in the headline run and 0.005 points in the day-of-month run.

**Missing values.** If any forecast-weather feature is missing, the row uses all of its observed weather features and is counted as a fallback. There were 0 fallbacks. The pull has a fixed end date, so hours after `2026-12-20` will be fallbacks in later runs. Extend `PREVIOUS_RUNS_END` in `config.py` as the backtest window moves on; otherwise the forecast-weather scores will drift toward the upper bound. Counts are in `data/gold/realistic_backtest_report.json`.

**What the gap contains.** The difference from the upper bound is not only forecast error. Even the lead-0 values differ from the observed series (temperature RMSE 1.62 °C, against 1.98 °C at lead 1 and 3.66 °C at lead 7), because the archive and the forecast API are different weather products. The live forecast has the same mismatch, since it is trained on one and scored on the other.

**Table design.** The new results are extra `model_name` values in `fact_backtest_summary`, not a new column. The Power BI table definition reads exactly 9 columns and its measures filter on exact model names, so the columns did not have to change. The headline rows, `HistGradientBoosting_ForecastWeather_7dOrigin`, come first, and the model accuracy measures filter on that name (`MODEL_NAME_HEADLINE` in `config.py`). `HistGradientBoosting_ForecastWeather` is the day-of-month sensitivity check, and `HistGradientBoosting` still means observed weather (upper bound).

**Anomaly detection still uses observed weather.** It asks whether demand was unusual given the weather that occurred, so observed weather is the right input.

**Why this model over a naive baseline.** Seasonal Naive repeats the same hour from the prior week. It cannot react to a weather forecast, a holiday falling on a different weekday, or a seasonal shift. The largest gap in percentage points is in summer (6.23% vs 9.60%), where cooling load swings with temperature.

**Why this model over deep learning.**
- The dataset is tabular and modest: 43.5k rows with engineered calendar, weather, and lag features. Gradient-boosted trees are a strong, well-understood fit for that shape.
- Training is fast enough on a CPU runner to refit 12 monthly backtest models, year-block cross-validation models for the earlier history, and the final production model in one pipeline step of under a minute.
- The feature set is explicit and auditable, which makes it easier to explain a forecast to an operations audience.
- This repository does not benchmark a deep learning model, so I do not claim one would be worse. The claim is that the simpler model cuts RMSE by 29.1% against the baseline in the headline run and fits the compute budget. A neural model would need to beat 4.50% MAPE on the same backtest by enough to justify the extra complexity.

**Uncertainty.** The 90% prediction interval is calibrated per hour of day from the 5th and 95th percentiles of the backtest residuals. The live forecast uses forecast weather, so its interval now uses the forecast-weather residuals from the day-of-month run. The published 7-day forecast (`2026-12-21` to `2026-12-27`) has an average band width of about 2,816 MW, up from about 1,998 MW with the observed-weather residuals.

| Interval calibrated on | Scored on | Coverage | Coverage, held-out month |
|---|---|---:|---:|
| **Forecast-weather residuals (in use)** | **Headline run: 7-day rolling origin** | **92.0%** | n/a |
| Forecast-weather residuals (in use) | Sensitivity check: day-of-month leads (the calibration run) | 89.8% | 88.5% |
| Observed-weather residuals (previous method) | Sensitivity check: day-of-month leads | 78.2% | n/a |
| Observed-weather residuals | Observed weather (upper bound) | 89.8% | 88.9% |

The headline coverage of 92.0% applies the interval in use to the headline run's 8,473 hours. It is not an independent test: the calibration run covers the same hours with the same models, and differs only in weather lead. Coverage measured on the calibration residuals (the 89.8% rows) is optimistic. The held-out column calibrates on the other 11 months and tests on the month left out, within the same run. The interval in use is slightly wide for the live 7-day horizon because most of its calibration rows are at lead 7. I kept it because it errs on the cautious side.

## 4. How the layers prevent silent forecast drift

**Bronze: traceable raw inputs.**
- Every downloaded file is recorded in `data/bronze/manifest.json` with its source URL, SHA-256 hash, byte size, and fetch time. The manifest tracks 12 files.
- Prior-year IESO and archive files, and the archived forecast-weather pull, are treated as immutable and reused when the local hash matches the manifest. Current-year and forecast files are refreshed each run.
- HTTP requests retry up to 3 times with backoff, then raise an error, so a failed download stops the run instead of producing partial data (`bronze.py`).

**Silver: quarantine instead of silent drops.** Rows that fail validation are written to `silver_rejects` (DuckDB table and `data/silver/silver_rejects.parquet`) with a `reject_reason`, not discarded. The gate checks for invalid dates, invalid hours, duplicate `(date, hour)` keys, null demand, demand out of range (Ontario demand 1–40,000 MW, market demand up to 45,000 MW), missing weather, and temperature outside -50 °C to 50 °C. It also builds the full expected hourly grid and records any missing hour as `missing_hour_gap`.

On the verified run, `silver_rejects` holds 24 rows, all `missing_hour_gap`, spread between `2025-05-01` and `2026-12-20`. No rows were rejected for bad values.

**Idempotent rebuilds.** Silver and Gold tables are written with `CREATE OR REPLACE`, and Silver Parquet files are overwritten. Rerunning the pipeline rebuilds each layer from Bronze rather than appending, so reruns do not duplicate rows. The Gold primary-key check confirms zero duplicate `(date_key, hour_num)` keys.

**Gold: nine published quality checks** (`data/gold/fact_pipeline_checks.csv`, all `PASS` on the verified run):

| Layer | Check | What it guards |
|---|---|---|
| bronze | `manifest_files_present` | At least 10 source files tracked |
| silver | `quarantine_reject_count` | Records how many rows were quarantined (informational, always recorded as PASS) |
| gold | `fact_hourly_load_row_count` | At least 35,000 hourly rows, so a truncated source is visible |
| gold | `fact_hourly_load_pk_unique` | No duplicate hourly keys |
| gold | `fact_hourly_load_no_null_core` | No nulls in demand or temperature |
| forecast | `backtest_beats_seasonal_naive` | Headline run still beats the baseline on MAPE, WAPE, RMSE, and On-Peak MAPE. `pytest` separately checks the sensitivity check and the observed-weather run |
| forecast | `forecast_7d_row_count` | Exactly 168 forecast hours |
| forecast | `forecast_90pct_interval_ordered` | `lower_90_mw <= forecast_mw <= upper_90_mw` |
| anomaly | `weather_adjusted_anomalies_detected` | Anomaly detection produced results |

**How failures actually surface.** The Gold layer records a failed check as `FAIL` in `fact_pipeline_checks`, but it does not stop the pipeline by itself. The enforcement step is `pytest`, which runs right after the pipeline in the daily workflow. `tests/test_pipeline.py` fails if any pipeline check is not `PASS`, if the model no longer beats the baseline on observed or forecast weather, if schemas drift, if Gold CSVs and DuckDB tables disagree, or if the 7-day baseline is missing. A failed test fails the Actions run, so the problem is visible in the run history instead of passing quietly. One known limit: the workflow uploads Gold artifacts but does not commit refreshed Gold CSVs back to the repository, and it sends no separate alert beyond the failed-run status.

## 5. Summary

| Decision | Choice | Reason |
|---|---|---|
| Compute | DuckDB in-process on a GitHub Actions runner | 43.5k rows, one daily batch, full job about 1.5 minutes |
| Storage | Parquet for Silver, DuckDB plus CSV for Gold | Columnar local files, direct Power BI CSV import |
| Scheduling | Daily GitHub Actions cron plus manual dispatch | No always-on infrastructure |
| Model | HistGradientBoostingRegressor, 25 features (calendar and demand lags known 7 days ahead; weather from forecasts) | 4.50% vs 6.57% MAPE on archived forecast weather, 7-day rolling origin (3.56% on observed weather, the upper bound), fast CPU training, auditable features |
| Evaluation | 12-month walk-forward backtest scored on archived forecast weather with a 7-day rolling origin; day-of-month leads as a sensitivity check and observed weather as the upper bound | Out-of-sample results by month, season, and TOU period |
| Data quality | SHA-256 manifest, `silver_rejects` quarantine, 9 Gold checks, pytest gate in CI | Bad or missing data is recorded and surfaced, not silently absorbed |
