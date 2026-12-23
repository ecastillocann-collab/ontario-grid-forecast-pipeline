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
| Sources | 3 public endpoints, no API key: IESO demand CSVs, Open-Meteo archive, Open-Meteo forecast | `src/ontario_grid/config.py` |
| Refresh cadence | Once per day at `08:30 America/Toronto` (EST), plus manual `workflow_dispatch` | `.github/workflows/daily-refresh.yml` |

**Measured run times on GitHub Actions** (hosted `ubuntu-latest` runner):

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

**Evaluation.** A 12-month expanding-window walk-forward backtest: for each month from `2026-01` to `2026-12`, the model trains only on earlier months and predicts that month. That gives 8,473 out-of-sample hours. The backtest uses observed weather for the predicted month (Open-Meteo archive, with gaps filled from recent past values in the Open-Meteo forecast API), so its metrics are an upper bound on live accuracy. The live 7-day forecast uses Open-Meteo forecast weather, which carries its own error.

| Slice | HistGradientBoosting MAPE | Seasonal Naive (168h) MAPE | Change |
|---|---:|---:|---:|
| All hours | 3.56% | 6.57% | -45.8% |
| On-Peak hours | 3.83% | 7.78% | -50.8% |
| Summer (Jun–Aug, row-weighted) | 3.94% | 9.60% | -59.0% |
| Winter (row-weighted) | 3.07% | 5.14% | -40.2% |
| Spring (row-weighted) | 3.61% | 6.02% | -40.1% |
| Fall (row-weighted) | 3.54% | 5.28% | -32.9% |
| RMSE (all hours) | 753.05 MW | 1,495.86 MW | -49.7% |

**Honest limitation.** The model beat the baseline in 11 of the 12 backtest months. In `2026-12` it scored 3.60% MAPE against 3.48% for Seasonal Naive, and in `2026-10` the margin was narrow (3.34% vs 3.94%). The overall gain is real, but it is not uniform month to month.

**Why this model over a naive baseline.** Seasonal Naive repeats the same hour from the prior week. It cannot react to a weather forecast, a holiday falling on a different weekday, or a seasonal shift. The largest gap is in summer, where cooling load swings with temperature and the baseline's error reaches 9.60%.

**Why this model over deep learning.**
- The dataset is tabular and modest: 43.5k rows with engineered calendar, weather, and lag features. Gradient-boosted trees are a strong, well-understood fit for that shape.
- Training is fast enough on a CPU runner to refit 12 monthly backtest models, year-block cross-validation models for the earlier history, and the final production model in one pipeline step of under a minute.
- The feature set is explicit and auditable, which makes it easier to explain a forecast to an operations audience.
- This repository does not benchmark a deep learning model, so I do not claim one would be worse. The claim is that the simpler model already halves RMSE against the baseline and fits the compute budget. A neural model would need to beat 3.56% MAPE by enough to justify the extra complexity.

**Uncertainty.** The 90% prediction interval is calibrated per hour of day from the 5th and 95th percentiles of the walk-forward residuals (`forecast.py`). The published 7-day forecast (`2026-12-21` to `2026-12-27`) has an average band width of about 1,998 MW.

## 4. How the layers prevent silent forecast drift

**Bronze: traceable raw inputs.**
- Every downloaded file is recorded in `data/bronze/manifest.json` with its source URL, SHA-256 hash, byte size, and fetch time. The manifest tracks 11 files.
- Prior-year IESO and archive files are treated as immutable and reused when the local hash matches the manifest. Current-year and forecast files are refreshed each run.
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
| forecast | `backtest_beats_seasonal_naive` | Model still beats the baseline on MAPE, WAPE, RMSE, and On-Peak MAPE |
| forecast | `forecast_7d_row_count` | Exactly 168 forecast hours |
| forecast | `forecast_90pct_interval_ordered` | `lower_90_mw <= forecast_mw <= upper_90_mw` |
| anomaly | `weather_adjusted_anomalies_detected` | Anomaly detection produced results |

**How failures actually surface.** The Gold layer records a failed check as `FAIL` in `fact_pipeline_checks`, but it does not stop the pipeline by itself. The enforcement step is `pytest`, which runs right after the pipeline in the daily workflow. `tests/test_pipeline.py` fails if any pipeline check is not `PASS`, if the model no longer beats the baseline, if schemas drift, if Gold CSVs and DuckDB tables disagree, or if the 7-day baseline is missing. A failed test fails the Actions run, so the problem is visible in the run history instead of passing quietly. One known limit: the workflow uploads Gold artifacts but does not commit refreshed Gold CSVs back to the repository, and it sends no separate alert beyond the failed-run status.

## 5. Summary

| Decision | Choice | Reason |
|---|---|---|
| Compute | DuckDB in-process on a GitHub Actions runner | 43.5k rows, one daily batch, full job about 1.5 minutes |
| Storage | Parquet for Silver, DuckDB plus CSV for Gold | Columnar local files, direct Power BI CSV import |
| Scheduling | Daily GitHub Actions cron plus manual dispatch | No always-on infrastructure |
| Model | HistGradientBoostingRegressor, 25 features (calendar and demand lags known 7 days ahead; weather observed in the backtest, forecast in live runs) | 3.56% vs 6.57% MAPE, fast CPU training, auditable features |
| Evaluation | 12-month walk-forward backtest | Out-of-sample results by month, season, and TOU period |
| Data quality | SHA-256 manifest, `silver_rejects` quarantine, 9 Gold checks, pytest gate in CI | Bad or missing data is recorded and surfaced, not silently absorbed |
