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
import struct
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


_TIME = re.compile(r"^(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,12}))?$")  # Trino's TIME(12) is picoseconds


def _time_of_day(text: str):
    """A time of day as (h, m, s, picoseconds): 12:34:56.789 and 12:34:56.789000 are one value."""
    m = _TIME.match(text.strip())
    if not m:
        return None
    h, mi, se, frac = m.groups()
    return int(h), int(mi), int(se), int((frac or "").ljust(12, "0"))


_FRACTION = re.compile(r"^(.*T\d{2}:\d{2}:\d{2})\.(\d{1,12})(.*)$")


def _instant(text: str):
    """(datetime without its fraction, picoseconds, offset text) or None. datetime.fromisoformat keeps only
    microseconds, so the fraction is split off first: .999999999 and .999999 stay different."""
    t = text.strip().replace(" ", "T", 1)
    if len(t) < 10 or t[4:5] != "-":
        return None
    nanos, m = 0, _FRACTION.match(t)
    if m:
        t, nanos = m.group(1) + m.group(3), int(m.group(2).ljust(12, "0"))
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


def _same_json(a, b, as_row: bool = False) -> bool:
    """Parsed JSON values. as_row: the column is a ROW, so one a driver names ({"a": 1}) and one it doesn't
    ([1]) compare their field values in order, the names being evidence. Anywhere else an object and an array
    differ: a MAP or JSON object that lost its keys is a difference."""
    if as_row and isinstance(a, dict) and isinstance(b, list):
        return _same_json(list(a.values()), b, as_row)
    if as_row and isinstance(a, list) and isinstance(b, dict):
        return _same_json(a, list(b.values()), as_row)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same_json(x, y, as_row) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same_json(a[k], b[k], as_row) for k in a)
    return a == b


def _float32(d: Decimal) -> bytes:
    return struct.pack("f", float(d))


def same_value(a: Optional[str], b: Optional[str], as_double: bool = False, wall_clock: bool = False,
               as_real: bool = False, as_row: bool = False) -> bool:
    """Whether two rendered values mean the same thing. as_double: the reference's column is a FLOAT, so two
    printings of one double (Python 5e-324, Java 4.9E-324) are one value. Anywhere else numbers compare
    exactly, so a NUMBER a driver squeezed through a double (9007199254740993 -> ...992) stays different.
    wall_clock: the offset a driver applied to a timestamp counts, not only the instant. as_real: the
    reference's column is a REAL, so two printings of one 32-bit float are one value (3.4028235E38, and the
    same float widened to a double)."""
    if a is None or b is None:
        return a is None and b is None
    da, db = _decimal(a), _decimal(b)
    if da is not None and db is not None:
        if as_real:
            return _float32(da) == _float32(db)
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
        return _same_json(ja, jb, as_row)
    return a == b


# A driver's language can hold fewer fractional digits than Trino's 12: Go and Java nanoseconds, Python
# microseconds, JavaScript milliseconds. A value cut (never rounded) to one of those is the same value to that
# many digits, and the comparison says so in its note. Rounding moves the value, and a cut to whole seconds
# loses what the type is for: both stay differences.
PRECISIONS = (9, 6, 3)
# Only in Trino's TIME(p) and TIMESTAMP(p) columns, whose answer key is the server's own text (the client
# protocol's server-side text). Snowflake's answer key is its Python connector's reading, so a shorter value
# there is still a difference, as is a varchar that happens to look like a time.
CUT_TYPES = re.compile(r"^(time|timestamp)\(\d+\)( with time zone)?$")


def _cut(picos: int, digits: int) -> int:
    return picos - picos % 10 ** (12 - digits)


def cut_to(ref: Optional[str], got: Optional[str], wall_clock: bool = False) -> Optional[int]:
    """How many digits of ref's fraction got keeps, when got is ref cut to 9, 6 or 3 of them; else None."""
    if ref is None or got is None:
        return None
    ha, hb = _time_of_day(ref), _time_of_day(got)
    if ha is not None and hb is not None:
        return next((p for p in PRECISIONS if ha[:3] + (_cut(ha[3], p),) == hb), None)
    ta, tb = _instant(ref), _instant(got)
    if ta is not None and tb is not None:
        return next((p for p in PRECISIONS if _same_instant((ta[0], _cut(ta[1], p), ta[2]), tb, wall_clock)), None)
    return None


def _same_code(a, b) -> bool:
    """Error codes: drivers report Snowflake's 001003 as "001003", "1003" or 1003."""
    sa, sb = str(a if a is not None else "").strip(), str(b if b is not None else "").strip()
    if sa.isdigit() and sb.isdigit():
        return int(sa) == int(sb)
    return sa == sb


