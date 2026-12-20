"""The client protocol's value rendering, shared by the Python-based clients.

SQL NULL is None (JSON null); bytes are lowercase hex; booleans are "true"/"false";
dates, times and timestamps are ISO 8601, with the offset when the value has one;
dicts, lists and tuples (a driver's VARIANT, OBJECT or ARRAY, Trino's MAP, ARRAY or ROW) are JSON
text, a ROW whose driver names its fields as an object; values nested in them render by the same rule;
every other value is str() of exactly what the driver returned.
"""
import base64
import json
import re
from datetime import date, datetime, time, timezone
from typing import Optional
from zoneinfo import ZoneInfo


def _plain(value):
    """A nested value as JSON can hold it: containers kept, every leaf rendered by the protocol's rule."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, tuple) and getattr(value, "_names", None):  # trino's ROW: a tuple with field names
        return {name: _plain(v) for name, v in zip(value._names, value)}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return render(value)


def render(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(_plain(value))
    return str(value)


def type_name(code, names=None) -> str:
    """The column's type name. The Python connector's description gives an integer type code (1 is REAL),
    named by its FIELD_ID_TO_NAME (passed as names); the comparison reads names, e.g. to compare a FLOAT
    column's values as doubles."""
    if names and isinstance(code, int) and not isinstance(code, bool):
        return names.get(code, str(code))
    return str(code)


# A zoned timestamp as Trino sends it: "2024-07-01 08:00:00.000 America/New_York", or with "+05:30".
_ZONED = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})(\.\d+)? (\S+)$")
_OFFSET = re.compile(r"^[+-]\d{2}:\d{2}$")


def _offset_of(day: str, clock: str, zone: str) -> str:
    """The ISO offset a zone had at that wall-clock time: "-04:00", "+05:30"."""
    if _OFFSET.match(zone):
        return zone
    tz = timezone.utc if zone in ("UTC", "Z") else ZoneInfo(zone)
    seconds = int(datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=tz).utcoffset().total_seconds())
    sign, seconds = ("+" if seconds >= 0 else "-"), abs(seconds)
    return f"{sign}{seconds // 3600:02d}:{seconds % 3600 // 60:02d}"


def server_text(value, trino_type: str) -> Optional[str]:
    """A value as the Trino server sent it (the Python client's raw mode, legacy_primitive_types), in the
    protocol's form: varbinary arrives as base64 and becomes lowercase hex, a zoned timestamp's zone name
    becomes its offset (its fraction kept digit for digit), ROW, ARRAY and MAP become JSON text. Every other
    value is the server's own text. The reference build reads values this way: no driver's conversion is
    the answer key."""
    if value is None:
        return None
    ty = (trino_type or "").lower()
    if ty == "varbinary" and isinstance(value, str):
        return base64.b64decode(value).hex()
    if ty.startswith("timestamp") and ty.endswith("with time zone") and isinstance(value, str):
        m = _ZONED.match(value)
        if m:
            day, clock, frac, zone = m.groups()
            return f"{day}T{clock}{frac or ''}{_offset_of(day, clock, zone)}"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(_plain(value))
    return str(value)

