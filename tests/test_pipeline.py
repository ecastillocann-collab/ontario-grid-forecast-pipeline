from __future__ import annotations

import json
import re
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from ontario_grid.bronze import ingest_previous_runs, sha256_file
from ontario_grid.config import (
    ANOMALY_Z_THRESHOLD,
    BRONZE_DIR,
    DUCKDB_PATH,
    GOLD_DIR,
    MANIFEST_PATH,
    MODEL_NAME_BASELINE,
    MODEL_NAME_HEADLINE,
    MODEL_NAME_ML,
    MODEL_NAME_ML_FORECAST_WX,
    MODEL_NAME_ML_LIVE_LIKE,
    PREVIOUS_RUNS_FILE,
    PROJECT_ROOT,
    PipelinePaths,
)
from ontario_grid.forecast_weather import (
    WEATHER_COLS,
    WEATHER_FEATURE_COLS,
    build_weather_features,
    monthly_lead,
    rolling_origin_lead,
    with_forecast_weather,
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


@pytest.mark.parametrize("name", [MODEL_NAME_HEADLINE, MODEL_NAME_ML_FORECAST_WX, MODEL_NAME_ML])
def test_backtest_beats_seasonal_naive_baseline(name: str) -> None:
    bt = pd.read_csv(GOLD_DIR / "fact_backtest_summary.csv")
    ml = bt[(bt["eval_month"] == "ALL") & (bt["model_name"] == name)].iloc[0]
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


REPORT_PATH = GOLD_DIR / "realistic_backtest_report.json"
PUBLISHED_SCORED_ROWS = 8473


def _all_rows() -> pd.DataFrame:
    bt = pd.read_csv(GOLD_DIR / "fact_backtest_summary.csv")
    return bt[bt["eval_month"] == "ALL"].set_index("model_name")


def test_previous_runs_cache_matches_manifest_and_is_not_refetched(monkeypatch: pytest.MonkeyPatch) -> None:
    path = BRONZE_DIR / PREVIOUS_RUNS_FILE
    assert path.exists(), "Archived forecast-weather pull missing"
    files = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["files"]
    manifest = {f["file_path"]: f for f in files}
    assert sha256_file(path) == manifest[PREVIOUS_RUNS_FILE]["sha256"]

    def _no_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("cached Previous Runs file was refetched")

    monkeypatch.setattr("ontario_grid.bronze._http_get_with_retry", _no_network)
    assert ingest_previous_runs(PipelinePaths(), manifest)["status"] == "cached"


def test_headline_is_first_and_named_consistently() -> None:
    bt = pd.read_csv(GOLD_DIR / "fact_backtest_summary.csv")
    assert list(bt.columns) == EXPECTED_SCHEMAS["fact_backtest_summary"]
    assert MODEL_NAME_HEADLINE == MODEL_NAME_ML_LIVE_LIKE
    assert bt.loc[0, "model_name"] == MODEL_NAME_HEADLINE and bt.loc[0, "eval_month"] == "ALL"
    assert set(bt["model_name"]) == {
        MODEL_NAME_HEADLINE,
        MODEL_NAME_BASELINE,
        MODEL_NAME_ML_FORECAST_WX,
        MODEL_NAME_ML,
    }

    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    assert report["headline_model"] == MODEL_NAME_HEADLINE

    # The Power BI accuracy measures must read the headline rows
    for path in (
        PROJECT_ROOT / "powerbi" / "Measures.dax",
        PROJECT_ROOT / "powerbi/OntarioGridForecast.SemanticModel/definition/tables/_Measures.tmdl",
    ):
        names = re.findall(r'\[model_name\] = "([^"]+)"', path.read_text(encoding="utf-8"))
        assert set(names) == {MODEL_NAME_HEADLINE, MODEL_NAME_BASELINE}


def test_headline_metrics_match_published_figures() -> None:
    headline = _all_rows().loc[MODEL_NAME_HEADLINE]
    # The published figures describe this snapshot; the daily refresh scores newer hours
    if headline["row_count"] != PUBLISHED_SCORED_ROWS:
        pytest.skip(f"Gold has {headline['row_count']} scored rows, not the published {PUBLISHED_SCORED_ROWS}")
    assert round(headline["mape"], 2) == 4.50
    assert round(headline["wape"], 2) == 4.61
    assert round(headline["rmse_mw"], 2) == 1060.86
    assert round(headline["peak_mape"], 2) == 5.01

    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    won = report["months_beating_baseline_mape"][MODEL_NAME_HEADLINE]
    assert (won["won"], won["of"]) == (11, 12)


def test_realistic_backtest_rows_are_paired_with_observed_run() -> None:
    bt = pd.read_csv(GOLD_DIR / "fact_backtest_summary.csv")
    keys = ["eval_month", "season", "hour_group", "row_count"]
    observed = bt.loc[bt["model_name"] == MODEL_NAME_ML, keys].reset_index(drop=True)
    for name in (MODEL_NAME_ML_FORECAST_WX, MODEL_NAME_ML_LIVE_LIKE):
        realistic = bt.loc[bt["model_name"] == name, keys].reset_index(drop=True)
        pd.testing.assert_frame_equal(observed, realistic)


@pytest.mark.parametrize("name", [MODEL_NAME_ML_FORECAST_WX, MODEL_NAME_ML_LIVE_LIKE])
def test_realistic_backtest_beats_baseline_and_not_upper_bound(name: str) -> None:
    rows = _all_rows()
    assert rows.loc[name, "mape"] < rows.loc[MODEL_NAME_BASELINE, "mape"]
    assert rows.loc[name, "mape"] > rows.loc[MODEL_NAME_ML, "mape"]


def test_realistic_backtest_report_coverage_and_dq() -> None:
    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    scored = int(_all_rows().loc[MODEL_NAME_ML, "row_count"])
    assert report["scored_rows"] == scored
    for counts in report["scored_rows_by_lead"].values():
        assert sum(counts.values()) == scored

    coverage = report["interval_90pct"]["coverage_pct"]
    assert all(0.0 < v <= 100.0 for v in coverage.values())
    # Calibration residuals are covered at about the nominal rate by construction
    assert coverage["forecast_weather_interval_on_forecast_weather_backtest"] == pytest.approx(90.0, abs=1.5)

    dq = report["forecast_weather_dq"]
    assert dq["hours_returned"] == 8496
    assert all(n == 0 for leads in dq["nulls_by_variable_and_lead"].values() for n in leads.values())
    # A row absent from the pull must be counted as a fallback, never scored silently
    assert dq["scored_rows_missing_from_pull"] <= dq["fallback_rows_monthly"] <= scored


def test_live_interval_uses_forecast_weather_calibration() -> None:
    fc = pd.read_csv(GOLD_DIR / "fact_forecast_7d.csv")
    widths = json.loads(REPORT_PATH.read_text(encoding="utf-8"))["interval_90pct"]["avg_width_mw"]
    avg_width = (fc["upper_90_mw"] - fc["lower_90_mw"]).mean()
    assert avg_width == pytest.approx(widths["forecast_weather_calibrated"], abs=0.1)


def test_lead_mappings() -> None:
    days = pd.Series(pd.date_range("2026-01-28", "2026-02-10", freq="D"))
    assert monthly_lead(days).tolist() == [7, 7, 7, 7, 1, 2, 3, 4, 5, 6, 7, 7, 7, 7]
    assert rolling_origin_lead(days, pd.Timestamp("2026-01-28")).tolist() == [1, 2, 3, 4, 5, 6, 7] * 2


def test_forecast_weather_features_use_mapped_lead_and_fall_back_when_missing() -> None:
    grid = pd.MultiIndex.from_product(
        [pd.date_range("2026-01-01", periods=3, freq="D"), range(1, 25)], names=["date", "hour_num"]
    ).to_frame(index=False)
    # Every variable equals 10 x lead, so each value reveals which lead it came from
    pull = grid.assign(**{f"{c}__{n}": 10.0 * n for c in WEATHER_COLS for n in range(1, 8)})
    pull.loc[pull.index[-1], "temp_c__3"] = np.nan
    seed = pd.DataFrame({"date": pd.Timestamp("2025-12-31"), "hour_num": range(1, 25), "temp_c": -5.0})

    features = build_weather_features(pull, monthly_lead(pull["date"]), seed)
    day1, day2 = features.loc[pd.Timestamp("2026-01-01")], features.loc[pd.Timestamp("2026-01-02")]
    assert (day1["temp_c"] == 10.0).all() and (day1["temp_lag_24h"] == -5.0).all()
    assert (day2["temp_c"] == 20.0).all() and (day2["temp_lag_24h"] == 10.0).all()
    assert (day2["cdd"] == 2.0).all() and (day1["hdd_sq"] == 64.0).all()
    assert day2["rolling_24h_temp_mean"].iloc[-1] == pytest.approx(20.0)

    observed = grid.assign(**{c: 99.0 for c in WEATHER_FEATURE_COLS})
    scored, fallback = with_forecast_weather(observed, features)
    assert fallback.tolist() == [False] * 71 + [True]
    assert (scored.loc[71, WEATHER_FEATURE_COLS] == 99.0).all()
    assert scored.loc[70, "temp_c"] == 30.0
