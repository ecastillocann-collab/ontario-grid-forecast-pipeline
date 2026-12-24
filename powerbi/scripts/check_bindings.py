#!/usr/bin/env python3
"""Check that the PBIR report only uses fields that exist in the TMDL model.

Covers field references (projections, sorts, filters, formatting expressions),
queryRefs, sort fields, data visuals with nothing bound, formatting selectors, names,
page bounds, overlaps, leftover legacy report.json, DAX references in measures,
calculated columns and calculated tables, that _Measures.tmdl and Measures.dax
agree, and that aggregate-only wells hold measures, aggregated columns, or columns
whose summarizeBy is not none. X, Y, Y2 and Size wells of every visual type, including a
scatterChart with or without Details, must also be numeric: a bare column there fails if its
dataType is not int64/double/decimal or its summarizeBy is none. Measures and Aggregation(...)
projections pass. It does not run DAX or render visuals. Standard library only.

    python powerbi/scripts/check_bindings.py
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "OntarioGridForecast.Report"
DEFINITION = ROOT / "OntarioGridForecast.SemanticModel" / "definition"
TABLES = DEFINITION / "tables"
UNBOUND_TYPES = {"textbox", "shape", "pageNavigator"}  # visuals that need no fields

errors: list[str] = []


def parse_model():
    """Return ({table: {"Column": names, "Measure": names}}, {measure: DAX}, {calculated object: DAX}, lineage tags)."""
    model, dax, calc, tags = {}, {}, {}, []
    for path in sorted(TABLES.glob("*.tmdl")):
        table = None
        store = key = None  # where the expression being read is collected
        for line in path.read_text(encoding="utf-8").splitlines():
            if m := re.match(r"table (?:'(.+)'|(\S+))$", line):
                table = m[1] or m[2]
                model[table] = {"Column": [], "Measure": []}
            elif m := re.match(r"\t(column|measure) (?:'((?:[^']|'')+)'|([^\s=]+))\s*(=)?\s*(.*)$", line):
                name = (m[2] or m[3]).replace("''", "'")
                model[table][m[1].capitalize()].append(name)
                store = None
                if m[4]:  # a measure, or a calculated column
                    store, key = (dax, name) if m[1] == "measure" else (calc, f"{table}[{name}]")
                    store[key] = m[5]
            elif re.match(r"\tpartition .+ = calculated$", line):
                store, key = calc, table
                store[key] = ""
            elif re.match(r"\t\S", line):
                store = None
            elif store is not None and line.startswith("\t\t\t"):
                store[key] += "\n" + line
            if m := re.match(r"\s*lineageTag: (\S+)", line):
                tags.append(m[1])
    return model, dax, calc, tags


def squash(expr: str) -> str:
    return re.sub(r"\s+", "", expr)


def check_model(model, dax, calc, tags):
    for kind, items in (("lineageTag", tags), ("measure", [n for t in model.values() for n in t["Measure"]])):
        errors.extend(f"model: duplicate {kind} {k}" for k, n in Counter(items).items() if n > 1)

    text = (ROOT / "Measures.dax").read_text(encoding="utf-8")
    text = "\n".join(l for l in text.splitlines() if not l.startswith("//"))
    exported = dict(re.findall(r"^\[(.+?)\] :=\n(.*?)(?=^\[.+?\] :=$|\Z)", text, re.S | re.M))
    for name in sorted(dax.keys() | exported.keys()):
        if squash(dax.get(name, "")) != squash(exported.get(name, "")):
            errors.append(f"model: '{name}' differs between _Measures.tmdl and Measures.dax")

    listed = re.findall(r"^ref table '?(.+?)'?$", (DEFINITION / "model.tmdl").read_text(encoding="utf-8"), re.M)
    if sorted(listed) != sorted(model):
        errors.append("model: 'ref table' entries in model.tmdl do not match the table files")

    for name, expr in [*dax.items(), *calc.items()]:
        code = re.sub(r'"[^"]*"', '""', expr)  # ignore string literals
        for table, field in re.findall(r"(\w+)?\[([^\]]+)\]", code):
            found = field in model.get(table, {}).get("Column", []) if table else field in dax
            if not found:
                errors.append(f"model: '{name}' references unknown {table}[{field}]")


def check_refs(node, model, where, aliases=None):
    """Recursively check every Column/Measure expression; return how many were seen."""
    seen = 0
    if isinstance(node, dict):
        if isinstance(node.get("From"), list):  # a query scope: Source aliases -> entities
            aliases = {f["Name"]: f.get("Entity") for f in node["From"]}
        for kind in ("Column", "Measure"):
            ref = node.get(kind)
            if isinstance(ref, dict) and "Property" in ref:
                seen += 1
                src = ref["Expression"]["SourceRef"]
                entity = src.get("Entity") or (aliases or {}).get(src.get("Source"))
                if entity not in model:
                    errors.append(f"{where}: unknown table {src}")
                elif ref["Property"] not in model[entity][kind]:
                    errors.append(f"{where}: no {kind.lower()} {entity}[{ref['Property']}]")
        for value in node.values():
            seen += check_refs(value, model, where, aliases)
    elif isinstance(node, list):
        for value in node:
            seen += check_refs(value, model, where, aliases)
    return seen


def metadata_selectors(node):
    if isinstance(node, dict):
        if isinstance(node.get("selector"), dict) and "metadata" in node["selector"]:
            yield node["selector"]["metadata"]
        for value in node.values():
            yield from metadata_selectors(value)
    elif isinstance(node, list):
        for value in node:
            yield from metadata_selectors(value)


# Roles whose fields Power BI must aggregate. A column there with summarizeBy none and no
# aggregation function cannot be summarized, so the visual fails to render.
VALUE_ROLES = {
    "lineChart": {"Y", "Y2"},
    "areaChart": {"Y", "Y2"},
    "stackedAreaChart": {"Y", "Y2"},
    "columnChart": {"Y"},
    "clusteredColumnChart": {"Y"},
    "stackedColumnChart": {"Y"},
    "barChart": {"Y"},
    "clusteredBarChart": {"Y"},
    "stackedBarChart": {"Y"},
    "lineClusteredColumnComboChart": {"Y", "Y2"},
    "lineStackedColumnComboChart": {"Y", "Y2"},
    "waterfallChart": {"Y"},
    "card": {"Values"},
    "multiRowCard": {"Values"},
    "kpi": {"Indicator"},
    "gauge": {"Y"},
}
# Numeric wells, checked on every visual type. Scatter is covered with or without Details (PBIR
# role "Category", the Desktop "Values" well): with Details, Desktop shows "Remove Values to
# display x- and y-axis pairs"; without, a dateTime X against an unsummarized Y shows "Your x- and
# y-axis values aren't playing together nicely".
NUMERIC_ROLES = {"X", "Y", "Y2", "Size"}
NUMERIC_TYPES = {"int64", "double", "decimal"}


def column_properties():
    """Return {(table, column): {"dataType": ..., "summarizeBy": ...}}, holding only the properties TMDL states."""
    out = {}
    for path in sorted(TABLES.glob("*.tmdl")):
        table = col = None
        for line in path.read_text(encoding="utf-8").splitlines():
            if m := re.match(r"table (?:'(.+)'|(\S+))$", line):
                table = m[1] or m[2]
            elif m := re.match(r"	column (?:'((?:[^']|'')+)'|([^\s=]+))", line):
                col = (m[1] or m[2]).replace("''", "'")
                out[(table, col)] = {}
            elif re.match(r"	(measure|partition|hierarchy) ", line):
                col = None
            elif col and (m := re.match(r"		(dataType|summarizeBy): (\S+)", line)):
                out[(table, col)][m[1]] = m[2]
    return out


def check_aggregation(doc, where, columns):
    visual = doc["visual"]
    vtype = visual.get("visualType")
    qs = visual.get("query", {}).get("queryState", {})
    roles = VALUE_ROLES.get(vtype, set()) | NUMERIC_ROLES
    for role in sorted(roles & qs.keys()):
        for proj in qs[role].get("projections", []):
            field = proj.get("field", {})
            if "Column" not in field:
                continue  # measures and Aggregation(...) projections are already aggregated
            col = field["Column"]
            entity = col["Expression"]["SourceRef"].get("Entity")
            props = columns.get((entity, col["Property"]))
            if props is None:
                continue  # unknown column: check_refs already reports it
            problems = []
            dtype = props.get("dataType", "unknown")
            if role in NUMERIC_ROLES and dtype not in NUMERIC_TYPES:
                problems.append(f"non-numeric dataType {dtype}")
            if props.get("summarizeBy") == "none":
                problems.append("summarizeBy none and no aggregation")
            if problems:
                errors.append(f"{where}: {role} uses column {entity}[{col['Property']}] with "
                              f"{' and '.join(problems)}; bind a measure or an aggregation")


def check_visual(path, page, model):
    doc = json.loads(path.read_text(encoding="utf-8"))
    where = f"{page['displayName']} / {doc['name']} ({doc['visual']['visualType']})"
    if doc["name"] != path.parent.name:
        errors.append(f"{where}: folder is {path.parent.name}")

    refs, fields = set(), []
    for role, state in doc["visual"].get("query", {}).get("queryState", {}).items():
        for proj in state["projections"]:
            (kind, field), = proj["field"].items()
            refs.add(proj["queryRef"])
            fields.append(proj["field"])
            if kind == "Aggregation":
                continue  # queryRef is Sum(table.column) etc.; check_refs covers the column inside
            expected = f"{field['Expression']['SourceRef']['Entity']}.{field['Property']}"
            if proj["queryRef"] != expected:
                errors.append(f"{where}: {role} queryRef {proj['queryRef']!r} should be {expected!r}")
    if not refs and doc["visual"]["visualType"] not in UNBOUND_TYPES:
        errors.append(f"{where}: data visual has no bound fields")
    for sort in doc["visual"].get("query", {}).get("sortDefinition", {}).get("sort", []):
        if sort["field"] not in fields:
            errors.append(f"{where}: sorted by a field that is not in the visual")
    for selector in metadata_selectors(doc["visual"].get("objects", {})):
        if selector not in refs:
            errors.append(f"{where}: formatting targets {selector!r}, which is not in the visual")

    pos = doc["position"]
    if (pos["x"] < 0 or pos["y"] < 0 or pos["width"] <= 0 or pos["height"] <= 0
            or pos["x"] + pos["width"] > page["width"] or pos["y"] + pos["height"] > page["height"]):
        errors.append(f"{where}: outside the page: {pos}")
    return doc, where, check_refs(doc, model, where)


def main() -> int:
    model, dax, calc, tags = parse_model()
    check_model(model, dax, calc, tags)
    print(f"Model: {len(model)} tables, {sum(len(t['Column']) for t in model.values())} columns, {len(dax)} measures, "
          f"{len(calc)} calculated tables/columns")

    if (REPORT / "report.json").exists():
        errors.append("legacy report.json is still present next to definition/")

    pages_dir = REPORT / "definition" / "pages"
    meta = json.loads((pages_dir / "pages.json").read_text(encoding="utf-8"))
    folders = {p.parent.name for p in pages_dir.glob("*/page.json")}
    if set(meta["pageOrder"]) != folders or len(meta["pageOrder"]) != len(folders):
        errors.append("pages.json pageOrder does not match the page folders")
    if meta["activePageName"] not in folders:
        errors.append("pages.json activePageName is not a page")

    names, filters, total = [], [], 0
    columns = column_properties()
    for name in [n for n in meta["pageOrder"] if n in folders]:
        page = json.loads((pages_dir / name / "page.json").read_text(encoding="utf-8"))
        if page["name"] != name:
            errors.append(f"page folder {name} has name {page['name']}")
        nrefs = check_refs(page, model, f"{page['displayName']} (page)")
        visuals = [check_visual(p, page, model) for p in sorted((pages_dir / name).glob("visuals/*/visual.json"))]
        if not visuals:
            errors.append(f"{page['displayName']}: page has no visuals")
        for v, where, _ in visuals:
            check_aggregation(v, where, columns)
        for i, (a, where_a, n) in enumerate(visuals):
            nrefs += n
            pa = a["position"]
            for b, where_b, _ in visuals[i + 1:]:
                pb = b["position"]
                if (pa["x"] < pb["x"] + pb["width"] and pb["x"] < pa["x"] + pa["width"]
                        and pa["y"] < pb["y"] + pb["height"] and pb["y"] < pa["y"] + pa["height"]):
                    errors.append(f"overlap: {where_a} and {where_b}")
        names += [name] + [v["name"] for v, _, _ in visuals]
        for owner in [page] + [v for v, _, _ in visuals]:
            filters += [f["name"] for f in owner.get("filterConfig", {}).get("filters", [])]
        types = Counter(v["visual"]["visualType"] for v, _, _ in visuals)
        print(f"{page['displayName']}: {len(visuals)} visuals, {nrefs} field references")
        print("    " + ", ".join(f"{t} x{n}" for t, n in sorted(types.items())))
        total += nrefs

    errors.extend(f"duplicate name {k}" for k, n in Counter(names + filters).items() if n > 1)
    for err in errors:
        print(f"FAIL  {err}")
    print(f"\n{'FAIL' if errors else 'PASS'}: {total} field references checked, {len(errors)} errors")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
