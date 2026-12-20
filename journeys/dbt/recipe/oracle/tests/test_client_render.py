"""The Python-based clients render values by the protocol's rule."""
import os
import sys

import pytest
from datetime import date, datetime, time, timezone
from decimal import Decimal

sys.path.insert(0, os.path.join(os.environ.get("JOURNEYS_ROOT", "/journeys"), "recipe", "clients", "python"))
from render import render, server_text  # noqa: E402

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


# -- Trino values (the Starburst drivers) --------------------------------------------------------------
class NamedRow(tuple):
    """What trino's Python client returns for a ROW: a tuple that knows its field names."""

    def __new__(cls, values, names):
        t = super().__new__(cls, values)
        t._names = names
        return t


def test_trino_nested_values_render_as_json_without_raising():
    import json
    assert json.loads(render([Decimal("1.50"), None, datetime(2024, 1, 1, 12)])) == ["1.50", None, "2024-01-01T12:00:00"]
    assert json.loads(render({"b": 2, "a": 1})) == {"a": 1, "b": 2}
    assert json.loads(render(NamedRow((1, "x"), ["a", "b"]))) == {"a": 1, "b": "x"}
    assert json.loads(render(NamedRow((None, None), ["a", "b"]))) == {"a": None, "b": None}
    assert json.loads(render((1, "x"))) == [1, "x"]


def test_trino_scalars_keep_what_the_driver_gave():
    import ipaddress
    import uuid
    assert render("2024-01-01 12:34:56.123456789012") == "2024-01-01 12:34:56.123456789012"  # a string keeps all 12 digits
    assert render(datetime(2024, 1, 1, 12, 34, 56, 123456)) == "2024-01-01T12:34:56.123456"  # Python's limit, no error
    assert render(uuid.UUID("a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11")) == "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"
    assert render(ipaddress.ip_address("2001:db8::1")) == "2001:db8::1"
    assert render(Decimal("99999999999999999999999999999999999999")) == "99999999999999999999999999999999999999"


def test_a_driver_that_cant_connect_writes_an_error_result_and_exits_0(tmp_path, monkeypatch):
    import json
    import client
    monkeypatch.setattr(client, "connect", lambda driver, raw=False: (_ for _ in ()).throw(RuntimeError("HY024 autocommit off")))
    monkeypatch.setattr(client, "driver_version", lambda driver: "starburst-odbc 3.2.6.286")
    actions, results = tmp_path / "a.json", tmp_path / "r.json"
    actions.write_text(json.dumps({"actions": [{"id": "connect", "action": "connect"}]}))
    assert client.main(["--driver", "odbc-starburst", str(actions), str(results)]) == 0
    got = json.loads(results.read_text())
    assert got["driver"] == "starburst-odbc 3.2.6.286"
    assert got["results"][0]["status"] == "error" and "HY024" in got["results"][0]["error"]["message"]


def test_the_trino_drivers_report_their_versions(monkeypatch):
    import client
    from importlib import metadata
    monkeypatch.setattr(metadata, "version", lambda pkg: {"trino": "0.341.0", "adbc-driver-manager": "1.13.0"}[pkg])
    monkeypatch.setenv("TRINO_ADBC_VERSION", "0.9.0")
    monkeypatch.setenv("STARBURST_ODBC_VERSION", "3.2.6.286")
    assert client.driver_version("trino") == "trino 0.341.0"
    assert client.driver_version("adbc-trino") == "adbc-driver-trino 0.9.0"
    assert client.driver_version("odbc-starburst") == "starburst-odbc 3.2.6.286"



# The reference build's raw values (the Trino Python client's legacy_primitive_types): the server's own text,
# normalized to the client protocol.
@pytest.mark.parametrize("value,ty,text", [
    ("3q2+7w==", "varbinary", "deadbeef"),
    ("2024-07-01 08:00:00.000 America/New_York", "timestamp(3) with time zone", "2024-07-01T08:00:00.000-04:00"),
    ("2024-07-01 12:00:00.000000000000 UTC", "timestamp(12) with time zone", "2024-07-01T12:00:00.000000000000+00:00"),
    ("23:59:59.999999999999", "time(12)", "23:59:59.999999999999"),
    ("99999999999999999999999999999999999999", "decimal(38,0)", "99999999999999999999999999999999999999"),
    ([1, "x"], "row(a integer, b varchar)", '[1, "x"]'),
    ({"k": 1}, "map(varchar, integer)", '{"k": 1}'),
    (True, "boolean", "true"),
])
def test_server_text_normalizes_raw_values(value, ty, text):
    assert server_text(value, ty) == text


def test_server_text_keeps_null():
    assert server_text(None, "varchar") is None


