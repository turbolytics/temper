"""The declared equality rules.

Each rule is a named, documented transform that can let two different-looking
results count as equal. Every rule the report applies is shown to the reader, so
nothing is silently normalized. A difference that no rule covers is a wrong
result (see compare.py).
"""
from decimal import Decimal, InvalidOperation

RULE_NAMES = ["type_alias", "numeric_scale", "float_precision", "row_order"]

DOC = {
    "type_alias": "timestamptz equals timestamp when the values are equal.",
    "numeric_scale": "numeric values equal ignoring trailing-zero scale "
    "(1040 equals 1040.0000).",
    "float_precision": "double precision and real values compared to 12 "
    "significant digits; numeric is always exact.",
    "row_order": "rows compared as a multiset unless the step has an explicit "
    "order by.",
}

# Type names that name the same thing. Each set collapses to its first member.
_TYPE_ALIASES = [
    {
        "timestamp",
        "timestamptz",
        "timestamp with time zone",
        "timestamp without time zone",
    },
]


def canon_type(sql_type: str) -> str:
    """Canonical name for a column type under the type_alias rule."""
    t = (sql_type or "").strip().lower()
    for group in _TYPE_ALIASES:
        if t in group:
            return sorted(group)[0]
    return t


def canon_timestamp(value: str) -> str:
    """A timestamp's instant, in UTC without an offset, under the type_alias rule."""
    from datetime import datetime, timezone

    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat(sep=" ")


def canon_float(value: str) -> str:
    """Canonical form of a float under the float_precision rule: 12 significant digits."""
    try:
        return format(float(value), ".12g")
    except (TypeError, ValueError):
        return str(value)


def canon_numeric(value: str) -> str:
    """Canonical form of a numeric value under the numeric_scale rule.

    Trailing-zero scale is dropped; a genuine difference survives.
    """
    try:
        return str(Decimal(str(value)).normalize())
    except (InvalidOperation, ValueError):
        return str(value)
