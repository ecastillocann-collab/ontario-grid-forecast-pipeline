from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from ontario_grid.config import (
    DEGREE_DAY_BASE_C,
    DEMAND_MAX_MW,
    DEMAND_MIN_MW,
    MARKET_DEMAND_MAX_MW,
    TEMP_MAX_C,
    TEMP_MIN_C,
    PipelinePaths,
    hour_peak_period,
    month_to_season,
)
from ontario_grid.holidays_on import ontario_statutory_holidays


def _parse_ieso_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(
        path,
        comment="\\",
        dtype={"Date": "string"},
    )
    df.columns = [c.strip() for c in df.columns]
    df = df.rename(
        columns={
            "Date": "date_str",
            "Hour": "hour_num",
            "Market Demand": "market_demand_mw",
            "Ontario Demand": "ontario_demand_mw",
        }
    )
    df["source_file"] = path.name
    return df[["date_str", "hour_num", "market_demand_mw", "ontario_demand_mw", "source_file"]]


def _parse_open_meteo_json(path: Path) -> pd.DataFrame:
    raw = json.loads(path.read_text(encoding="utf-8"))
    hourly = raw["hourly"]
    df = pd.DataFrame(
        {
            "time_str": hourly["time"],
            "temp_c": hourly["temperature_2m"],
            "relative_humidity_2m": hourly["relative_humidity_2m"],
            "wind_speed_10m": hourly["wind_speed_10m"],
            "apparent_temp_c": hourly["apparent_temperature"],
        }
    )
    # Open-Meteo time format: YYYY-MM-DDTHH:00 (hour 00..23 maps to IESO hour_num 1..24)
    dt = pd.to_datetime(df["time_str"], format="%Y-%m-%dT%H:%M")
    df["date_str"] = dt.dt.strftime("%Y-%m-%d")
    df["hour_num"] = (dt.dt.hour + 1).astype("int64")
    # Drop any duplicate (date_str, hour_num) caused by DST fall-back repeated local hour
    df = df.drop_duplicates(subset=["date_str", "hour_num"], keep="first")
    return df[["date_str", "hour_num", "temp_c", "relative_humidity_2m", "wind_speed_10m", "apparent_temp_c"]]


def load_forecast_weather(paths: PipelinePaths) -> pd.DataFrame:
    """Return parsed Open-Meteo forecast JSON (includes recent past_days + 7d+ forward)."""
    return _parse_open_meteo_json(paths.bronze / "open_meteo_forecast_7d.json")


