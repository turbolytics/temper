"""The expected-rows answer key (journeys.expected_answer_key).

A feature check's project commits the rows each model should produce, so every
subject, PostgreSQL included, is compared with them and none is the answer key:

    expected/<model>.csv    a header row, then one row per expected row
    expected/types.yml      <model>: {<column>: <the comparison's type name>}
    expected/statuses.yml   <test name>: pass | fail | error   (optional)

Values come from the source case or the definition of the type or macro, never
from running a warehouse. An unquoted empty field is NULL, written "None" as the
runner writes a NULL it reads; a quoted empty field ("") is an empty string.
"""
import os
from typing import Dict, List, Optional, Tuple

import yaml

EXPECTED_ROWS = "expected rows"  # the cell's reference ending


def _fields(line: str) -> List[Tuple[str, bool]]:
    """One CSV line's fields, each with whether it was quoted."""
    out, i, n = [], 0, len(line)
    while True:
        if i < n and line[i] == '"':
            i += 1
            buf = []
            while i < n:
                if line[i] == '"':
                    if i + 1 < n and line[i + 1] == '"':
                        buf.append('"')
                        i += 2
                        continue
                    i += 1
                    break
                buf.append(line[i])
                i += 1
            out.append(("".join(buf), True))
        else:
            j = line.find(",", i)
            j = n if j < 0 else j
            out.append((line[i:j], False))
            i = j
        if i >= n:
            return out
        i += 1  # the comma
        if i == n:  # a trailing comma: one more, empty, field
            out.append(("", False))
            return out


def _read_csv(path: str) -> Tuple[List[str], List[Dict[str, str]]]:
    with open(path, encoding="utf-8") as fh:
        lines = [ln.rstrip("\r\n") for ln in fh if ln.strip("\r\n")]
    columns = [name for name, _ in _fields(lines[0])]
    rows = []
    for ln in lines[1:]:
        fields = _fields(ln)
        if len(fields) != len(columns):
            raise ValueError(f"{path}: a row has {len(fields)} fields, the header {len(columns)}: {ln!r}")
        rows.append({c: (v if (v or quoted) else "None") for c, (v, quoted) in zip(columns, fields)})
    return columns, rows


def expected_tables(project_dir: str) -> Dict[str, dict]:
    """Every expected table, keyed like a built table (public.<model>), in the shape
    load_reference_snapshot takes."""
    d = os.path.join(project_dir, "expected")
    with open(os.path.join(d, "types.yml")) as fh:
        types = yaml.safe_load(fh) or {}
    out = {}
    for name in sorted(os.listdir(d)):
        if not name.endswith(".csv"):
            continue
        model = name[:-4]
        columns, rows = _read_csv(os.path.join(d, name))
        declared = types.get(model) or {}
        missing = [c for c in columns if c not in declared]
        if missing:
            raise ValueError(f"expected/types.yml gives no type for {model}: {', '.join(missing)}")
        out["public." + model] = {"columns": columns, "types": {c: declared[c] for c in columns}, "rows": rows}
    return out


def expected_statuses(project_dir: str) -> Dict[str, str]:
    """Each listed test's expected final status, keyed like a test node (test:<name>)."""
    path = os.path.join(project_dir, "expected", "statuses.yml")
    if not os.path.exists(path):
        return {}
    with open(path) as fh:
        return {"test:" + k: str(v) for k, v in (yaml.safe_load(fh) or {}).items()}


def use_expected(io, project_dir: str) -> str:
    """Point a cell at the committed rows instead of a reference build; returns the
    reference ending the ledger records."""
    io.load_reference_snapshot(expected_tables(project_dir), only_listed=True)
    io.expected_statuses = expected_statuses(project_dir)
    return EXPECTED_ROWS


def status_result(expected: str, got: Optional[str]) -> dict:
    if got is None:
        return {"equal": False, "difference": f"expected {expected}, the test didn't run", "rule": None}
    if got == expected:
        return {"equal": True, "difference": None, "rule": None}
    return {"equal": False, "difference": f"expected {expected}, got {got}", "rule": None}
