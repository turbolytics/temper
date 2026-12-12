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


@pytest.mark.parametrize("a,b,equal", [
    ("5e-324", "4.9E-324", True),                                  # the smallest double, printed by Python and Java
    ("1.7976931348623157e+308", "1.7976931348623157E308", True),
    ("0.1", "0.10000000000000001", True),                          # one double, two printings
    ("99999999999999999999999999999999999999", "1e+38", False),    # 38 digits: exact, so precision loss shows
    ("-9223372036854775808", "-9223372036854776000", False),       # 19 digits: exact
    ("9.9999999999999999999999999999999999999", "10", False),
    ("10.50", "10.51", False),
])
def test_values_that_fit_a_double_compare_as_doubles_longer_ones_exactly(a, b, equal):
    assert same_value(a, b) is equal


@pytest.mark.parametrize("a,b,equal", [
    ("12:34:56.789000", "12:34:56.789", True),
    ("00:00:00", "00:00:00.000000000", True),
    ("23:59:59.999999", "23:59:59", False),                # a driver that drops the fraction
    ("23:59:59.999999", "23:59:59.999999999", False),      # nanoseconds the reference can't hold: still a difference
])
def test_times_of_day_compare_by_value(a, b, equal):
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
