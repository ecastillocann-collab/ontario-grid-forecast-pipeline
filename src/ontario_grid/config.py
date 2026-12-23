from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
BRONZE_DIR = DATA_DIR / "bronze"
SILVER_DIR = DATA_DIR / "silver"
GOLD_DIR = DATA_DIR / "gold"
WAREHOUSE_DIR = DATA_DIR / "warehouse"
DUCKDB_PATH = WAREHOUSE_DIR / "ontario_grid.duckdb"
MANIFEST_PATH = BRONZE_DIR / "manifest.json"

# Live public data sources (zero API key)
IESO_BASE_URL = "https://reports-public.ieso.ca/public/Demand"
IESO_HISTORICAL_YEARS = (2022, 2023, 2024, 2025)
IESO_CURRENT_URL = f"{IESO_BASE_URL}/PUB_Demand.csv"

OPEN_METEO_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_PREVIOUS_RUNS_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
TORONTO_LAT = 43.6532
TORONTO_LON = -79.3832
TIMEZONE = "America/Toronto"
WEATHER_VARS = (
    "temperature_2m",
    "relative_humidity_2m",
    "wind_speed_10m",
    "apparent_temperature",
)

# Archived forecast weather for the realistic backtest (fixed pull, committed to the repo).
# Extend the end date, and re-pull, when the backtest window moves past it.
PREVIOUS_RUNS_START = "2026-01-01"
PREVIOUS_RUNS_END = "2026-12-20"
PREVIOUS_RUNS_MAX_LEAD = 7  # previous_day8 is entirely null
PREVIOUS_RUNS_FILE = "open_meteo_previous_runs_2026.json"

# Data-quality bounds (Ontario grid demand typically ranges 10,000 - 26,000 MW)
DEMAND_MIN_MW = 1.0
DEMAND_MAX_MW = 40000.0
MARKET_DEMAND_MAX_MW = 45000.0
TEMP_MIN_C = -50.0
TEMP_MAX_C = 50.0

# Degree-day base temperature (Celsius)
DEGREE_DAY_BASE_C = 18.0

# Anomaly detection parameters
ANOMALY_ROLLING_WINDOW_HOURS = 720  # 30 days
ANOMALY_MIN_PERIODS = 168           # 7 days
ANOMALY_Z_THRESHOLD = 2.5
ANOMALY_SEVERE_Z_THRESHOLD = 3.5

# Walk-forward backtest parameters
BACKTEST_MONTHS = 12
MODEL_NAME_ML = "HistGradientBoosting"  # observed weather (upper bound)
MODEL_NAME_ML_FORECAST_WX = "HistGradientBoosting_ForecastWeather"  # archived forecast weather, day-of-month leads (sensitivity check)
MODEL_NAME_ML_LIVE_LIKE = "HistGradientBoosting_ForecastWeather_7dOrigin"  # archived forecast weather (realistic), 7-day rolling origin
MODEL_NAME_BASELINE = "SeasonalNaive_168h"
MODEL_NAME_HEADLINE = MODEL_NAME_ML_LIVE_LIKE  # the run quoted as the project's accuracy; first in fact_backtest_summary

# Ontario TOU-aligned hour peak periods (IESO Hour 1..24)
# Hour 1 = 00:00-01:00 ... Hour 24 = 23:00-24:00
def hour_peak_period(hour_num: int) -> str:
    if 12 <= hour_num <= 17:
        return "On-Peak"
    if (8 <= hour_num <= 11) or (18 <= hour_num <= 19):
        return "Mid-Peak"
    return "Off-Peak"


def month_to_season(month: int) -> str:
    if month in (12, 1, 2):
        return "Winter"
    if month in (3, 4, 5):
        return "Spring"
    if month in (6, 7, 8):
        return "Summer"
    return "Fall"


@dataclass(frozen=True)
class PipelinePaths:
    bronze: Path = BRONZE_DIR
    silver: Path = SILVER_DIR
    gold: Path = GOLD_DIR
    warehouse: Path = WAREHOUSE_DIR
    duckdb_path: Path = DUCKDB_PATH
    manifest_path: Path = MANIFEST_PATH

    def ensure_dirs(self) -> None:
        for p in (self.bronze, self.silver, self.gold, self.warehouse):
            p.mkdir(parents=True, exist_ok=True)