def test_server_text_fixed_offset():
    assert server_text("2024-07-01 08:00:00.000 +05:30", "timestamp(3) with time zone") == "2024-07-01T08:00:00.000+05:30"


def test_raw_mode_empty_result_renders_empty():
    assert compare_action({"status": "ok", "columns": ["c"], "rows": []},
                          {"status": "ok", "columns": ["c"], "rows": []})["equal"] is True


class _Conn:
    def __init__(self, transaction):
        self.transaction, self.rolled_back, self.closed, self.autocommit = transaction, False, False, True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def test_begin_and_rollback_go_through_the_driver(tmp_path, monkeypatch):
    """The Trino client opens a transaction by connecting without autocommit, and rolls it back with the
    driver's rollback: never SQL."""
    import json
    import client
    made = []
    monkeypatch.setattr(client, "connect", lambda driver, raw=False, transaction=False: made.append(_Conn(transaction)) or made[-1])
    monkeypatch.setattr(client, "driver_version", lambda driver: "trino 0.341.0")
    actions, results = tmp_path / "a.json", tmp_path / "r.json"
    actions.write_text(json.dumps({"actions": [{"id": "b", "action": "begin"}, {"id": "r", "action": "rollback"}]}))
    assert client.main(["--driver", "trino", str(actions), str(results)]) == 0
    assert [r["status"] for r in json.loads(results.read_text())["results"]] == ["ok", "ok"]
    assert [c.transaction for c in made] == [False, True, False]   # autocommit, the transaction, autocommit again
    assert made[1].rolled_back and made[0].closed and made[1].closed


def test_a_driver_without_transactions_reports_its_own_error(tmp_path, monkeypatch):
    import json
    import client

    class NoTx(_Conn):
        @property
        def autocommit(self):
            return True

        @autocommit.setter
        def autocommit(self, value):
            if value is False:
                raise RuntimeError("HY024 Starburst refuses autocommit off")

    monkeypatch.setattr(client, "connect", lambda driver, raw=False, transaction=False: NoTx(transaction))
    monkeypatch.setattr(client, "driver_version", lambda driver: "starburst-odbc 3.2.6.286")
    actions, results = tmp_path / "a.json", tmp_path / "r.json"
    actions.write_text(json.dumps({"actions": [{"id": "b", "action": "begin"}]}))
    assert client.main(["--driver", "odbc-starburst", str(actions), str(results)]) == 0
    got = json.loads(results.read_text())["results"][0]
    assert got["status"] == "error" and "HY024" in got["error"]["message"]


def test_each_result_is_written_as_it_finishes(tmp_path, monkeypatch):
    """A client that dies mid-run (a driver's segfault) leaves the results it had: judge keeps them."""
    import json
    import client
    monkeypatch.setattr(client, "connect", lambda driver, raw=False, transaction=False: _Conn(transaction))
    monkeypatch.setattr(client, "driver_version", lambda driver: "trino 0.341.0")
    calls = []

    def do(driver, conn, a):
        calls.append(a["id"])
        if a["id"] == "second":
            raise SystemExit(139)  # the process dies here, as a native crash would
        return {"id": a["id"], "status": "ok", "error": None}

    monkeypatch.setattr(client, "do", do)
    actions, results = tmp_path / "a.json", tmp_path / "r.json"
    actions.write_text(json.dumps({"actions": [{"id": "first", "action": "query"}, {"id": "second", "action": "query"}]}))
    with pytest.raises(SystemExit):
        client.main(["--driver", "trino", str(actions), str(results)])
    assert [r["id"] for r in json.loads(results.read_text())["results"]] == ["first"]
    assert oct(results.stat().st_mode & 0o777) == "0o644"   # the worker reads it as another user


def test_starburst_odbc_options_extend_the_connection_string(monkeypatch):
    """STARBURST_ODBC_OPTIONS appends driver options, for checking a setting such as UseNativeQuery by hand.
    Empty by default: the matrix runs the driver's defaults."""
    import sys
    import types
    import client
    seen = []
    monkeypatch.setitem(sys.modules, "pyodbc", types.SimpleNamespace(connect=lambda s, **kw: seen.append(s)))
    for k, v in {"TRINO_HOST": "h", "TRINO_PORT": "8080", "TRINO_USER": "u", "TRINO_CATALOG": "lake",
                 "TRINO_SCHEMA": "s"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("STARBURST_ODBC_OPTIONS", raising=False)
    client.connect_trino("odbc-starburst")
    monkeypatch.setenv("STARBURST_ODBC_OPTIONS", "UseNativeQuery=1")
    client.connect_trino("odbc-starburst")
    assert seen[0].endswith("Schema=s") and seen[1].endswith("Schema=s;UseNativeQuery=1")
