"""The client protocol's value rendering, shared by the Python-based clients.

SQL NULL is None (JSON null); bytes are lowercase hex; booleans are "true"/"false";
dates, times and timestamps are ISO 8601, with the offset when the value has one;
dicts and lists (a driver's VARIANT, OBJECT or ARRAY) are JSON text; every other
value is str() of exactly what the driver returned.
"""
import json
from datetime import date, datetime, time
from typing import Optional


def render(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)


def type_name(code, names=None) -> str:
    """The column's type name. The Python connector's description gives an integer type code (1 is REAL),
    named by its FIELD_ID_TO_NAME (passed as names); the comparison reads names, e.g. to compare a FLOAT
    column's values as doubles."""
    if names and isinstance(code, int) and not isinstance(code, bool):
        return names.get(code, str(code))
    return str(code)