def _error_difference(ref: dict, got: dict, says: Optional[str] = None) -> Optional[str]:
    """An error's code when both sides expose one, otherwise its SQLSTATE when both do: ODBC reports
    SQLSTATE only, so a code it can't have is never the difference. says (a step's error_says): the server's
    own words for the error the scenario means, which every driver passes on. Without them, any error with
    nothing comparable reads the same: Starburst ODBC failing every statement on Trino 484 did."""
    message, says = str(got.get("message") or ""), str(says) if says is not None else None
    if says and says.lower() not in message.lower():
        return f"the error doesn't say {says!r}: {message[:120]}"
    rc, gc = str(ref.get("code") or "").strip(), str(got.get("code") or "").strip()
    if rc and gc:
        return None if _same_code(rc, gc) else f"error code {gc!r}, the reference's is {rc!r}"
    rs, gs = str(ref.get("sqlstate") or "").strip(), str(got.get("sqlstate") or "").strip()
    if rs and gs:
        return None if rs == gs else f"SQLSTATE {gs!r}, the reference's is {rs!r}"
    return None


def _rows_difference(ref_rows, got_rows, columns, types=None, wall_clock=False, cuts=None) -> Optional[str]:
    """The first difference, or None. cuts: a list that gets the digits of each value the driver cut to its
    language's precision (cut_to), which is not a difference."""
    ref_rows, got_rows = ref_rows or [], got_rows or []
    if len(ref_rows) != len(got_rows):
        return f"{len(got_rows)} rows, the reference has {len(ref_rows)}"
    for r, (ref_row, got_row) in enumerate(zip(ref_rows, got_rows), 1):
        if len(ref_row) != len(got_row):
            return f"row {r}: {len(got_row)} columns, the reference has {len(ref_row)}"
        for c, (x, y) in enumerate(zip(ref_row, got_row)):
            name_ = str(types[c]) if types and c < len(types) else ""
            # Trino names its 32-bit float "real". The Snowflake connector reports every FLOAT as "REAL", a double.
            as_real = name_ == "real"
            if not same_value(x, y, as_double=not as_real and name_.upper() in FLOAT_TYPES, wall_clock=wall_clock,
                              as_real=as_real, as_row="row(" in name_.lower()):
                digits = cut_to(x, y, wall_clock) if cuts is not None and CUT_TYPES.match(name_) else None
                if digits is not None:
                    cuts.append(digits)
                    continue
                name = columns[c] if columns and c < len(columns) else str(c + 1)
                return f"row {r}, column {name}: {x!r} vs {y!r}"
    return None


def compare_action(ref: dict, got: dict, rule: Optional[str] = None, sql: Optional[str] = None,
                   says: Optional[str] = None) -> dict:
    """{"equal", "difference", "rule"}: the ledger's shape for one compared output. rule "wall_clock" (a
    step's compare:) also compares the offset each timestamp carries. A row count is compared only for DML:
    for DDL and session statements drivers report 1, 0 or nothing, and none of those is the database's.
    says: the words the error must carry (_error_difference). A note says to how many digits values cut to
    the driver's precision are the same ("to 9 digits")."""
    def out(difference: Optional[str]) -> dict:
        return {"equal": difference is None, "difference": difference, "rule": rule}

    if got.get("status") != ref.get("status"):
        return out(f"status {got.get('status')!r}, the reference's is {ref.get('status')!r}")
    status = ref.get("status")
    if status == "error":
        return out(_error_difference(ref.get("error") or {}, got.get("error") or {}, says))
    if status == "cancelled":
        return out(_rows_difference(ref.get("after"), got.get("after"), None)
                   if ref.get("after") is not None and got.get("after") is not None
                   else (None if ref.get("after") == got.get("after") else "after the cancel: no result"))
    keys = ("rowcount", "succeeded", "distinct") if sql is None or _DML.match(sql) else ("succeeded", "distinct")
    for key in keys:
        if key == "rowcount" and got.get(key) is None:
            continue  # the driver doesn't report one: not reported is not a difference
        if ref.get(key) is not None and got.get(key) != ref.get(key):
            return out(f"{key} {got.get(key)!r}, the reference's is {ref.get(key)!r}")
    cuts: list = []
    result = out(_rows_difference(ref.get("rows"), got.get("rows"), ref.get("columns"), ref.get("types"),
                                  wall_clock=rule == "wall_clock", cuts=cuts))
    if result["equal"] and cuts:
        result["note"] = f"to {min(cuts)} digits"
    return result
