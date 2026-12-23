from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

import duckdb
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from ontario_grid.config import (
    ANOMALY_MIN_PERIODS,
    ANOMALY_ROLLING_WINDOW_HOURS,
    ANOMALY_SEVERE_Z_THRESHOLD,
    ANOMALY_Z_THRESHOLD,
    BACKTEST_MONTHS,
    DEGREE_DAY_BASE_C,
    MODEL_NAME_BASELINE,
    MODEL_NAME_HEADLINE,
    MODEL_NAME_ML,
    MODEL_NAME_ML_FORECAST_WX,
    MODEL_NAME_ML_LIVE_LIKE,
    PipelinePaths,
    hour_peak_period,
    month_to_season,
)
from ontario_grid.forecast_weather import (
    build_weather_features,
    coverage_pct,
    cross_month_coverage_pct,
    hourly_quantiles,
    load_previous_runs,
    monthly_lead,
    rolling_origin_lead,
    with_forecast_weather,
)
from ontario_grid.holidays_on import ontario_statutory_holidays
from ontario_grid.silver import load_forecast_weather

FEATURE_COLS = [
    "hour_num",
    "day_of_week",
    "month",
    "day_of_year",
    "is_weekend_int",
    "is_holiday_int",
    "is_holiday_prev_day",
    "is_holiday_next_day",
    "hour_sin",
    "hour_cos",
    "doy_sin",
    "doy_cos",
    "temp_c",
    "apparent_temp_c",
    "relative_humidity_2m",
    "wind_speed_10m",
    "hdd",
    "cdd",
    "hdd_sq",
    "cdd_sq",
    "rolling_24h_temp_mean",
    "temp_lag_24h",
    "lag_168h",
    "lag_336h",
    "rolling_168h_demand_mean_7d_lag",
]



def _lookup_same_hour_prior(
    lookup: dict[tuple[date, int], float],
    target: date,
    hour_num: int,
    latest_hist: date,
    max_weeks_back: int = 8,
) -> float:
    """Exact (target, hour_num) match; else most recent prior same (day_of_week, hour_num)."""
    val = lookup.get((target, hour_num))
    if val is not None and not pd.isna(val):
        return float(val)
    # Walk back week by week from the most recent candidate not after history end
    cand = target
    while cand > latest_hist:
        cand -= timedelta(days=7)
    for _ in range(max_weeks_back):
        val = lookup.get((cand, hour_num))
        if val is not None and not pd.isna(val):
            return float(val)
        cand -= timedelta(days=7)
    return float("nan")

def _make_model() -> HistGradientBoostingRegressor:
    return HistGradientBoostingRegressor(
        max_iter=350,
        learning_rate=0.05,
        max_leaf_nodes=63,
        min_samples_leaf=20,
        l2_regularization=1.0,
        random_state=42,
    )


