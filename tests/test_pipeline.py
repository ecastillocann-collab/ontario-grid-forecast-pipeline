from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from ontario_grid.config import (
    ANOMALY_Z_THRESHOLD,
    DUCKDB_PATH,
    GOLD_DIR,
    MANIFEST_PATH,
    MODEL_NAME_BASELINE,
    MODEL_NAME_ML,
)

EXPECTED_SCHEMAS: dict[str, list[str]] = {
    "dim_date": [
        "date_key",
        "date",
        "year",
        "month",
        "month_name",
        "quarter",
        "day_of_week",
        "is_weekend",
        "is_ontario_holiday",
        "season",
    ],
    "dim_hour": ["hour_num", "hour_label", "peak_period"],
    "fact_hourly_load": [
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
    ],
    "fact_forecast_7d": [
        "forecast_run_ts",
        "date_key",
        "hour_num",
        "timestamp_local",
        "temp_c_forecast",
        "forecast_mw",
        "lower_90_mw",
        "upper_90_mw",
        "baseline_mw",
    ],
    "fact_backtest_summary": [
        "eval_month",
        "season",
        "hour_group",
        "model_name",
        "mape",
        "wape",
        "rmse_mw",
        "peak_mape",
        "row_count",
    ],
    "fact_pipeline_checks": [
        "run_ts",
        "layer",
        "check_name",
        "status",
        "metric_value",
        "notes",
    ],
}


def test_bronze_manifest_exists_and_has_sha256() -> None:
    assert MANIFEST_PATH.exists(), "Bronze manifest.json missing"
    data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert data["file_count"] >= 10
    for entry in data["files"]:
        assert len(entry["sha256"]) == 64
        assert entry["bytes"] > 0


@pytest.mark.parametrize("table_name,required_cols", list(EXPECTED_SCHEMAS.items()))
def test_gold_csv_schema_non_empty_and_matches_duckdb(table_name: str, required_cols: list[str]) -> None:
    csv_path = GOLD_DIR / f"{table_name}.csv"
    assert csv_path.exists(), f"Missing Gold CSV: {csv_path}"
    df = pd.read_csv(csv_path)
    assert len(df) > 0, f"Gold CSV {table_name} is empty"
    for col in required_cols:
        assert col in df.columns, f"Missing required column {col} in {table_name}.csv"

    con = duckdb.connect(str(DUCKDB_PATH), read_only=True)
    try:
        db_count = con.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
    finally:
        con.close()
    assert db_count == len(df), f"Row count mismatch between DuckDB ({db_count}) and CSV ({len(df)}) for {table_name}"


def test_dim_hour_complete() -> None:
    df = pd.read_csv(GOLD_DIR / "dim_hour.csv")
    assert len(df) == 24
    assert df["hour_num"].tolist() == list(range(1, 25))
    assert set(df["peak_period"].unique()) == {"Off-Peak", "Mid-Peak", "On-Peak"}


def test_fact_hourly_load_pk_nulls_and_star_integrity() -> None:
    load = pd.read_csv(GOLD_DIR / "fact_hourly_load.csv")
    dim_date = pd.read_csv(GOLD_DIR / "dim_date.csv")
    dim_hour = pd.read_csv(GOLD_DIR / "dim_hour.csv")

    assert len(load) >= 35000, f"Expected >= 35,000 hourly rows, got {len(load)}"
    assert load.duplicated(subset=["date_key", "hour_num"]).sum() == 0
    for col in ("date_key", "hour_num", "timestamp_local", "ontario_demand_mw", "market_demand_mw", "temp_c", "expected_demand_mw", "residual_zscore"):
        assert load[col].isna().sum() == 0, f"Unexpected nulls in {col}"

    assert (load["ontario_demand_mw"] > 0).all()
    assert (load["ontario_demand_mw"] <= 40000).all()
    assert set(load["date_key"]).issubset(set(dim_date["date_key"]))
    assert set(load["hour_num"]).issubset(set(dim_hour["hour_num"]))


