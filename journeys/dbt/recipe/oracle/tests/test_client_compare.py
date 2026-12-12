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
])
def test_values_in_a_float_column_compare_as_doubles(a, b, equal):
    assert same_value(a, b, as_double=True) is equal


@pytest.mark.parametrize("a,b", [
    ("9007199254740993", "9007199254740992"),                      # 2^53 + 1: the first integer a double can't hold
    ("12345678901234567", "1.2345678901234568e+16"),
    ("99999999999999999", "1e+17"),
    ("99999999999999999999999999999999999999", "1e+38"),
    ("-9223372036854775808", "-9223372036854776000"),
    ("9.9999999999999999999999999999999999999", "10"),
    ("0.1", "0.10000000000000001"),                                # NUMBER: a double's printing is a different value
])
def test_values_outside_a_float_column_compare_exactly(a, b):
    assert same_value(a, b) is False


def test_an_action_compares_doubles_only_in_the_references_float_columns():
    ref = {"id": "f", "status": "ok", "columns": ["F", "N"], "types": ["REAL", "FIXED"], "rows": [["5e-324", "9007199254740993"]]}
    assert compare_action(ref, {**ref, "rows": [["4.9E-324", "9007199254740993"]]})["equal"]
    assert not compare_action(ref, {**ref, "rows": [["5e-324", "9007199254740992"]]})["equal"]


@pytest.mark.parametrize("a,b,equal", [
    ("9999-12-31T23:59:59.999999999", "9999-12-31T23:59:59.999999", False),   # nanoseconds count
    ("2024-03-10T02:30:00.1234567", "2024-03-10T02:30:00.123456700", True),
    ("2024-03-10T02:30:00.000000001+00:00", "2024-03-09T21:30:00.000000001-05:00", True),
    ("2024-03-10T02:30:00.000000001+00:00", "2024-03-09T21:30:00-05:00", False),
])
def test_timestamps_compare_to_the_nanosecond(a, b, equal):
    assert same_value(a, b) is equal


def test_a_wall_clock_action_compares_the_offset_a_driver_applied_not_only_the_instant():
    ref = {"id": "ltz", "status": "ok", "columns": ["T"], "rows": [["2024-07-01T08:00:00-04:00"]]}
    assert compare_action(ref, {**ref, "rows": [["2024-07-01T08:00:00-04:00"]]}, rule="wall_clock")["equal"]
    assert not compare_action(ref, {**ref, "rows": [["2024-07-01T12:00:00+00:00"]]}, rule="wall_clock")["equal"]
    assert compare_action(ref, {**ref, "rows": [["2024-07-01T12:00:00+00:00"]]})["equal"]  # same instant otherwise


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


def test_a_row_count_is_compared_only_for_dml():
    ref = {"id": "x", "status": "ok", "rowcount": 1}
    assert compare_action(ref, {**ref, "rowcount": None}, sql="CREATE TABLE T (I INT)")["equal"]
    assert compare_action(ref, {**ref, "rowcount": 0}, sql="ALTER SESSION SET TIMEZONE = 'UTC'")["equal"]
    assert not compare_action(ref, {**ref, "rowcount": 0}, sql="  insert into T values (1)")["equal"]
    assert not compare_action(ref, {**ref, "rowcount": 0}, sql="DELETE FROM T")["equal"]
