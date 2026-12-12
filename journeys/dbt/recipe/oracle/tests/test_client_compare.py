"""Client results compare by meaning: exact numbers, instants, parsed JSON, error codes."""
import pytest

from journeys.client.compare import compare_action, same_value


@pytest.mark.parametrize("a,b,equal", [
    ("12345678901234567890123456789012345678", "12345678901234567890123456789012345678", True),
    ("12345678901234567890123456789012345678", "1.2345678901234568e+37", False),   # float precision loss
    ("10.50", "10.5", True), ("1E+2", "100", True),
    ("2024-03-10T02:30:00+00:00", "2024-03-09T21:30:00-05:00", True),           # same instant
    ("2024-03-10T02:30:00", "2024-03-10T02:30:00+00:00", False),                 # naive vs offset
    ("2024-03-10 02:30:00.123456", "2024-03-10T02:30:00.123456", True),
    ('{"a": 1, "b": [1, 2]}', '{"b":[1,2],"a":1}', True),                         # JSON text
    ("true", "true", True), ("deadbeef", "DEADBEEF", False), (None, None, True), (None, "", False),
])
def test_values_compare_by_meaning(a, b, equal):
    assert same_value(a, b) is equal


@pytest.mark.parametrize("a,b,equal", [
    ("inf", "+Inf", True), ("inf", "Infinity", True), ("-inf", "-Infinity", True),
    ("nan", "NaN", True), ("inf", "-inf", False), ("nan", "inf", False), ("inf", "1e308", False),
])
def test_infinity_and_nan_compare_by_meaning_across_languages(a, b, equal):
    assert same_value(a, b) is equal


def test_an_action_differs_when_a_value_differs_and_names_it():
    ref = {"id": "types", "status": "ok", "columns": ["N"], "rows": [["12345678901234567890123456789012345678"]]}
    got = {**ref, "rows": [["1.2345678901234568e+37"]]}
    out = compare_action(ref, got)
    assert out["equal"] is False and "row 1, column N" in out["difference"]


def test_errors_match_by_code_not_message():
    ref = {"id": "e", "status": "error", "error": {"code": "001003", "sqlstate": "42000", "message": "a"}}
    assert compare_action(ref, {**ref, "error": {"code": "001003", "sqlstate": "42000", "message": "b"}})["equal"]
    assert not compare_action(ref, {**ref, "error": {"code": "002003", "sqlstate": "42S02", "message": "a"}})["equal"]


def test_concurrency_compares_counts_and_results_not_sessions():
    ref = {"id": "c", "status": "ok", "succeeded": 8, "distinct": 1, "rows": [["1"]]}
    assert compare_action(ref, {**ref, "elapsed_ms": 9})["equal"]
    assert not compare_action(ref, {**ref, "succeeded": 7})["equal"]


def test_cancel_compares_status_and_the_follow_up():
    ref = {"id": "x", "status": "cancelled", "after": [["1"]]}
    assert compare_action(ref, dict(ref))["equal"]
    assert not compare_action(ref, {**ref, "status": "ok"})["equal"]
    assert not compare_action(ref, {**ref, "after": None})["equal"]