def test_backtest_beats_seasonal_naive_baseline() -> None:
    bt = pd.read_csv(GOLD_DIR / "fact_backtest_summary.csv")
    ml = bt[(bt["eval_month"] == "ALL") & (bt["model_name"] == MODEL_NAME_ML)].iloc[0]
    base = bt[(bt["eval_month"] == "ALL") & (bt["model_name"] == MODEL_NAME_BASELINE)].iloc[0]

    assert ml["mape"] < base["mape"], f"ML MAPE ({ml['mape']}) did not beat baseline ({base['mape']})"
    assert ml["wape"] < base["wape"], f"ML WAPE ({ml['wape']}) did not beat baseline ({base['wape']})"
    assert ml["rmse_mw"] < base["rmse_mw"], f"ML RMSE ({ml['rmse_mw']}) did not beat baseline ({base['rmse_mw']})"
    assert ml["peak_mape"] < base["peak_mape"], f"ML Peak MAPE ({ml['peak_mape']}) did not beat baseline ({base['peak_mape']})"


def test_anomaly_detection_populated_and_consistent() -> None:
    load = pd.read_csv(GOLD_DIR / "fact_hourly_load.csv")
    anomalies = load[load["is_anomaly"] == True]  # noqa: E712
    assert len(anomalies) > 0, "No anomalies detected"
    assert (anomalies["residual_zscore"].abs() >= ANOMALY_Z_THRESHOLD).all()
    assert (anomalies["anomaly_type"] != "Normal").all()

    normal = load[load["is_anomaly"] == False]  # noqa: E712
    assert (normal["residual_zscore"].abs() < ANOMALY_Z_THRESHOLD).all()
    assert (normal["anomaly_type"] == "Normal").all()


def test_forecast_7d_horizon_and_intervals() -> None:
    fc = pd.read_csv(GOLD_DIR / "fact_forecast_7d.csv")
    dim_date = pd.read_csv(GOLD_DIR / "dim_date.csv")

    assert len(fc) == 168, f"Expected 168 forecast rows (7d x 24h), got {len(fc)}"
    assert fc.duplicated(subset=["date_key", "hour_num"]).sum() == 0
    assert fc["forecast_mw"].isna().sum() == 0
    assert (fc["lower_90_mw"] <= fc["forecast_mw"]).all()
    assert (fc["forecast_mw"] <= fc["upper_90_mw"]).all()
    assert set(fc["date_key"]).issubset(set(dim_date["date_key"]))


def test_silver_rejects_table_exists_and_pipeline_checks_pass() -> None:
    con = duckdb.connect(str(DUCKDB_PATH), read_only=True)
    try:
        tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
    finally:
        con.close()
    assert "silver_rejects" in tables
    assert "silver_hourly_load" in tables

    checks = pd.read_csv(GOLD_DIR / "fact_pipeline_checks.csv")
    assert (checks["status"] == "PASS").all(), f"Failed pipeline checks: {checks[checks['status'] != 'PASS'].to_dict(orient='records')}"

def test_forecast_7d_baseline_populated_from_prior_week() -> None:
    fc = pd.read_csv(GOLD_DIR / "fact_forecast_7d.csv")
    assert len(fc) == 168
    assert fc["baseline_mw"].isna().sum() == 0, "baseline_mw has nulls in fact_forecast_7d.csv"
    assert (fc["baseline_mw"] > 0).all()

    con = duckdb.connect(str(DUCKDB_PATH), read_only=True)
    try:
        nulls, nonpos, n = con.execute(
            "SELECT COUNT(*) FILTER (WHERE baseline_mw IS NULL), "
            "COUNT(*) FILTER (WHERE baseline_mw <= 0), COUNT(*) FROM fact_forecast_7d"
        ).fetchone()
        load = con.execute(
            "SELECT timestamp_local, ontario_demand_mw FROM fact_hourly_load"
        ).fetchdf()
    finally:
        con.close()
    assert n == 168 and nulls == 0 and nonpos == 0

    # Exact same-hour prior-week match against fact_hourly_load where history exists
    load["timestamp_local"] = pd.to_datetime(load["timestamp_local"])
    hist = load.set_index("timestamp_local")["ontario_demand_mw"]
    prior = pd.to_datetime(fc["timestamp_local"]) - pd.Timedelta(days=7)
    matched = prior.map(hist)
    exact = matched.notna()
    assert exact.sum() > 0
    assert (fc.loc[exact, "baseline_mw"].round(2) == matched[exact].round(2)).all()
