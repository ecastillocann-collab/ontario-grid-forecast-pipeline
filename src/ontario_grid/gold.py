from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any

import duckdb
import pandas as pd

from ontario_grid.config import (
    ANOMALY_Z_THRESHOLD,
    MODEL_NAME_BASELINE,
    MODEL_NAME_HEADLINE,
    MODEL_NAME_ML,
    MODEL_NAME_ML_FORECAST_WX,
    PipelinePaths,
    hour_peak_period,
    month_to_season,
)
from ontario_grid.holidays_on import ontario_statutory_holidays

MONTH_NAMES = {
    1: "January",
    2: "February",
    3: "March",
    4: "April",
    5: "May",
    6: "June",
    7: "July",
    8: "August",
    9: "September",
    10: "October",
    11: "November",
    12: "December",
}

DAY_NAMES = {
    0: "Monday",
    1: "Tuesday",
    2: "Wednesday",
    3: "Thursday",
    4: "Friday",
    5: "Saturday",
    6: "Sunday",
}


def build_dim_date(min_d: date, max_d: date) -> pd.DataFrame:
    dates = pd.date_range(min_d, max_d, freq="D")
    years = sorted(dates.year.unique().tolist())
    holiday_set: set[date] = set()
    for y in years:
        holiday_set.update(ontario_statutory_holidays(int(y)).keys())

    return pd.DataFrame(
        {
            "date_key": dates.strftime("%Y%m%d").astype("int64"),
            "date": dates.strftime("%Y-%m-%d"),
            "year": dates.year.astype("int64"),
            "month": dates.month.astype("int64"),
            "month_name": [MONTH_NAMES[m] for m in dates.month],
            "quarter": ((dates.month - 1) // 3 + 1).astype("int64"),
            "day_of_week": [DAY_NAMES[d] for d in dates.dayofweek],
            "is_weekend": dates.dayofweek.isin([5, 6]),
            "is_ontario_holiday": [d.date() in holiday_set for d in dates],
            "season": [month_to_season(m) for m in dates.month],
        }
    )


def build_dim_hour() -> pd.DataFrame:
    rows = []
    for h in range(1, 25):
        start_h = f"{h - 1:02d}:00"
        end_h = f"{h:02d}:00"
        rows.append(
            {
                "hour_num": h,
                "hour_label": f"{start_h}-{end_h}",
                "peak_period": hour_peak_period(h),
            }
        )
    return pd.DataFrame(rows)


def run_gold_layer(
    enriched_load_df: pd.DataFrame,
    fact_forecast_7d: pd.DataFrame,
    fact_backtest_summary: pd.DataFrame,
    *,
    bronze_file_count: int,
    reject_count: int,
    backtest_report: dict[str, Any],
    paths: PipelinePaths | None = None,
) -> dict[str, Any]:
    """Publish Gold star-schema tables to DuckDB and CSVs, plus fact_pipeline_checks and the backtest report JSON."""
    paths = paths or PipelinePaths()
    paths.ensure_dirs()
    run_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. Build Dimensions covering full history + 7-day forecast
    min_d = pd.to_datetime(enriched_load_df["date"]).min().date()
    max_fc_date_key = int(fact_forecast_7d["date_key"].max())
    max_d = datetime.strptime(str(max_fc_date_key), "%Y%m%d").date()

    dim_date = build_dim_date(min_d, max_d)
    dim_hour = build_dim_hour()

    # 2. Finalize fact_hourly_load column order
    fact_hourly_load = enriched_load_df[
        [
            "date_key",
            "hour_num",
            "timestamp_local",
            "ontario_demand_mw",
            "market_demand_mw",
            "temp_c",
            "apparent_temp_c",
            "hdd",
            "cdd",
            "expected_demand_mw",
            "residual_mw",
            "residual_zscore",
            "is_anomaly",
            "anomaly_type",
            "anomaly_severity",
            "anomaly_driver",
        ]
    ].copy()

    # Round numeric columns cleanly for Power BI CSV export
    for col in ("ontario_demand_mw", "market_demand_mw", "temp_c", "apparent_temp_c", "expected_demand_mw", "residual_mw"):
        fact_hourly_load[col] = fact_hourly_load[col].round(2)
    for col in ("hdd", "cdd"):
        fact_hourly_load[col] = fact_hourly_load[col].round(4)

    # 3. Build fact_pipeline_checks
    ml_all = fact_backtest_summary[
        (fact_backtest_summary["eval_month"] == "ALL") & (fact_backtest_summary["model_name"] == MODEL_NAME_HEADLINE)
    ].iloc[0]
    base_all = fact_backtest_summary[
        (fact_backtest_summary["eval_month"] == "ALL") & (fact_backtest_summary["model_name"] == MODEL_NAME_BASELINE)
    ].iloc[0]

    obs_all = fact_backtest_summary[
        (fact_backtest_summary["eval_month"] == "ALL") & (fact_backtest_summary["model_name"] == MODEL_NAME_ML)
    ].iloc[0]
    fw_all = fact_backtest_summary[
        (fact_backtest_summary["eval_month"] == "ALL")
        & (fact_backtest_summary["model_name"] == MODEL_NAME_ML_FORECAST_WX)
    ].iloc[0]

    dup_pk = int(fact_hourly_load.duplicated(subset=["date_key", "hour_num"]).sum())
    null_demand = int(fact_hourly_load["ontario_demand_mw"].isna().sum())
    null_temp = int(fact_hourly_load["temp_c"].isna().sum())
    anomaly_count = int(fact_hourly_load["is_anomaly"].sum())
    beats_baseline = (
        float(ml_all["mape"]) < float(base_all["mape"])
        and float(ml_all["wape"]) < float(base_all["wape"])
        and float(ml_all["rmse_mw"]) < float(base_all["rmse_mw"])
        and float(ml_all["peak_mape"]) < float(base_all["peak_mape"])
    )
    interval_valid = bool(
        (fact_forecast_7d["lower_90_mw"] <= fact_forecast_7d["forecast_mw"]).all()
        and (fact_forecast_7d["forecast_mw"] <= fact_forecast_7d["upper_90_mw"]).all()
    )

    checks = [
        ("bronze", "manifest_files_present", "PASS" if bronze_file_count >= 10 else "FAIL", float(bronze_file_count), "Bronze IESO + Open-Meteo files tracked in SHA-256 manifest"),
        ("silver", "quarantine_reject_count", "PASS", float(reject_count), "Rows quarantined in silver_rejects by DQ gate"),
        ("gold", "fact_hourly_load_row_count", "PASS" if len(fact_hourly_load) >= 35000 else "FAIL", float(len(fact_hourly_load)), f"Hourly demand rows from {min_d.isoformat()} to {pd.to_datetime(enriched_load_df['date']).max().date().isoformat()}"),
        ("gold", "fact_hourly_load_pk_unique", "PASS" if dup_pk == 0 else "FAIL", float(dup_pk), "Zero duplicate (date_key, hour_num) primary keys"),
        ("gold", "fact_hourly_load_no_null_core", "PASS" if (null_demand == 0 and null_temp == 0) else "FAIL", float(null_demand + null_temp), "Zero nulls in ontario_demand_mw and temp_c"),
        ("forecast", "backtest_beats_seasonal_naive", "PASS" if beats_baseline else "FAIL", round(float(base_all["mape"]) - float(ml_all["mape"]), 4), f"ML MAPE {ml_all['mape']:.2f}% on archived forecast weather, 7-day rolling origin (headline) vs SeasonalNaive {base_all['mape']:.2f}%; {fw_all['mape']:.2f}% day-of-month leads (sensitivity check); {obs_all['mape']:.2f}% observed weather (upper bound)"),
        ("forecast", "forecast_7d_row_count", "PASS" if len(fact_forecast_7d) == 168 else "FAIL", float(len(fact_forecast_7d)), "168 hourly rows for 7-day forward horizon"),
        ("forecast", "forecast_90pct_interval_ordered", "PASS" if interval_valid else "FAIL", 1.0 if interval_valid else 0.0, "lower_90_mw <= forecast_mw <= upper_90_mw"),
        ("anomaly", "weather_adjusted_anomalies_detected", "PASS" if anomaly_count > 0 else "FAIL", float(anomaly_count), f"Hours with |residual_zscore| >= {ANOMALY_Z_THRESHOLD}"),
    ]

    fact_pipeline_checks = pd.DataFrame(
        [
            {
                "run_ts": run_ts,
                "layer": layer,
                "check_name": name,
                "status": status,
                "metric_value": val,
                "notes": notes,
            }
            for layer, name, status, val, notes in checks
        ]
    )

    # 4. Write all 6 Gold tables to DuckDB AND CSVs
    gold_tables: dict[str, pd.DataFrame] = {
        "dim_date": dim_date,
        "dim_hour": dim_hour,
        "fact_hourly_load": fact_hourly_load,
        "fact_forecast_7d": fact_forecast_7d,
        "fact_backtest_summary": fact_backtest_summary,
        "fact_pipeline_checks": fact_pipeline_checks,
    }

    csv_paths: dict[str, str] = {}
    row_counts: dict[str, int] = {}

    con = duckdb.connect(str(paths.duckdb_path))
    try:
        for table_name, tdf in gold_tables.items():
            csv_path = paths.gold / f"{table_name}.csv"
            tdf.to_csv(csv_path, index=False)
            csv_paths[table_name] = str(csv_path)
            row_counts[table_name] = int(len(tdf))

            con.register(f"_tmp_{table_name}", tdf)
            con.execute(f"CREATE OR REPLACE TABLE {table_name} AS SELECT * FROM _tmp_{table_name}")
    finally:
        con.close()

    # Interval coverage, lead mapping and forecast-weather DQ counts behind the realistic backtest
    report_path = paths.gold / "realistic_backtest_report.json"
    report_path.write_text(json.dumps(backtest_report, indent=2) + "\n", encoding="utf-8")

    return {
        "csv_paths": csv_paths,
        "row_counts": row_counts,
        "duckdb_path": str(paths.duckdb_path),
        "all_checks_passed": bool((fact_pipeline_checks["status"] == "PASS").all()),
    }
