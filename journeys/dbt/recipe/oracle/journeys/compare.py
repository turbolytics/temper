"""Compare a product's finished table to the answer key's.

Values decide equality. Numbers compare numerically across int, bigint, numeric
and double (exactly between exact types, to the float rule when either side is
a float). A column whose type differs from the answer key's is flagged in
``Comparison.types`` and named; it is never a different output on its own.
Equality uses only the named rules in normalize.py, and the comparison reports
which rule (if any) was needed. A value difference no rule covers is unequal,
and the difference is named, never hidden.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from journeys import normalize

_EXACT_TYPES = {"numeric", "decimal", "int", "integer", "bigint", "smallint"}
_FLOAT_TYPES = {"float", "double precision", "real", "float4", "float8"}
_NUMBER_TYPES = _EXACT_TYPES | _FLOAT_TYPES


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
    # Columns whose type differs from the answer key's, e.g.
    # "amount: double precision vs int". Flagged, never failed on.
    types: List[str] = field(default_factory=list)


def _t(types: Dict[str, str], col: str) -> str:
    return (types.get(col, "") or "").strip().lower()


def _canon_type(t: str, rules) -> str:
    return normalize.canon_type(t) if "type_alias" in rules else t


def _canonizer(pt: str, rt: str, rules):
    """How one column's values are compared, given both sides' types."""
    if pt in _NUMBER_TYPES and rt in _NUMBER_TYPES:
        if (pt in _FLOAT_TYPES or rt in _FLOAT_TYPES) and "float_precision" in rules:
            return normalize.canon_float
        if pt in _EXACT_TYPES and rt in _EXACT_TYPES and "numeric_scale" in rules:
            return normalize.canon_numeric
        return str
    ts = normalize.canon_type("timestamp")
    if "type_alias" in rules and normalize.canon_type(pt) == ts and normalize.canon_type(rt) == ts:
        return normalize.canon_timestamp
    return str


def _rows(p: Table, r: Table, rules):
    cols = sorted(p.columns)
    canon = {c: _canonizer(_t(p.types, c), _t(r.types, c), rules) for c in cols}
    norm = lambda row: tuple(canon[c](row.get(c)) for c in cols)  # noqa: E731
    return [norm(row) for row in p.rows], [norm(row) for row in r.rows]


def _equal(p: Table, r: Table, rules) -> bool:
    if set(p.columns) != set(r.columns):
        return False
    pr, rr = _rows(p, r, rules)
    if "row_order" in rules:
        return sorted(pr) == sorted(rr)
    return pr == rr


def _type_flags(p: Table, r: Table, rules) -> List[str]:
    return [
        f"{c}: {p.types.get(c)} vs {r.types.get(c)}"
        for c in p.columns
        if c in r.types and _canon_type(_t(p.types, c), rules) != _canon_type(_t(r.types, c), rules)
    ]


def _describe(p: Table, r: Table, rules) -> str:
    if set(p.columns) != set(r.columns):
        return f"columns {sorted(p.columns)} vs {sorted(r.columns)}"
    pr, rr = _rows(p, r, rules)
    for raw, norm in zip(p.rows, pr):
        if norm not in rr:
            return f"row {dict(raw)} has no match in the answer key"
    if len(p.rows) != len(r.rows):
        return f"{len(p.rows)} rows vs {len(r.rows)} in the answer key"
    return "tables differ"


def compare_tables(product: Table, reference: Table, rules: List[str]) -> Comparison:
    rules = list(rules)
    flags = _type_flags(product, reference, rules) if set(product.columns) == set(reference.columns) else []
    if not _equal(product, reference, rules):
        return Comparison(equal=False, difference=_describe(product, reference, rules), types=flags)
    needed = [
        name
        for name in normalize.RULE_NAMES
        if name in rules and not _equal(product, reference, [x for x in rules if x != name])
    ]
    return Comparison(equal=True, rule_applied="+".join(needed) or None, types=flags)


def compare_snapshots(built: Dict[str, dict], golden: Dict[str, dict]) -> Dict[str, dict]:
    """Compare every table a build made with a golden: tables a person approved
    as the correct answers. Both are {canonical name: Table as a dict}, the shape
    `oracle reference` saves. A table on one side only is unequal and named."""
    out = {}
    for key in sorted(set(built) | set(golden)):
        if key not in built:
            out[key] = {"equal": False, "difference": "not built on this database", "rule": None, "types": []}
        elif key not in golden:
            out[key] = {"equal": False, "difference": "not in the golden", "rule": None, "types": []}
        else:
            c = compare_tables(Table(**built[key]), Table(**golden[key]), normalize.RULE_NAMES)
            out[key] = {"equal": c.equal, "difference": c.difference, "rule": c.rule_applied, "types": c.types}
    return out
