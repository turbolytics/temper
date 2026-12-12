"""Compare one client's action result with the reference driver's.

Every client renders values as text by one rule (see the client protocol in
docs/superpowers/plans/2026-12-12-snowflake-driver-parity.md). Here the texts
compare by meaning: numbers exactly (as doubles only in the reference's FLOAT
columns), timestamps as instants to the nanosecond, JSON as parsed values,
everything else as text. Elapsed times, session IDs and the drivers'
own type names are evidence and never compared.
"""
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional


def _decimal(text: str) -> Optional[Decimal]:
    try:
        d = Decimal(text.strip())
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


# The reference driver's names for a double column (the connector reports FLOAT, DOUBLE and REAL as REAL).
FLOAT_TYPES = {"REAL", "FLOAT", "FLOAT4", "FLOAT8", "DOUBLE", "DOUBLE PRECISION"}

# DML is the one kind of statement whose row count means the same thing to every driver.
_DML = re.compile(r"^\s*(INSERT|UPDATE|DELETE|MERGE)\b", re.IGNORECASE)


def _non_finite(text: str) -> Optional[str]:
    """"inf", "-inf" or "nan" for any language's spelling of them (Python inf, Go +Inf, JS Infinity)."""
    try:
        d = Decimal(text.strip())
    except (InvalidOperation, ValueError):
        return None
    if d.is_nan():
        return "nan"
    if d.is_infinite():
        return "-inf" if d < 0 else "inf"
    return None


_TIME = re.compile(r"^(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?$")


def _time_of_day(text: str):
    """A time of day as (h, m, s, nanoseconds): 12:34:56.789 and 12:34:56.789000 are one value."""
    m = _TIME.match(text.strip())
    if not m:
        return None
    h, mi, se, frac = m.groups()
    return int(h), int(mi), int(se), int((frac or "").ljust(9, "0"))


_FRACTION = re.compile(r"^(.*T\d{2}:\d{2}:\d{2})\.(\d{1,9})(.*)$")


def _instant(text: str):
    """(datetime without its fraction, nanoseconds, offset text) or None. datetime.fromisoformat keeps only
    microseconds, so the fraction is split off first: .999999999 and .999999 stay different."""
    t = text.strip().replace(" ", "T", 1)
    if len(t) < 10 or t[4:5] != "-":
        return None
    nanos, m = 0, _FRACTION.match(t)
    if m:
        t, nanos = m.group(1) + m.group(3), int(m.group(2).ljust(9, "0"))
    try:
        dt = datetime.fromisoformat(t)
    except ValueError:
        return None
    offset = None if dt.tzinfo is None else dt.utcoffset()
    return dt, nanos, offset


def _same_instant(ta, tb, wall_clock: bool) -> bool:
    (da, na, oa), (db, nb, ob) = ta, tb
    if (oa is None) != (ob is None):
        return False  # a naive timestamp never equals one with an offset
    if wall_clock and oa != ob:
        return False  # the offset the driver applied is part of the value
    if oa is not None:
        da, db = da.astimezone(timezone.utc), db.astimezone(timezone.utc)
    return (da, na) == (db, nb)


def _json(text: str):
    t = text.strip()
    if not t or t[0] not in "{[":
        return None
    try:
        return json.loads(t)
    except ValueError:
        return None


def same_value(a: Optional[str], b: Optional[str], as_double: bool = False, wall_clock: bool = False) -> bool:
    """Whether two rendered values mean the same thing. as_double: the reference's column is a FLOAT, so two
    printings of one double (Python 5e-324, Java 4.9E-324) are one value. Anywhere else numbers compare
    exactly, so a NUMBER a driver squeezed through a double (9007199254740993 -> ...992) stays different.
    wall_clock: the offset a driver applied to a timestamp counts, not only the instant."""
    if a is None or b is None:
        return a is None and b is None
    da, db = _decimal(a), _decimal(b)
    if da is not None and db is not None:
        return float(da) == float(db) if as_double else da == db
    na, nb = _non_finite(a), _non_finite(b)
    if na is not None and nb is not None:
        return na == nb  # inf, +Inf and Infinity are one value; nan and NaN too
    ha, hb = _time_of_day(a), _time_of_day(b)
    if ha is not None and hb is not None:
        return ha == hb
    ta, tb = _instant(a), _instant(b)
    if ta is not None and tb is not None:
        return _same_instant(ta, tb, wall_clock)
    ja, jb = _json(a), _json(b)
    if ja is not None and jb is not None:
        return ja == jb
    return a == b


def _same_code(a, b) -> bool:
    """Error codes: drivers report Snowflake's 001003 as "001003", "1003" or 1003."""
    sa, sb = str(a if a is not None else "").strip(), str(b if b is not None else "").strip()
    if sa.isdigit() and sb.isdigit():
        return int(sa) == int(sb)
    return sa == sb


def _rows_difference(ref_rows, got_rows, columns, types=None, wall_clock=False) -> Optional[str]:
    ref_rows, got_rows = ref_rows or [], got_rows or []
    if len(ref_rows) != len(got_rows):
        return f"{len(got_rows)} rows, the reference has {len(ref_rows)}"
    for r, (ref_row, got_row) in enumerate(zip(ref_rows, got_rows), 1):
        if len(ref_row) != len(got_row):
            return f"row {r}: {len(got_row)} columns, the reference has {len(ref_row)}"
        for c, (x, y) in enumerate(zip(ref_row, got_row)):
            as_double = bool(types) and c < len(types) and str(types[c]).upper() in FLOAT_TYPES
            if not same_value(x, y, as_double=as_double, wall_clock=wall_clock):
                name = columns[c] if columns and c < len(columns) else str(c + 1)
                return f"row {r}, column {name}: {x!r} vs {y!r}"
    return None


def compare_action(ref: dict, got: dict, rule: Optional[str] = None, sql: Optional[str] = None) -> dict:
    """{"equal", "difference", "rule"}: the ledger's shape for one compared output. rule "wall_clock" (a
    step's compare:) also compares the offset each timestamp carries. A row count is compared only for DML:
    for DDL and session statements drivers report 1, 0 or nothing, and none of those is the database's."""
    def out(difference: Optional[str]) -> dict:
        return {"equal": difference is None, "difference": difference, "rule": rule}

    if got.get("status") != ref.get("status"):
        return out(f"status {got.get('status')!r}, the reference's is {ref.get('status')!r}")
    status = ref.get("status")
    if status == "error":
        rc, gc = (ref.get("error") or {}).get("code"), (got.get("error") or {}).get("code")
        return out(None if _same_code(rc, gc) else f"error code {gc!r}, the reference's is {rc!r}")
    if status == "cancelled":
        return out(_rows_difference(ref.get("after"), got.get("after"), None)
                   if ref.get("after") is not None and got.get("after") is not None
                   else (None if ref.get("after") == got.get("after") else "after the cancel: no result"))
    keys = ("rowcount", "succeeded", "distinct") if sql is None or _DML.match(sql) else ("succeeded", "distinct")
    for key in keys:
        if ref.get(key) is not None and got.get(key) != ref.get(key):
            return out(f"{key} {got.get(key)!r}, the reference's is {ref.get(key)!r}")
    return out(_rows_difference(ref.get("rows"), got.get("rows"), ref.get("columns"), ref.get("types"),
                                wall_clock=rule == "wall_clock"))
