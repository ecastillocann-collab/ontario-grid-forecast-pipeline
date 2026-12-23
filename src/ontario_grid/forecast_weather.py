"""Archived forecast weather for the realistic backtest.

The Open-Meteo Previous Runs API returns, for each valid hour, the value that was predicted
roughly N days earlier (`<var>_previous_dayN`, N = 1..7). This module maps each backtest hour
to one of those leads and rebuilds the model's weather features from the mapped series.
"""
from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

from ontario_grid.config import (
    DEGREE_DAY_BASE_C,
    PREVIOUS_RUNS_FILE,
    PREVIOUS_RUNS_MAX_LEAD,
    WEATHER_VARS,
    PipelinePaths,
)

# Open-Meteo variable -> Silver column
VAR_TO_COL = {
    "temperature_2m": "temp_c",
    "relative_humidity_2m": "relative_humidity_2m",
    "wind_speed_10m": "wind_speed_10m",
    "apparent_temperature": "apparent_temp_c",
}
WEATHER_COLS = list(VAR_TO_COL.values())
WEATHER_FEATURE_COLS = [
    *WEATHER_COLS,
    "hdd",
    "cdd",
    "hdd_sq",
    "cdd_sq",
    "rolling_24h_temp_mean",
    "temp_lag_24h",
]
LEADS = range(1, PREVIOUS_RUNS_MAX_LEAD + 1)


def load_previous_runs(paths: PipelinePaths) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Parse the cached Previous Runs pull into one row per (date, hour_num) plus DQ counts."""
    hourly = json.loads((paths.bronze / PREVIOUS_RUNS_FILE).read_text(encoding="utf-8"))["hourly"]
    ts = pd.to_datetime(pd.Series(hourly["time"]), format="%Y-%m-%dT%H:%M")
    out = pd.DataFrame({"date": ts.dt.normalize(), "hour_num": (ts.dt.hour + 1).astype("int64")})
    nulls: dict[str, dict[str, int]] = {}
    for var in WEATHER_VARS:
        nulls[var] = {}
        for lead in (0, *LEADS):
            api_name = var if lead == 0 else f"{var}_previous_day{lead}"
            col = pd.to_numeric(pd.Series(hourly[api_name]), errors="coerce")
            out[f"{VAR_TO_COL[var]}__{lead}"] = col
            nulls[var][f"lead_{lead}"] = int(col.isna().sum())

    dupes = int(out.duplicated(["date", "hour_num"]).sum())
    out = (
        out.drop_duplicates(["date", "hour_num"], keep="first")
        .sort_values(["date", "hour_num"])
        .reset_index(drop=True)
    )
    dq = {
        "hours_returned": len(hourly["time"]),
        "duplicate_hours": dupes,
        "first_hour": hourly["time"][0],
        "last_hour": hourly["time"][-1],
        "nulls_by_variable_and_lead": nulls,
    }
    return out, dq


def monthly_lead(dates: pd.Series) -> pd.Series:
    """Lead for the monthly backtest: day of month, capped at the longest archived lead."""
    return pd.to_datetime(dates).dt.day.clip(upper=PREVIOUS_RUNS_MAX_LEAD).astype("int64")


def rolling_origin_lead(dates: pd.Series, first_target_day: pd.Timestamp) -> pd.Series:
    """Lead 1..7 within consecutive 7-day blocks; the first block's lead 1 is first_target_day."""
    days = (pd.to_datetime(dates).dt.normalize() - pd.Timestamp(first_target_day)).dt.days
    return (days % 7 + 1).astype("int64")


def build_weather_features(
    previous_runs: pd.DataFrame, lead: pd.Series, observed: pd.DataFrame
) -> pd.DataFrame:
    """Weather features from the lead-mapped series, indexed by (date, hour_num).

    Rolling and lag features run over the continuous lead-mapped timeline. The observed
    temperatures of the day before the pull starts are prepended, so the first 24 hours have
    a true 24h lag and a full 24h window.
    """
    leads = lead.to_numpy()
    fw = previous_runs[["date", "hour_num"]].copy()
    for col in WEATHER_COLS:
        by_lead = previous_runs[[f"{col}__{n}" for n in LEADS]].to_numpy(dtype="float64")
        fw[col] = by_lead[np.arange(len(fw)), leads - 1]

    seed_day = fw["date"].min() - pd.Timedelta(days=1)
    seed = observed.loc[pd.to_datetime(observed["date"]) == seed_day].set_index("hour_num")["temp_c"]
    temp = pd.concat([seed.reindex(range(1, 25)), fw["temp_c"]], ignore_index=True)
    fw["rolling_24h_temp_mean"] = temp.rolling(24, min_periods=1).mean().iloc[24:].to_numpy()
    fw["temp_lag_24h"] = temp.shift(24).iloc[24:].to_numpy()

    # np.maximum propagates NaN, so a missing temperature stays missing and triggers the fallback
    fw["hdd"] = np.maximum(0.0, DEGREE_DAY_BASE_C - fw["temp_c"]).round(4)
    fw["cdd"] = np.maximum(0.0, fw["temp_c"] - DEGREE_DAY_BASE_C).round(4)
    fw["hdd_sq"] = fw["hdd"] ** 2
    fw["cdd_sq"] = fw["cdd"] ** 2
    return fw.set_index(["date", "hour_num"])[WEATHER_FEATURE_COLS]


def with_forecast_weather(
    df: pd.DataFrame, features: pd.DataFrame
) -> tuple[pd.DataFrame, pd.Series]:
    """Copy of df with weather features swapped for forecast values.

    A row with any missing forecast-weather feature keeps all its observed weather features.
    Returns the frame and a boolean mask of those fallback rows.
    """
    keys = pd.MultiIndex.from_arrays([pd.to_datetime(df["date"]).dt.normalize(), df["hour_num"]])
    fw = features.reindex(keys)
    fw.index = df.index
    fallback = fw.isna().any(axis=1)
    out = df.copy()
    out[WEATHER_FEATURE_COLS] = fw.where(~fallback, df[WEATHER_FEATURE_COLS])
    return out, fallback


def hourly_quantiles(residual: pd.Series, hour_num: pd.Series) -> pd.DataFrame:
    """5th and 95th percentile of residuals per hour_num, bounded so the interval holds the point."""
    grouped = residual.groupby(hour_num)
    return pd.DataFrame(
        {
            "lo": grouped.quantile(0.05).clip(upper=0.0),
            "hi": grouped.quantile(0.95).clip(lower=0.0),
        }
    )


def coverage_pct(residual: pd.Series, hour_num: pd.Series, q: pd.DataFrame) -> float:
    """Share of rows (%) with lower <= actual <= upper."""
    inside = (residual >= hour_num.map(q["lo"])) & (residual <= hour_num.map(q["hi"]))
    return round(float(inside.mean() * 100.0), 2)


def cross_month_coverage_pct(residual: pd.Series, hour_num: pd.Series, month: pd.Series) -> float:
    """Coverage when each month's interval is calibrated only on the other months."""
    inside = 0.0
    for m in month.unique():
        held = month == m
        q = hourly_quantiles(residual[~held], hour_num[~held])
        ok = (residual[held] >= hour_num[held].map(q["lo"])) & (residual[held] <= hour_num[held].map(q["hi"]))
        inside += ok.sum()
    return round(float(inside / len(residual) * 100.0), 2)
