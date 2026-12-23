from __future__ import annotations

import hashlib
import json
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import requests

from ontario_grid.config import (
    IESO_BASE_URL,
    IESO_CURRENT_URL,
    IESO_HISTORICAL_YEARS,
    OPEN_METEO_ARCHIVE_URL,
    OPEN_METEO_FORECAST_URL,
    OPEN_METEO_PREVIOUS_RUNS_URL,
    PREVIOUS_RUNS_END,
    PREVIOUS_RUNS_FILE,
    PREVIOUS_RUNS_MAX_LEAD,
    PREVIOUS_RUNS_START,
    TIMEZONE,
    TORONTO_LAT,
    TORONTO_LON,
    WEATHER_VARS,
    PipelinePaths,
)

USER_AGENT = "ontario-grid-forecast-pipeline/1.0"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_manifest(manifest_path: Path) -> dict[str, dict[str, Any]]:
    if not manifest_path.exists():
        return {}
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    return {entry["file_path"]: entry for entry in raw.get("files", [])}


def _save_manifest(manifest_path: Path, entries: dict[str, dict[str, Any]]) -> None:
    payload = {
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "file_count": len(entries),
        "files": sorted(entries.values(), key=lambda x: x["file_path"]),
    }
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _http_get_with_retry(url: str, params: dict[str, Any] | None = None, retries: int = 3) -> requests.Response:
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(
                url,
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=60,
            )
            resp.raise_for_status()
            return resp
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(2 * attempt)
    raise RuntimeError(f"Failed to fetch {url} after {retries} attempts: {last_err}") from last_err


def _download_if_needed(
    url: str,
    dest: Path,
    manifest: dict[str, dict[str, Any]],
    *,
    immutable: bool,
    force: bool = False,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rel_key = dest.name
    existing = manifest.get(rel_key)
    if immutable and not force and dest.exists() and existing:
        current_hash = sha256_file(dest)
        if current_hash == existing.get("sha256"):
            return {**existing, "status": "cached"}

    resp = _http_get_with_retry(url, params=params)
    dest.write_bytes(resp.content)
    digest = sha256_file(dest)
    status = "unchanged" if (existing and existing.get("sha256") == digest) else "updated"
    entry = {
        "source_url": resp.url,
        "file_path": rel_key,
        "sha256": digest,
        "bytes": dest.stat().st_size,
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "immutable": immutable,
        "status": status,
    }
    manifest[rel_key] = entry
    return entry


def _extract_ieso_max_date(csv_path: Path) -> date:
    max_d = date(2022, 1, 1)
    with csv_path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.startswith("\\") or line.startswith("Date,") or not line.strip():
                continue
            d_str = line.split(",", 1)[0].strip()
            try:
                d = date.fromisoformat(d_str)
                if d > max_d:
                    max_d = d
            except ValueError:
                continue
    return max_d


def ingest_previous_runs(
    paths: PipelinePaths, manifest: dict[str, dict[str, Any]], force: bool = False
) -> dict[str, Any]:
    """Cache archived forecasts (leads 1..7 days, plus the lead-0 values for reference)."""
    variables = [
        var if lead == 0 else f"{var}_previous_day{lead}"
        for var in WEATHER_VARS
        for lead in range(PREVIOUS_RUNS_MAX_LEAD + 1)
    ]
    params = {
        "latitude": TORONTO_LAT,
        "longitude": TORONTO_LON,
        "start_date": PREVIOUS_RUNS_START,
        "end_date": PREVIOUS_RUNS_END,
        "hourly": ",".join(variables),
        "timezone": TIMEZONE,
    }
    return _download_if_needed(
        OPEN_METEO_PREVIOUS_RUNS_URL,
        paths.bronze / PREVIOUS_RUNS_FILE,
        manifest,
        immutable=True,
        force=force,
        params=params,
    )


def run_bronze_ingestion(paths: PipelinePaths | None = None, force: bool = False) -> dict[str, Any]:
    """Ingest IESO hourly demand CSVs and Open-Meteo historical + forecast JSONs."""
    paths = paths or PipelinePaths()
    paths.ensure_dirs()
    manifest = _load_manifest(paths.manifest_path)

    # 1. IESO historical annual CSVs (immutable prior years)
    for year in IESO_HISTORICAL_YEARS:
        url = f"{IESO_BASE_URL}/PUB_Demand_{year}.csv"
        dest = paths.bronze / f"ieso_demand_{year}.csv"
        _download_if_needed(url, dest, manifest, immutable=True, force=force)

    # 2. IESO current year CSV (incremental refresh)
    current_ieso_dest = paths.bronze / "ieso_demand_current.csv"
    _download_if_needed(IESO_CURRENT_URL, current_ieso_dest, manifest, immutable=False, force=force)
    latest_ieso_date = _extract_ieso_max_date(current_ieso_dest)
    current_year = latest_ieso_date.year

    # 3. Open-Meteo Historical Archive JSON chunked by calendar year
    hourly_param = ",".join(WEATHER_VARS)
    for year in IESO_HISTORICAL_YEARS:
        dest = paths.bronze / f"open_meteo_archive_{year}.json"
        params = {
            "latitude": TORONTO_LAT,
            "longitude": TORONTO_LON,
            "start_date": f"{year}-01-01",
            "end_date": f"{year}-12-31",
            "hourly": hourly_param,
            "timezone": TIMEZONE,
        }
        _download_if_needed(OPEN_METEO_ARCHIVE_URL, dest, manifest, immutable=True, force=force, params=params)

    # Current year historical archive up to latest_ieso_date
    if current_year not in IESO_HISTORICAL_YEARS:
        dest_curr_weather = paths.bronze / f"open_meteo_archive_{current_year}.json"
        params_curr = {
            "latitude": TORONTO_LAT,
            "longitude": TORONTO_LON,
            "start_date": f"{current_year}-01-01",
            "end_date": latest_ieso_date.isoformat(),
            "hourly": hourly_param,
            "timezone": TIMEZONE,
        }
        _download_if_needed(
            OPEN_METEO_ARCHIVE_URL,
            dest_curr_weather,
            manifest,
            immutable=False,
            force=force,
            params=params_curr,
        )

    # 4. Open-Meteo Forecast API (past_days=10 to bridge ERA5 2-5d lag + 8 forecast_days for full 7d ahead)
    forecast_dest = paths.bronze / "open_meteo_forecast_7d.json"
    forecast_params = {
        "latitude": TORONTO_LAT,
        "longitude": TORONTO_LON,
        "hourly": hourly_param,
        "timezone": TIMEZONE,
        "past_days": 10,
        "forecast_days": 9,
    }
    _download_if_needed(
        OPEN_METEO_FORECAST_URL,
        forecast_dest,
        manifest,
        immutable=False,
        force=force,
        params=forecast_params,
    )

    # 5. Open-Meteo Previous Runs (archived forecasts for the realistic backtest)
    ingest_previous_runs(paths, manifest, force=force)

    _save_manifest(paths.manifest_path, manifest)
    return {
        "latest_ieso_date": latest_ieso_date.isoformat(),
        "bronze_files": len(manifest),
        "manifest_path": str(paths.manifest_path),
    }
