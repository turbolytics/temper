"""Compare a product's finished table to the answer key's.

Equality is decided only by the named rules in normalize.py, and the comparison
reports which rule (if any) was needed. A difference no rule covers is unequal,
and the difference is named — never hidden.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from journeys import normalize

_NUMERIC_TYPES = {"numeric", "decimal", "int", "integer", "bigint", "smallint"}
_FLOAT_TYPES = {"float", "double precision", "real", "float4", "float8"}


@dataclass
class Table:
    columns: List[str]
    types: Dict[str, str]
    rows: List[Dict[str, str]] = field(default_factory=list)


@dataclass
class Comparison:
    equal: bool
    rule_applied: Optional[str] = None
    difference: Optional[str] = None


def _canon_type(t: str, rules) -> str:
    return normalize.canon_type(t) if "type_alias" in rules else (t or "").strip().lower()


def _canon_cell(col: str, value, types: Dict[str, str], rules) -> str:
    t = (types.get(col, "") or "").strip().lower()
    if "float_precision" in rules and t in _FLOAT_TYPES:
        return normalize.canon_float(value)
    if "numeric_scale" in rules and t in _NUMERIC_TYPES:
        return normalize.canon_numeric(value)
    if "type_alias" in rules and normalize.canon_type(t) == normalize.canon_type("timestamp"):
        return normalize.canon_timestamp(value)
    return str(value)


def _norm_row(row: Dict[str, str], columns, types, rules):
    return tuple(_canon_cell(c, row.get(c), types, rules) for c in columns)


def _types_match(p: Table, r: Table, rules) -> bool:
    return all(
        _canon_type(p.types.get(c, ""), rules) == _canon_type(r.types.get(c, ""), rules)
        for c in p.columns
    )


def _rows_equal(p: Table, r: Table, rules) -> bool:
    cols = sorted(p.columns)
    pr = [_norm_row(row, cols, p.types, rules) for row in p.rows]
    rr = [_norm_row(row, cols, r.types, rules) for row in r.rows]
    if "row_order" in rules:
        return sorted(pr) == sorted(rr)
    return pr == rr


def _equal(p: Table, r: Table, rules) -> bool:
    if set(p.columns) != set(r.columns):
        return False
    if not _types_match(p, r, rules):
        return False
    return _rows_equal(p, r, rules)


def _describe(p: Table, r: Table, rules) -> str:
    if set(p.columns) != set(r.columns):
        return f"columns {sorted(p.columns)} vs {sorted(r.columns)}"
    for c in p.columns:
        pt, rt = _canon_type(p.types.get(c, ""), rules), _canon_type(r.types.get(c, ""), rules)
        if pt != rt:
            return f"column {c!r} type {p.types.get(c)!r} vs {r.types.get(c)!r}"
    cols = sorted(p.columns)
    rr = [_norm_row(row, cols, r.types, rules) for row in r.rows]
    for raw, norm in ((row, _norm_row(row, cols, p.types, rules)) for row in p.rows):
        if norm not in rr:
            return f"row {dict(raw)} has no match in the answer key"
    if len(p.rows) != len(r.rows):
        return f"{len(p.rows)} rows vs {len(r.rows)} in the answer key"
    return "tables differ"


def compare_tables(product: Table, reference: Table, rules: List[str]) -> Comparison:
    rules = list(rules)
    if not _equal(product, reference, rules):
        return Comparison(
            equal=False, rule_applied=None, difference=_describe(product, reference, rules)
        )
    needed = [
        name
        for name in normalize.RULE_NAMES
        if name in rules and not _equal(product, reference, [x for x in rules if x != name])
    ]
    return Comparison(equal=True, rule_applied="+".join(needed) or None, difference=None)
