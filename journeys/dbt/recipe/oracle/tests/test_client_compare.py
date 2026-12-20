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


# The Starburst triage (docs/superpowers/specs/2026-12-20-starburst-triage-design.md): rules that fit what
# each driver exposes, and the server's own text forms.

@pytest.mark.parametrize("ref,got,equal", [
    ({"code": "1", "sqlstate": "42000"}, {"code": "", "sqlstate": "42000"}, True),    # ODBC: no Trino code
    ({"code": "1", "sqlstate": "42000"}, {"code": "", "sqlstate": "22012"}, False),   # SQLSTATE differs
    ({"code": "1", "sqlstate": ""}, {"code": "", "sqlstate": ""}, True),              # nothing to compare
    ({"code": "1", "sqlstate": ""}, {"code": "46", "sqlstate": ""}, False),           # both codes, unequal
])
def test_error_codes_compare_only_what_both_sides_expose(ref, got, equal):
    out = compare_action({"status": "error", "error": ref}, {"status": "error", "error": got})
    assert out["equal"] is equal


def test_an_unreported_rowcount_is_not_a_difference():
    ref, got = {"status": "ok", "rowcount": 1000}, {"status": "ok", "rowcount": None}
    assert compare_action(ref, got, sql="INSERT INTO t SELECT 1")["equal"] is True


def test_rowcount_zero_still_differs():
    ref, got = {"status": "ok", "rowcount": 1000}, {"status": "ok", "rowcount": 0}
    assert compare_action(ref, got, sql="INSERT INTO t SELECT 1")["equal"] is False


@pytest.mark.parametrize("a,b,equal", [
    ("23:59:59.999999999999", "23:59:59.999999999", False),   # 12 digits against 9
    ("12:34:56.1234567890", "12:34:56.123456789", True),      # a trailing zero
    ("2024-03-10 02:30:00.123456789012", "2024-03-10T02:30:00.123456789012", True),
])
def test_rows_fractions_and_names(a, b, equal):
    assert same_value(a, b) is equal


def test_real_compares_as_a_32_bit_float():
    assert same_value("3.4028235E38", "3.4028234663852886e+38", as_real=True) is True
    assert same_value("3.4028235E38", "3.4028234663852886e+38", as_double=True) is False


def test_only_trinos_real_compares_as_32_bits():
    """Trino names its 32-bit float "real". The Snowflake connector reports every FLOAT as "REAL": a double,
    whose precision loss must still show."""
    ref = {"status": "ok", "columns": ["v"], "rows": [["3.4028235E38"]]}
    got = {"status": "ok", "columns": ["v"], "rows": [["3.4028234663852886e+38"]]}
    assert compare_action({**ref, "types": ["real"]}, got)["equal"] is True
    assert compare_action({**ref, "types": ["REAL"]}, got)["equal"] is False



@pytest.mark.parametrize("a,b,equal", [
    ('[1, "x"]', '{"a": 1, "b": "x"}', True),     # a ROW with and without field names
    ('[1, "x"]', '{"a": 1, "b": "y"}', False),
])
def test_a_row_compares_its_values_in_order(a, b, equal):
    assert same_value(a, b, as_row=True) is equal


@pytest.mark.parametrize("a,b", [('{"a": 1}', '[1]'), ('{"k": [1, 2]}', '[[1, 2]]'), ('{"b": 2, "a": 1}', '[2, 1]')])
def test_only_a_row_matches_an_object_with_an_array(a, b):
    """A MAP or JSON object that lost its keys is a difference: name-blind matching is for ROW columns only."""
    assert same_value(a, b) is False
    ref = {"status": "ok", "columns": ["v"], "rows": [[a]]}
    got = {"status": "ok", "columns": ["v"], "rows": [[b]]}
    assert compare_action({**ref, "types": ["json"]}, got)["equal"] is False
    assert compare_action({**ref, "types": ["map(varchar, integer)"]}, got)["equal"] is False
    assert compare_action({**ref, "types": ["row(a integer)"]}, got)["equal"] is True
    assert compare_action({**ref, "types": ["array(row(a integer))"]}, got)["equal"] is True
