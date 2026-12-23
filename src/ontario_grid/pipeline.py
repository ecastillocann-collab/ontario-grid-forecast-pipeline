from __future__ import annotations

import argparse
import json
from typing import Any

from ontario_grid.bronze import run_bronze_ingestion
from ontario_grid.config import PipelinePaths
from ontario_grid.forecast import run_forecast_and_anomalies
from ontario_grid.gold import run_gold_layer
from ontario_grid.silver import run_silver_layer


def run_pipeline(force_bronze: bool = False) -> dict[str, Any]:
    paths = PipelinePaths()
    paths.ensure_dirs()

    bronze_res = run_bronze_ingestion(paths=paths, force=force_bronze)
    silver_res = run_silver_layer(paths=paths)
    enriched_load, fc_7d, bt_summary, fc_stats = run_forecast_and_anomalies(paths=paths)
    gold_res = run_gold_layer(
        enriched_load,
        fc_7d,
        bt_summary,
        bronze_file_count=bronze_res["bronze_files"],
        reject_count=silver_res["reject_rows"],
        backtest_report=fc_stats["realistic_backtest"],
        paths=paths,
    )

    return {
        "bronze": bronze_res,
        "silver": silver_res,
        "forecast": fc_stats,
        "gold": gold_res,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Ontario Grid Load Forecasting & Peak Anomaly Pipeline")
    parser.add_argument("--force-bronze", action="store_true", help="Re-download immutable historical bronze files")
    args = parser.parse_args()

    result = run_pipeline(force_bronze=args.force_bronze)
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
