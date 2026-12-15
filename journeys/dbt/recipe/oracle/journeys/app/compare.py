"""What a part observed, compared with the project's expected result for it."""
import json
from typing import Any, Optional

MISSING = object()


def _show(v: Any) -> str:
    return "missing" if v is MISSING else json.dumps(v, sort_keys=True)[:200]


def _first_difference(got: Any, want: Any, path: str) -> Optional[str]:
    if isinstance(want, dict) and isinstance(got, dict):
        for k in sorted(set(want) | set(got)):
            d = _first_difference(got.get(k, MISSING), want.get(k, MISSING), f"{path}.{k}" if path else k)
            if d:
                return d
        return None
    if isinstance(want, list) and isinstance(got, list):
        for i in range(max(len(want), len(got))):
            d = _first_difference(got[i] if i < len(got) else MISSING, want[i] if i < len(want) else MISSING,
                                  f"{path}[{i}]")
            if d:
                return d
        return None
    if got == want and type(got) is type(want):
        return None
    return f"{path or 'the result'}: got {_show(got)}, expected {_show(want)}"


def compare_observed(got: Any, want: Any) -> dict:
    """{"equal", "difference", "rule"}: the difference names the first path that differs and both values.
    got is None when the step wrote no result."""
    if got is None:
        return {"equal": False, "difference": "no result written", "rule": None}
    d = _first_difference(got, want, "")
    return {"equal": d is None, "difference": d, "rule": None}