def _add_model_features(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    dates = pd.to_datetime(out["date"])
    years = sorted(set(dates.dt.year.tolist() + [dates.dt.year.min() - 1, dates.dt.year.max() + 1]))
    holiday_set: set[date] = set()
    for y in years:
        holiday_set.update(ontario_statutory_holidays(int(y)).keys())

    out["is_weekend_int"] = out["is_weekend"].astype("int8")
    out["is_holiday_int"] = out["is_ontario_holiday"].astype("int8")
    out["is_holiday_prev_day"] = (dates - pd.Timedelta(days=1)).dt.date.isin(holiday_set).astype("int8")
    out["is_holiday_next_day"] = (dates + pd.Timedelta(days=1)).dt.date.isin(holiday_set).astype("int8")
    out["hour_sin"] = np.sin(2 * np.pi * (out["hour_num"] - 1) / 24.0)
    out["hour_cos"] = np.cos(2 * np.pi * (out["hour_num"] - 1) / 24.0)
    out["doy_sin"] = np.sin(2 * np.pi * out["day_of_year"] / 365.25)
    out["doy_cos"] = np.cos(2 * np.pi * out["day_of_year"] / 365.25)
    out["hdd_sq"] = out["hdd"] ** 2
    out["cdd_sq"] = out["cdd"] ** 2
    return out


def _compute_metrics(y_true: np.ndarray, y_pred: np.ndarray, is_peak: np.ndarray) -> dict[str, float]:
    abs_err = np.abs(y_true - y_pred)
    mape = float(np.mean(abs_err / y_true) * 100.0)
    wape = float((np.sum(abs_err) / np.sum(y_true)) * 100.0)
    rmse = float(np.sqrt(np.mean((y_true - y_pred) ** 2)))
    if np.any(is_peak):
        peak_mape = float(np.mean(abs_err[is_peak] / y_true[is_peak]) * 100.0)
    else:
        peak_mape = np.nan
    return {
        "mape": round(mape, 4),
        "wape": round(wape, 4),
        "rmse_mw": round(rmse, 2),
        "peak_mape": round(peak_mape, 4) if not np.isnan(peak_mape) else np.nan,
    }


def _summarize_backtest(bt_df: pd.DataFrame, pred_cols: dict[str, str]) -> pd.DataFrame:
    """Granular (month x hour group) and ALL accuracy rows for each model."""
    summary_rows: list[dict[str, Any]] = []
    for model_name, pred_col in pred_cols.items():
        # Overall ALL row
        overall_m = _compute_metrics(
            bt_df["ontario_demand_mw"].to_numpy(),
            bt_df[pred_col].to_numpy(),
            (bt_df["peak_period"] == "On-Peak").to_numpy(),
        )
        summary_rows.append(
            {
                "eval_month": "ALL",
                "season": "ALL",
                "hour_group": "ALL",
                "model_name": model_name,
                **overall_m,
                "row_count": int(len(bt_df)),
            }
        )

        # Monthly x hour_group rows
        for (em, season), grp in bt_df.groupby(["eval_month", "season"], sort=True):
            # All Hours for that month
            m_all = _compute_metrics(
                grp["ontario_demand_mw"].to_numpy(),
                grp[pred_col].to_numpy(),
                (grp["peak_period"] == "On-Peak").to_numpy(),
            )
            summary_rows.append(
                {
                    "eval_month": em,
                    "season": season,
                    "hour_group": "All Hours",
                    "model_name": model_name,
                    **m_all,
                    "row_count": int(len(grp)),
                }
            )
            # Peak-period slices
            for hg in ("On-Peak", "Mid-Peak", "Off-Peak"):
                sub = grp[grp["peak_period"] == hg]
                if sub.empty:
                    continue
                m_sub = _compute_metrics(
                    sub["ontario_demand_mw"].to_numpy(),
                    sub[pred_col].to_numpy(),
                    (sub["peak_period"] == "On-Peak").to_numpy(),
                )
                summary_rows.append(
                    {
                        "eval_month": em,
                        "season": season,
                        "hour_group": hg,
                        "model_name": model_name,
                        **m_sub,
                        "row_count": int(len(sub)),
                    }
                )
    return pd.DataFrame(summary_rows)


def _months_beating_baseline(summary: pd.DataFrame) -> dict[str, dict[str, Any]]:
    """Per ML variant: backtest months with lower MAPE than Seasonal Naive, and the months lost."""
    monthly = summary[summary["hour_group"] == "All Hours"].pivot(
        index="eval_month", columns="model_name", values="mape"
    )
    out: dict[str, dict[str, Any]] = {}
    for name in (MODEL_NAME_HEADLINE, MODEL_NAME_ML_FORECAST_WX, MODEL_NAME_ML):
        wins = monthly[name] < monthly[MODEL_NAME_BASELINE]
        out[name] = {"won": int(wins.sum()), "of": int(len(wins)), "lost_months": wins.index[~wins].tolist()}
    return out


def _classify_anomaly(row: pd.Series) -> tuple[str, str, str]:
    z = float(row["residual_zscore"])
    if abs(z) < ANOMALY_Z_THRESHOLD:
        return "Normal", "Normal", "None"

    severity = "Severe" if abs(z) >= ANOMALY_SEVERE_Z_THRESHOLD else "Moderate"
    direction = "Surge" if z > 0 else "Drop"

    if bool(row["is_ontario_holiday"]):
        driver = "Holiday Load Shift"
    elif direction == "Surge" and float(row["cdd"]) >= 6.0:
        driver = "Heatwave Cooling Spike"
    elif direction == "Surge" and float(row["hdd"]) >= 22.0:
        driver = "Cold Snap Heating Spike"
    elif direction == "Surge" and row["peak_period"] == "On-Peak":
        driver = "On-Peak Demand Surge"
    elif direction == "Surge":
        driver = "Unexplained Load Surge"
    elif direction == "Drop" and float(row["cdd"]) >= 4.0:
        driver = "Mild / Post-Storm Cooling Dip"
    elif direction == "Drop" and bool(row["is_weekend"]):
        driver = "Weekend Low-Load Dip"
    else:
        driver = "Industrial / Outage Load Drop"

    return f"{severity} {direction} - {driver}", severity, driver


def run_forecast_and_anomalies(
    paths: PipelinePaths | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """Run walk-forward backtest, full-history weather-adjusted anomaly detection, and 7d forecast."""
    paths = paths or PipelinePaths()
    con = duckdb.connect(str(paths.duckdb_path), read_only=True)
    try:
        silver = con.execute("SELECT * FROM silver_hourly_load ORDER BY date_key, hour_num").fetchdf()
    finally:
        con.close()

    df = _add_model_features(silver)
    df["eval_month"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m")

    # Identify the last BACKTEST_MONTHS calendar months with at least 240 rows
    month_counts = df.groupby("eval_month").size()
    eligible_months = sorted(month_counts[month_counts >= 240].index.tolist())
    backtest_months = eligible_months[-BACKTEST_MONTHS:]
    backtest_set = set(backtest_months)

    # Score-time copies of df with weather features rebuilt from archived forecasts.
    # Training always uses the observed features in df.
    scored_mask = df["eval_month"].isin(backtest_set) & df["lag_168h"].notna()
    first_target_day = pd.to_datetime(df.loc[scored_mask, "date"]).min()
    previous_runs, weather_dq = load_previous_runs(paths)
    df_fw, fallback_fw = with_forecast_weather(
        df, build_weather_features(previous_runs, monthly_lead(previous_runs["date"]), df)
    )
    df_live, fallback_live = with_forecast_weather(
        df,
        build_weather_features(previous_runs, rolling_origin_lead(previous_runs["date"], first_target_day), df),
    )

    # 1. Walk-forward expanding-window backtest across backtest_months
    oos_preds = pd.Series(np.nan, index=df.index, dtype="float64")
    backtest_eval_frames: list[pd.DataFrame] = []

    for em in backtest_months:
        train_mask = (df["eval_month"] < em) & df["lag_168h"].notna()
        test_mask = (df["eval_month"] == em) & df["lag_168h"].notna()
        X_train = df.loc[train_mask, FEATURE_COLS]
        y_train = df.loc[train_mask, "ontario_demand_mw"].to_numpy()
        X_test = df.loc[test_mask, FEATURE_COLS]

        model = _make_model()
        model.fit(X_train, y_train)
        preds = model.predict(X_test)
        oos_preds.loc[test_mask] = preds

        eval_slice = df.loc[
            test_mask,
            ["date", "eval_month", "season", "hour_num", "peak_period", "ontario_demand_mw", "lag_168h"],
        ].copy()
        eval_slice["pred_ml"] = preds
        eval_slice["pred_ml_fw"] = model.predict(df_fw.loc[test_mask, FEATURE_COLS])
        eval_slice["pred_ml_live"] = model.predict(df_live.loc[test_mask, FEATURE_COLS])
        eval_slice["pred_baseline"] = eval_slice["lag_168h"]
        backtest_eval_frames.append(eval_slice)

    bt_df = pd.concat(backtest_eval_frames, ignore_index=True)

    fact_backtest_summary = _summarize_backtest(
        bt_df,
        {
            MODEL_NAME_ML_LIVE_LIKE: "pred_ml_live",  # headline, so its rows come first
            MODEL_NAME_BASELINE: "pred_baseline",
            MODEL_NAME_ML_FORECAST_WX: "pred_ml_fw",
            MODEL_NAME_ML: "pred_ml",
        },
    )

    # 2. Out-of-sample expected_demand_mw for earlier (pre-backtest) history via year-block CV
    pre_bt_mask = ~df["eval_month"].isin(backtest_set)
    pre_years = sorted(df.loc[pre_bt_mask, "year"].unique().tolist())
    for yr in pre_years:
        val_mask = pre_bt_mask & (df["year"] == yr)
        tr_mask = df["year"] != yr
        model_cv = _make_model()
        model_cv.fit(df.loc[tr_mask, FEATURE_COLS], df.loc[tr_mask, "ontario_demand_mw"].to_numpy())
        oos_preds.loc[val_mask] = model_cv.predict(df.loc[val_mask, FEATURE_COLS])

    # Fallback if any row remained NaN (e.g. edge case)
    if oos_preds.isna().any():
        full_model_tmp = _make_model()
        full_model_tmp.fit(df[FEATURE_COLS], df["ontario_demand_mw"].to_numpy())
        na_mask = oos_preds.isna()
        oos_preds.loc[na_mask] = full_model_tmp.predict(df.loc[na_mask, FEATURE_COLS])

    df["expected_demand_mw"] = oos_preds.round(2)
    df["residual_mw"] = (df["ontario_demand_mw"] - df["expected_demand_mw"]).round(2)

    # Trailing 720h rolling z-score (shifted by 1h so current hour doesn't dilute itself)
    shifted_res = df["residual_mw"].shift(1)
    roll_mean = shifted_res.rolling(ANOMALY_ROLLING_WINDOW_HOURS, min_periods=ANOMALY_MIN_PERIODS).mean()
    roll_std = shifted_res.rolling(ANOMALY_ROLLING_WINDOW_HOURS, min_periods=ANOMALY_MIN_PERIODS).std()
    global_mean = float(df["residual_mw"].mean())
    global_std = float(df["residual_mw"].std())
    roll_mean = roll_mean.fillna(global_mean)
    roll_std = roll_std.fillna(global_std).clip(lower=150.0)

    df["residual_zscore"] = ((df["residual_mw"] - roll_mean) / roll_std).round(4)
    df["is_anomaly"] = df["residual_zscore"].abs() >= ANOMALY_Z_THRESHOLD

    classified = df.apply(_classify_anomaly, axis=1, result_type="expand")
    df["anomaly_type"] = classified[0]
    df["anomaly_severity"] = classified[1]
    df["anomaly_driver"] = classified[2]

    # 3. 90% prediction interval offsets per hour_num. The live forecast runs on forecast weather,
    # so its interval is calibrated on the forecast-weather backtest residuals.
    hours = bt_df["hour_num"]
    months = bt_df["eval_month"]
    res_obs = bt_df["ontario_demand_mw"] - bt_df["pred_ml"]
    res_fw = bt_df["ontario_demand_mw"] - bt_df["pred_ml_fw"]
    res_live = bt_df["ontario_demand_mw"] - bt_df["pred_ml_live"]
    q_obs = hourly_quantiles(res_obs, hours)
    q_fw = hourly_quantiles(res_fw, hours)

    scored_keys = pd.MultiIndex.from_arrays([pd.to_datetime(bt_df["date"]), bt_df["hour_num"]])
    pull_keys = pd.MultiIndex.from_frame(previous_runs[["date", "hour_num"]])
    live_lead = rolling_origin_lead(bt_df["date"], first_target_day)
    backtest_report = {
        "headline_model": MODEL_NAME_HEADLINE,
        "scored_rows": int(len(bt_df)),
        "months_beating_baseline_mape": _months_beating_baseline(fact_backtest_summary),
        "interval_90pct": {
            "live_forecast_calibration": "forecast-weather backtest residuals (day-of-month leads)",
            "avg_width_mw": {
                "observed_calibrated": round(float((q_obs["hi"] - q_obs["lo"]).mean()), 2),
                "forecast_weather_calibrated": round(float((q_fw["hi"] - q_fw["lo"]).mean()), 2),
            },
            "coverage_pct": {
                "observed_interval_on_observed_backtest": coverage_pct(res_obs, hours, q_obs),
                "observed_interval_on_forecast_weather_backtest": coverage_pct(res_fw, hours, q_obs),
                "forecast_weather_interval_on_forecast_weather_backtest": coverage_pct(res_fw, hours, q_fw),
                "forecast_weather_interval_on_7d_origin_backtest": coverage_pct(res_live, hours, q_fw),
                "cross_month_observed": cross_month_coverage_pct(res_obs, hours, months),
                "cross_month_forecast_weather": cross_month_coverage_pct(res_fw, hours, months),
            },
        },
        "forecast_weather_dq": {
            **weather_dq,
            "scored_rows_missing_from_pull": int((~scored_keys.isin(pull_keys)).sum()),
            "fallback_rows_monthly": int(fallback_fw[scored_mask].sum()),
            "fallback_rows_7d_origin": int(fallback_live[scored_mask].sum()),
        },
        "scored_rows_by_lead": {
            "monthly": {int(k): int(v) for k, v in monthly_lead(bt_df["date"]).value_counts().sort_index().items()},
            "7d_origin": {int(k): int(v) for k, v in live_lead.value_counts().sort_index().items()},
        },
    }

    # 4. Train final production model on all historical Silver rows and forecast next 7 days (168 hours)
    final_model = _make_model()
    final_model.fit(df[FEATURE_COLS], df["ontario_demand_mw"].to_numpy())

    max_hist_date: date = pd.to_datetime(df["date"]).max().date()
    forecast_start = max_hist_date + timedelta(days=1)
    forecast_dates = [forecast_start + timedelta(days=d) for d in range(7)]
    forecast_date_strs = [d.isoformat() for d in forecast_dates]

    fc_weather = load_forecast_weather(paths)
    fc_grid = pd.MultiIndex.from_product(
        [forecast_date_strs, range(1, 25)],
        names=["date_str", "hour_num"],
    ).to_frame(index=False)
    fc = fc_grid.merge(fc_weather, on=["date_str", "hour_num"], how="left")

    # Fill any edge weather gaps cleanly
    for col in ("temp_c", "apparent_temp_c", "relative_humidity_2m", "wind_speed_10m"):
        fc[col] = fc[col].ffill().bfill()

    # Build combined temp history tail + forecast for accurate rolling_24h_temp_mean & temp_lag_24h
    hist_tail = df[["date", "hour_num", "temp_c"]].tail(48).copy()
    hist_tail["date_str"] = pd.to_datetime(hist_tail["date"]).dt.strftime("%Y-%m-%d")
    temp_combo = pd.concat(
        [hist_tail[["date_str", "hour_num", "temp_c"]], fc[["date_str", "hour_num", "temp_c"]]],
        ignore_index=True,
    )
    temp_combo["rolling_24h_temp_mean"] = temp_combo["temp_c"].rolling(24, min_periods=1).mean()
    temp_combo["temp_lag_24h"] = temp_combo["temp_c"].shift(24)
    fc["rolling_24h_temp_mean"] = temp_combo["rolling_24h_temp_mean"].tail(len(fc)).to_numpy()
    fc["temp_lag_24h"] = temp_combo["temp_lag_24h"].tail(len(fc)).to_numpy()

    # Map strictly 7-day & 14-day demand lags from actual historical demand
    # Normalize DuckDB-returned Timestamps to datetime.date so keys match forecast dates
    hist_dates = pd.to_datetime(df["date"]).dt.date
    hist_lookup = dict(zip(zip(hist_dates, df["hour_num"].astype(int)), df["ontario_demand_mw"]))
    hist_roll_lookup = (
        df.assign(roll168=df["ontario_demand_mw"].rolling(168, min_periods=72).mean())
        .assign(_d=hist_dates)
        .set_index(["_d", "hour_num"])["roll168"]
        .to_dict()
    )
    hist_roll_lookup = {(d, int(h)): v for (d, h), v in hist_roll_lookup.items()}

    fc["date_parsed"] = pd.to_datetime(fc["date_str"])
    fc["date"] = fc["date_parsed"].dt.date
    fc["date_key"] = fc["date_parsed"].dt.strftime("%Y%m%d").astype("int64")
    fc["timestamp_local"] = fc["date_str"] + "T" + (fc["hour_num"] - 1).astype(str).str.zfill(2) + ":00:00"
    fc["year"] = fc["date_parsed"].dt.year.astype("int64")
    fc["month"] = fc["date_parsed"].dt.month.astype("int64")
    fc["day_of_week"] = fc["date_parsed"].dt.dayofweek.astype("int64")
    fc["day_of_year"] = fc["date_parsed"].dt.dayofyear.astype("int64")
    fc["is_weekend"] = fc["day_of_week"].isin([5, 6])

    fc_years = sorted(set(fc["year"].tolist()))
    fc_holidays: set[date] = set()
    for y in fc_years:
        fc_holidays.update(ontario_statutory_holidays(int(y)).keys())
    fc["is_ontario_holiday"] = fc["date"].isin(fc_holidays)
    fc["hdd"] = np.maximum(0.0, DEGREE_DAY_BASE_C - fc["temp_c"]).round(4)
    fc["cdd"] = np.maximum(0.0, fc["temp_c"] - DEGREE_DAY_BASE_C).round(4)

    latest_hist = hist_dates.max()
    fc["lag_168h"] = [
        _lookup_same_hour_prior(hist_lookup, d - timedelta(days=7), int(h), latest_hist)
        for d, h in zip(fc["date"], fc["hour_num"])
    ]
    fc["lag_336h"] = [
        _lookup_same_hour_prior(hist_lookup, d - timedelta(days=14), int(h), latest_hist)
        for d, h in zip(fc["date"], fc["hour_num"])
    ]
    fc["rolling_168h_demand_mean_7d_lag"] = [
        hist_roll_lookup.get((d - timedelta(days=7), int(h)), np.nan)
        for d, h in zip(fc["date"], fc["hour_num"])
    ]

    fc_feat = _add_model_features(fc)
    fc_preds = final_model.predict(fc_feat[FEATURE_COLS])

    run_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lower_90 = np.maximum(0.0, fc_preds + fc["hour_num"].map(q_fw["lo"]).to_numpy()).round(2)
    upper_90 = (fc_preds + fc["hour_num"].map(q_fw["hi"]).to_numpy()).round(2)

    fact_forecast_7d = pd.DataFrame(
        {
            "forecast_run_ts": run_ts,
            "date_key": fc["date_key"].astype("int64"),
            "hour_num": fc["hour_num"].astype("int64"),
            "timestamp_local": fc["timestamp_local"],
            "temp_c_forecast": fc["temp_c"].round(2),
            "forecast_mw": np.round(fc_preds, 2),
            "lower_90_mw": lower_90,
            "upper_90_mw": upper_90,
            "baseline_mw": fc["lag_168h"].round(2),
        }
    )

    # Extract overall metrics for reporting
    ml_all = fact_backtest_summary[
        (fact_backtest_summary["eval_month"] == "ALL") & (fact_backtest_summary["model_name"] == MODEL_NAME_HEADLINE)
    ].iloc[0].to_dict()
    base_all = fact_backtest_summary[
        (fact_backtest_summary["eval_month"] == "ALL") & (fact_backtest_summary["model_name"] == MODEL_NAME_BASELINE)
    ].iloc[0].to_dict()

    stats = {
        "backtest_months": backtest_months,
        "ml_overall": ml_all,
        "baseline_overall": base_all,
        "realistic_backtest": backtest_report,
        "anomaly_count": int(df["is_anomaly"].sum()),
        "surge_count": int((df["is_anomaly"] & (df["residual_zscore"] > 0)).sum()),
        "drop_count": int((df["is_anomaly"] & (df["residual_zscore"] < 0)).sum()),
        "forecast_start": forecast_dates[0].isoformat(),
        "forecast_end": forecast_dates[-1].isoformat(),
        "forecast_rows": int(len(fact_forecast_7d)),
    }
    return df, fact_forecast_7d, fact_backtest_summary, stats