def run_silver_layer(paths: PipelinePaths | None = None) -> dict[str, Any]:
    """Transform Bronze IESO + Open-Meteo files into validated Silver Parquet + DuckDB tables."""
    paths = paths or PipelinePaths()
    paths.ensure_dirs()

    # 1. Load all IESO bronze files
    ieso_files = sorted(paths.bronze.glob("ieso_demand_*.csv"))
    if not ieso_files:
        raise FileNotFoundError(f"No IESO bronze CSVs found in {paths.bronze}")
    raw_ieso = pd.concat([_parse_ieso_csv(p) for p in ieso_files], ignore_index=True)

    # Coerce types safely for DQ quarantine
    raw_ieso["hour_num_num"] = pd.to_numeric(raw_ieso["hour_num"], errors="coerce")
    raw_ieso["ontario_demand_mw"] = pd.to_numeric(raw_ieso["ontario_demand_mw"], errors="coerce")
    raw_ieso["market_demand_mw"] = pd.to_numeric(raw_ieso["market_demand_mw"], errors="coerce")
    raw_ieso["date_parsed"] = pd.to_datetime(raw_ieso["date_str"], format="%Y-%m-%d", errors="coerce")

    # 2. Load weather archive + supplement recent ERA5 lag from forecast past_days
    archive_files = sorted(paths.bronze.glob("open_meteo_archive_*.json"))
    weather_archive = pd.concat([_parse_open_meteo_json(p) for p in archive_files], ignore_index=True)
    weather_archive = weather_archive.drop_duplicates(subset=["date_str", "hour_num"], keep="last")

    weather_recent = load_forecast_weather(paths)
    # Prefer non-null archive values; fill ERA5 lag nulls with forecast API past_days observations
    weather = weather_archive.merge(
        weather_recent,
        on=["date_str", "hour_num"],
        how="outer",
        suffixes=("", "_recent"),
    )
    for col in ("temp_c", "relative_humidity_2m", "wind_speed_10m", "apparent_temp_c"):
        weather[col] = weather[col].combine_first(weather[f"{col}_recent"])
    weather = weather[["date_str", "hour_num", "temp_c", "relative_humidity_2m", "wind_speed_10m", "apparent_temp_c"]]

    # 3. Data-Quality Gate & Quarantine (silver_rejects)
    reject_frames: list[pd.DataFrame] = []

    def _quarantine(mask: pd.Series, reason: str, df_in: pd.DataFrame) -> pd.DataFrame:
        bad = df_in.loc[mask].copy()
        if not bad.empty:
            bad["reject_reason"] = reason
            reject_frames.append(
                bad[["date_str", "hour_num", "ontario_demand_mw", "market_demand_mw", "source_file", "reject_reason"]]
            )
        return df_in.loc[~mask].copy()

    df = raw_ieso.copy()
    df = _quarantine(df["date_parsed"].isna(), "invalid_date", df)
    df = _quarantine(df["hour_num_num"].isna() | (df["hour_num_num"] < 1) | (df["hour_num_num"] > 24), "invalid_hour", df)
    df["hour_num"] = df["hour_num_num"].astype("int64")
    df["date_str"] = df["date_parsed"].dt.strftime("%Y-%m-%d")

    # Quarantine duplicates (keep latest file if current overlaps prior year)
    dup_mask = df.duplicated(subset=["date_str", "hour_num"], keep="last")
    df = _quarantine(dup_mask, "duplicate_date_hour", df)

    # Demand range & null checks
    df = _quarantine(df["ontario_demand_mw"].isna() | df["market_demand_mw"].isna(), "null_demand", df)
    df = _quarantine(
        (df["ontario_demand_mw"] < DEMAND_MIN_MW) | (df["ontario_demand_mw"] > DEMAND_MAX_MW),
        "ontario_demand_out_of_range",
        df,
    )
    df = _quarantine(
        (df["market_demand_mw"] < DEMAND_MIN_MW) | (df["market_demand_mw"] > MARKET_DEMAND_MAX_MW),
        "market_demand_out_of_range",
        df,
    )

    # Join weather
    df = df.merge(weather, on=["date_str", "hour_num"], how="left")
    df = _quarantine(df["temp_c"].isna(), "missing_weather", df)
    df = _quarantine((df["temp_c"] < TEMP_MIN_C) | (df["temp_c"] > TEMP_MAX_C), "temp_out_of_range", df)

    # Fill any isolated missing secondary weather vars cleanly via forward/backward fill
    for col in ("apparent_temp_c", "relative_humidity_2m", "wind_speed_10m"):
        df[col] = df[col].ffill().bfill()

    # Check for missing hours across full date span and record in rejects
    min_d = df["date_parsed"].min().date()
    max_d = df["date_parsed"].max().date()
    expected_dates = pd.date_range(min_d, max_d, freq="D").strftime("%Y-%m-%d")
    expected_grid = pd.MultiIndex.from_product([expected_dates, range(1, 25)], names=["date_str", "hour_num"]).to_frame(index=False)
    present_keys = df[["date_str", "hour_num"]].assign(_present=1)
    missing_hours = expected_grid.merge(present_keys, on=["date_str", "hour_num"], how="left")
    missing_hours = missing_hours.loc[missing_hours["_present"].isna(), ["date_str", "hour_num"]]
    if not missing_hours.empty:
        missing_hours = missing_hours.copy()
        missing_hours["ontario_demand_mw"] = np.nan
        missing_hours["market_demand_mw"] = np.nan
        missing_hours["source_file"] = "gap_check"
        missing_hours["reject_reason"] = "missing_hour_gap"
        reject_frames.append(missing_hours)

    if reject_frames:
        silver_rejects = pd.concat(reject_frames, ignore_index=True)
    else:
        silver_rejects = pd.DataFrame(
            columns=["date_str", "hour_num", "ontario_demand_mw", "market_demand_mw", "source_file", "reject_reason"]
        )

    # 4. Sort & engineer standardized America/Toronto timestamps + features
    df = df.sort_values(["date_str", "hour_num"]).reset_index(drop=True)
    df["date"] = df["date_parsed"].dt.date
    df["date_key"] = df["date_parsed"].dt.strftime("%Y%m%d").astype("int64")
    # Standardized local wall-clock timestamp (hour_num 1 -> 00:00:00 .. hour_num 24 -> 23:00:00)
    df["timestamp_local"] = df["date_str"] + "T" + (df["hour_num"] - 1).astype(str).str.zfill(2) + ":00:00"

    years = sorted(df["date_parsed"].dt.year.unique().tolist())
    holiday_set: set[date] = set()
    for y in years:
        holiday_set.update(ontario_statutory_holidays(int(y)).keys())

    df["year"] = df["date_parsed"].dt.year.astype("int64")
    df["month"] = df["date_parsed"].dt.month.astype("int64")
    df["day_of_week"] = df["date_parsed"].dt.dayofweek.astype("int64")  # 0=Mon..6=Sun
    df["day_of_year"] = df["date_parsed"].dt.dayofyear.astype("int64")
    df["is_weekend"] = df["day_of_week"].isin([5, 6])
    df["is_ontario_holiday"] = df["date"].isin(holiday_set)
    df["season"] = df["month"].map(month_to_season)
    df["peak_period"] = df["hour_num"].map(hour_peak_period)

    # Degree days (base 18C)
    df["hdd"] = np.maximum(0.0, DEGREE_DAY_BASE_C - df["temp_c"]).round(4)
    df["cdd"] = np.maximum(0.0, df["temp_c"] - DEGREE_DAY_BASE_C).round(4)

    # Rolling lags & rolling windows (sorted chronologically by date_str, hour_num)
    df["lag_24h"] = df["ontario_demand_mw"].shift(24)
    df["lag_168h"] = df["ontario_demand_mw"].shift(168)
    df["lag_336h"] = df["ontario_demand_mw"].shift(336)
    df["rolling_24h_demand_mean"] = df["ontario_demand_mw"].shift(1).rolling(24, min_periods=12).mean()
    # Strictly 7-day-safe rolling mean (shifted by 168h so usable for 7-day ahead forecasting)
    df["rolling_168h_demand_mean_7d_lag"] = df["ontario_demand_mw"].shift(168).rolling(168, min_periods=72).mean()
    df["rolling_24h_temp_mean"] = df["temp_c"].rolling(24, min_periods=1).mean()
    df["temp_lag_24h"] = df["temp_c"].shift(24)

    silver_cols = [
        "date_key",
        "date",
        "hour_num",
        "timestamp_local",
        "ontario_demand_mw",
        "market_demand_mw",
        "temp_c",
        "apparent_temp_c",
        "relative_humidity_2m",
        "wind_speed_10m",
        "hdd",
        "cdd",
        "year",
        "month",
        "day_of_week",
        "day_of_year",
        "is_weekend",
        "is_ontario_holiday",
        "season",
        "peak_period",
        "lag_24h",
        "lag_168h",
        "lag_336h",
        "rolling_24h_demand_mean",
        "rolling_168h_demand_mean_7d_lag",
        "rolling_24h_temp_mean",
        "temp_lag_24h",
    ]
    silver_df = df[silver_cols].copy()

    # 5. Persist Silver Parquet + DuckDB tables
    silver_parquet = paths.silver / "silver_hourly_load.parquet"
    rejects_parquet = paths.silver / "silver_rejects.parquet"
    silver_df.to_parquet(silver_parquet, index=False)
    silver_rejects.to_parquet(rejects_parquet, index=False)

    con = duckdb.connect(str(paths.duckdb_path))
    try:
        con.register("_silver_df", silver_df)
        con.register("_rejects_df", silver_rejects)
        con.execute("CREATE OR REPLACE TABLE silver_hourly_load AS SELECT * FROM _silver_df")
        con.execute("CREATE OR REPLACE TABLE silver_rejects AS SELECT * FROM _rejects_df")
    finally:
        con.close()

    return {
        "silver_rows": int(len(silver_df)),
        "reject_rows": int(len(silver_rejects)),
        "min_date": min_d.isoformat(),
        "max_date": max_d.isoformat(),
        "silver_parquet": str(silver_parquet),
    }
