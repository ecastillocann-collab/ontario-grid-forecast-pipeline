#!/usr/bin/env python3
"""Check that every PBIR visual uses a built-in visualType and valid query role names.

Fails on:
  (a) a visualType outside the built-in allowlist. Desktop shows "To see this custom visual,
      add it to this report first: <type>" for these.
  (b) a role in visual.query.queryState that the visualType does not have.

The PBIR JSON schema cannot catch either: it accepts any visualType string and any role key.
Nothing here depends on the model, so it runs on any PBIR report. Standard library only.

    python powerbi/scripts/check_visualtypes.py [--report DIR]

--report is a *.Report folder (default: OntarioGridForecast.Report in this repo).
Exit code 0 if everything passes, 1 on any FAIL, 2 on bad arguments.

Evidence:
  SAMPLE_ROLES  types and roles found in 58 PBIX files from Microsoft's powerbi-desktop-samples
                repository, saved by Desktop (legacy Layout and PBIR). Each entry is the union of
                the role sets seen. A Desktop-saved PBIR report (Northbank) uses a subset of these.
  EXTRA_ROLES   roles those samples did not happen to use, for wells that Desktop offers on the
                visual (Tooltips, small multiples, latitude/longitude, gauge min/max, ...).
                These come from general knowledge of Desktop, NOT from the samples, and have not
                been checked against a saved file. Move a role up once a saved report shows it.

Left out on purpose: custom visuals (GUID-like names), "ganttChart" (in 2 samples, but not in
Desktop's built-in gallery as far as we know), and built-ins absent from the samples, such as the
R, Python and paginated report visuals. Add those with evidence if a report needs them.

Naming trap: "columnChart" and "barChart" are the STACKED charts; the clustered ones are
"clusteredColumnChart" and "clusteredBarChart". "stackedColumnChart" is not a visualType.
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

DEFAULT_REPORT = Path(__file__).resolve().parents[1] / "OntarioGridForecast.Report"

SAMPLE_ROLES = {
    # Bar, column, line, area and combo charts. "Rows" is the small multiples well.
    "areaChart": {"Category", "Rows", "Series", "Y"},
    "barChart": {"Category", "Rows", "Series", "Tooltips", "Y"},
    "clusteredBarChart": {"Category", "Rows", "Series", "Y"},
    "clusteredColumnChart": {"Category", "Rows", "Series", "Tooltips", "Y"},
    "columnChart": {"Category", "Gradient", "Series", "Tooltips", "Y"},
    "hundredPercentStackedAreaChart": {"Category", "Series", "Y"},
    "hundredPercentStackedBarChart": {"Category", "Series", "Y"},
    "hundredPercentStackedColumnChart": {"Category", "Series", "Y"},
    "lineChart": {"Category", "Rows", "Series", "Tooltips", "Y", "Y2"},
    "lineClusteredColumnComboChart": {"Category", "Rows", "Series", "Y", "Y2"},
    "lineStackedColumnComboChart": {"Category", "Rows", "Series", "Tooltips", "Y", "Y2"},
    "ribbonChart": {"Category", "Rows", "Series", "Y"},
    "stackedAreaChart": {"Category", "Series", "Y"},
    # Other charts
    "donutChart": {"Category", "Series", "Y"},
    "funnel": {"Category", "Y"},
    "gauge": {"TargetValue", "Tooltips", "Y"},
    "pieChart": {"Category", "Series", "Y"},
    "scatterChart": {"Category", "Gradient", "Play", "Series", "Size", "Tooltips", "X", "Y"},
    "treemap": {"Details", "Group", "Tooltips", "Values"},
    "waterfallChart": {"Breakdown", "Category", "Y"},
    # Maps
    "azureMap": {"Category", "Series", "Size", "Tooltips"},
    "esriVisual": {"Color", "Location", "Size"},
    "filledMap": {"Category", "Tooltips"},
    "map": {"Category", "Series", "Size", "Tooltips"},
    "shapeMap": {"Category", "Series", "Tooltips", "Value"},
    # Cards, tables and slicers
    "advancedSlicerVisual": {"Label", "Values"},
    "card": {"Values"},
    "cardVisual": {"Data", "Rows", "TrendVisualCategory"},
    "kpi": {"Goal", "Indicator", "TrendLine"},
    "listSlicer": {"Values"},
    "multiRowCard": {"Values"},
    "pivotTable": {"Columns", "Rows", "Values"},
    "slicer": {"Values"},
    "tableEx": {"Values"},
    "textSlicer": {"Values"},
    # AI visuals. Q&A stores the roles of whichever visual it generated.
    "aiNarratives": set(),
    "decompositionTreeVisual": {"Analyze", "ExplainBy", "Tooltips"},
    "keyDriversVisual": {"Details", "ExplainBy", "Target"},
    "qnaVisual": {"Category", "ExplainBy", "Fields", "Series", "Target", "Values", "Y"},
    # No query roles
    "actionButton": set(),
    "basicShape": set(),
    "bookmarkNavigator": set(),
    "image": set(),
    "pageNavigator": set(),
    "shape": set(),
    "textbox": set(),
}

EXTRA_ROLES = {
    "areaChart": {"Tooltips", "Y2"},
    "azureMap": {"X", "Y"},  # longitude, latitude
    "barChart": {"Gradient"},
    "clusteredBarChart": {"Gradient", "Tooltips"},
    "clusteredColumnChart": {"Gradient"},
    "columnChart": {"Rows"},
    "donutChart": {"Tooltips"},
    "filledMap": {"Gradient", "Series", "X", "Y"},
    "funnel": {"Gradient", "Tooltips"},
    "gauge": {"MaxValue", "MinValue"},
    "hundredPercentStackedAreaChart": {"Rows", "Tooltips"},
    "hundredPercentStackedBarChart": {"Rows", "Tooltips"},
    "hundredPercentStackedColumnChart": {"Rows", "Tooltips"},
    "lineClusteredColumnComboChart": {"Tooltips"},
    "map": {"Gradient", "X", "Y"},
    "pieChart": {"Tooltips"},
    "ribbonChart": {"Tooltips"},
    "stackedAreaChart": {"Rows", "Tooltips"},
    "treemap": {"Gradient"},
    "waterfallChart": {"Tooltips"},
}

ROLES = {vtype: roles | EXTRA_ROLES.get(vtype, set()) for vtype, roles in SAMPLE_ROLES.items()}

HINTS = {"stackedColumnChart": "columnChart", "stackedBarChart": "barChart"}


def check_visual(doc: dict, where: str) -> list[str]:
    visual = doc.get("visual", {})
    vtype = visual.get("visualType")
    if vtype not in ROLES:
        hint = f" (did you mean {HINTS[vtype]!r}?)" if vtype in HINTS else ""
        return [f"{where}: visualType {vtype!r} is not a known built-in type{hint}"]
    return [f"{where}: type {vtype!r} has no query role {role!r}; "
            f"valid roles: {', '.join(sorted(ROLES[vtype])) or 'none'}"
            for role in visual.get("query", {}).get("queryState", {}) if role not in ROLES[vtype]]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="*.Report folder in PBIR format")
    report = ap.parse_args().report
    pages = sorted(report.glob("definition/pages/*/page.json"))
    if not pages:
        ap.error(f"no definition/pages/*/page.json under {report}")

    errors, used, total = [], {}, 0
    for page_file in pages:
        page = json.loads(page_file.read_text(encoding="utf-8-sig"))
        for path in sorted(page_file.parent.glob("visuals/*/visual.json")):
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
            if "visualGroup" in doc:
                continue  # a group container, not a visual
            total += 1
            where = f"page {page.get('displayName')!r} ({page_file.parent.name}) / visual {path.parent.name}"
            errors += check_visual(doc, where)
            visual = doc.get("visual", {})
            used.setdefault(str(visual.get("visualType")), []).append(
                visual.get("query", {}).get("queryState", {}).keys())

    print(f"Report: {report.name}, {len(pages)} pages, {total} visuals")
    for vtype, role_lists in sorted(used.items()):
        counts = Counter(role for roles in role_lists for role in roles)
        print(f"    {vtype} x{len(role_lists)}: "
              + (", ".join(f"{role} x{n}" for role, n in sorted(counts.items())) or "no roles"))
    if not total:
        errors.append("report has no visuals")
    for err in errors:
        print(f"FAIL  {err}")
    print(f"\n{'FAIL' if errors else 'PASS'}: {total} visuals checked, {len(errors)} errors")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
