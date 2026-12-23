#!/usr/bin/env python3
"""Validate every PBIR file against the JSON schema its own "$schema" declares.

Schemas and everything they $ref are downloaded once from developer.microsoft.com
and cached. Requires: jsonschema>=4.18 (which brings in `referencing`).

    python powerbi/scripts/validate_pbir.py [--report DIR] [--schema-cache DIR]
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

from jsonschema.validators import validator_for
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT7

SCHEMA_HOST = "https://developer.microsoft.com/json-schemas/"
DEFAULT_REPORT = Path(__file__).resolve().parents[1] / "OntarioGridForecast.Report"
DEFAULT_CACHE = Path(os.environ.get("PBIR_SCHEMA_CACHE", Path.home() / ".cache" / "pbir-schemas"))


def load_schema(url: str, cache: Path) -> dict:
    """Return the schema at `url`, reading the cache before the network."""
    if not url.startswith(SCHEMA_HOST):
        raise ValueError(f"unexpected schema host: {url}")
    # Embedded schemas are served as schema-embedded.json but their $id says schema.embedded.json.
    url = url.split("#")[0].replace("schema.embedded.json", "schema-embedded.json")
    path = cache / url.removeprefix(SCHEMA_HOST)
    if not path.exists():
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                body = resp.read()
        except urllib.error.HTTPError:
            if not url.endswith("schema-embedded.json"):
                raise
            # No embedded variant published: use the standalone schema of the same version.
            return load_schema(url.replace("schema-embedded.json", "schema.json"), cache)
        json.loads(body)  # never cache an HTML error page
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def report_files(report: Path) -> list[Path]:
    definition = report / "definition"
    fixed = [report / "definition.pbir", definition / "version.json", definition / "report.json",
             definition / "pages" / "pages.json"]
    return fixed + sorted(definition.glob("pages/*/page.json")) + sorted(
        definition.glob("pages/*/visuals/*/visual.json"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    ap.add_argument("--schema-cache", type=Path, default=DEFAULT_CACHE)
    args = ap.parse_args()

    registry = Registry(retrieve=lambda uri: Resource.from_contents(
        load_schema(uri, args.schema_cache), default_specification=DRAFT7))

    files, failed = report_files(args.report), 0
    for path in files:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            schema = load_schema(doc["$schema"], args.schema_cache)
            errors = list(validator_for(schema)(schema, registry=registry).iter_errors(doc))
            messages = [f"{e.json_path}: {e.message[:300]}" for e in errors]
        except Exception as exc:  # a missing file or unresolvable schema is a failure, not a skip
            messages = [f"{type(exc).__name__}: {exc}"]
        failed += bool(messages)
        print(f"{'FAIL' if messages else 'PASS'}  {path.relative_to(args.report)}")
        for msg in messages:
            print(f"      {msg}")

    print(f"\n{len(files) - failed}/{len(files)} files valid")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
