#!/usr/bin/env python3
'''Flag TMDL property values with unescaped quotes.

Power BI Desktop rejects these with: "is expected to be an escaped string quoted
with '"', but in position N it has an un-escaped quote marker".

Rule, checked against Microsoft's TMDL serializer (Microsoft.AnalysisServices 19.120.4):
a scalar property value written as "name: value" is read as a quoted string only when,
after trimming, it both starts and ends with a double quote. Inside a quoted string every
literal quote must be doubled. A value that starts with a quote but does not end with one
(for example  #,0" MW" ) is literal, and quotes in it are fine.

A value that contains quotes and starts with one must therefore be wrapped and escaped:
    formatString: "TRUE";"TRUE";"FALSE"              <- rejected by Desktop
    formatString: """TRUE"";""TRUE"";""FALSE"""      <- accepted

Expression bodies (DAX/M after "="), "///" descriptions and backtick fences are skipped.

    python powerbi/scripts/check_tmdl.py [DEFINITION_DIR ...]

Defaults to every powerbi/*.SemanticModel/definition folder in this repo.
Exit code 1 if any problem is found.
'''
import re
import sys
from pathlib import Path

POWERBI = Path(__file__).resolve().parents[1]
PROPERTY = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:(.*)$")
DECL_WITH_EXPR = re.compile(r"^(\s*).*\S\s*=\s*(.*)$")
FENCE = "\x60\x60\x60"


def indent_of(line: str) -> int:
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip(" "))


def quoted_string_problem(value: str) -> str | None:
    """Return a message if value would be rejected as a malformed quoted string."""
    v = value.strip()
    if len(v) < 2 or not (v.startswith('"') and v.endswith('"')):
        return None
    inner = v[1:-1]
    i = 0
    while i < len(inner):
        if inner[i] == '"':
            if i + 1 < len(inner) and inner[i + 1] == '"':
                i += 2
                continue
            fixed = '"' + v.replace('"', '""') + '"'
            return (f"un-escaped quote marker at position {i + 1} of {v!r}; "
                    f"write {fixed} instead")
        i += 1
    return None


def check_file(path: Path) -> list[str]:
    problems = []
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    expr_indent: int | None = None  # indent of a declaration whose expression continues below
    for n, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped:
            continue
        ind = indent_of(line)
        if expr_indent is not None:
            # The body is two levels below its declaration; one level below are the
            # declaration's own properties (formatString, lineageTag, ...), which must be checked.
            if ind > expr_indent + 4:
                continue
            if ind <= expr_indent:
                expr_indent = None
        if stripped.startswith("///"):
            continue
        p = PROPERTY.match(line)
        if p:
            msg = quoted_string_problem(p.group(2))
            if msg:
                problems.append(f"{path}:{n}: {p.group(1)}: {msg}")
            continue
        m = DECL_WITH_EXPR.match(line)
        if m and "=" in stripped and not stripped.startswith(FENCE):
            expr_indent = ind
    return problems


def main(argv: list[str]) -> int:
    roots = [Path(a) for a in argv] or sorted(POWERBI.glob("*.SemanticModel/definition"))
    if not roots:
        print("no TMDL definition folders found")
        return 1
    total = 0
    files = 0
    for root in roots:
        targets = [root] if root.is_file() else sorted(root.rglob("*.tmdl"))
        for f in targets:
            files += 1
            for problem in check_file(f):
                total += 1
                print("FAIL", problem)
    if total:
        print(f"{total} TMDL quoting problem(s) in {files} file(s)")
        return 1
    print(f"PASS {files} TMDL file(s): no unescaped quotes in property values")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
