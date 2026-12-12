"""The Python-based clients render values by the protocol's rule."""
import os
import sys
from datetime import date, datetime, time, timezone
from decimal import Decimal

sys.path.insert(0, os.path.join(os.environ.get("JOURNEYS_ROOT", "/journeys"), "recipe", "clients", "python"))
from render import render  # noqa: E402

from journeys.client.compare import compare_action  # noqa: E402


def test_values_render_by_the_protocol_rule():
    assert render(Decimal("10.50")) == "10.50"
    assert render(float("inf")) == "inf"
    assert render(b"\xde\xad") == "dead"
    assert render(bytearray(b"\x01")) == "01"
    assert render(True) == "true" and render(False) == "false"
    assert render(datetime(2024, 3, 10, 2, 30, tzinfo=timezone.utc)) == "2024-03-10T02:30:00+00:00"
    assert render(datetime(2024, 3, 10, 2, 30)) == "2024-03-10T02:30:00"
    assert render(date(1, 1, 1)) == "0001-01-01"
    assert render(time(23, 59, 59, 5)) == "23:59:59.000005"
    assert render(None) is None
    assert render({"a": 1}) == '{"a": 1}' and render([1, 2]) == "[1, 2]"
    assert render(12345678901234567890123456789012345678) == "12345678901234567890123456789012345678"


def test_error_codes_compare_as_numbers_across_drivers():
    ref = {"id": "e", "status": "error", "error": {"code": "001003"}}
    assert compare_action(ref, {"id": "e", "status": "error", "error": {"code": "1003"}})["equal"]
    assert not compare_action(ref, {"id": "e", "status": "error", "error": {"code": "2003"}})["equal"]


def test_the_connectors_type_codes_become_the_type_names_the_comparison_reads():
    from render import type_name
    names = {0: "FIXED", 1: "REAL", 2: "TEXT"}  # the connector's FIELD_ID_TO_NAME, which the runner image has
    assert type_name(1, names) == "REAL" and type_name(0, names) == "FIXED"
    assert type_name("NUMBER") == "NUMBER"  # a driver that already gives a name keeps it
    assert type_name(1) == "1"  # no map: the code, never a guess
