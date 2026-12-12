"""The Snowflake driver scenarios: valid client protocol, attributed, in the spec's order."""
import os

import yaml

from journeys.client.run import ACTIONS

PATH = os.path.join(os.environ.get("JOURNEYS_ROOT", "/journeys"), "recipe", "clients", "scenarios",
                    "snowflake-drivers.yml")
ORDER = ["connect", "count", "type-lattice", "vector", "binds", "errors", "large-result", "cancel", "concurrency",
         "transaction", "session-settings"]
LATTICE = ["number_38_0", "number_38_37", "number_10_2", "int", "float", "varchar", "char", "binary", "boolean",
           "date", "time_9", "time_3", "timestamp_ntz_9", "timestamp_ntz_0", "timestamp_ltz", "timestamp_tz",
           "variant", "object", "array", "geography", "geometry"]


def load():
    with open(PATH) as fh:
        return yaml.safe_load(fh)["scenarios"]


def test_every_scenario_is_valid_protocol_with_attribution():
    scenarios = load()
    assert [s["id"] for s in scenarios] == ORDER
    for s in scenarios:
        ids = [st["cmd"][2] for st in s["steps"]]
        assert len(ids) == len(set(ids)), s["id"]
        for st in s["steps"]:
            assert st["cmd"][0] == "client" and st["cmd"][1] in ACTIONS and len(st["cmd"]) == 3, st
            assert st.get("quote") and st.get("read") and st["source"].startswith("https://docs.snowflake.com/"), st
            if st["cmd"][1] in ("query", "execute", "cancel", "concurrent"):
                assert st.get("sql"), st


def test_the_type_lattice_has_one_action_per_type_each_ending_in_null():
    lattice = next(s for s in load() if s["id"] == "type-lattice")
    assert [st["cmd"][2] for st in lattice["steps"]] == LATTICE
    for st in lattice["steps"]:
        assert st["cmd"][1] == "query" and "ORDER BY I" in st["sql"] and "NULL" in st["sql"], st["cmd"]


def test_vector_is_its_own_row_so_a_driver_that_cant_read_it_can_be_the_reference():
    vector = next(s for s in load() if s["id"] == "vector")
    assert [st["cmd"][2] for st in vector["steps"]] == ["vector"]
    assert "VECTOR(FLOAT, 3)" in vector["steps"][0]["sql"] and "NULL" in vector["steps"][0]["sql"]


def test_the_number_lattice_holds_the_values_drivers_lose():
    lattice = {st["cmd"][2]: st["sql"] for st in next(s for s in load() if s["id"] == "type-lattice")["steps"]}
    assert "99999999999999999999999999999999999999" in lattice["number_38_0"]
    assert "9007199254740993" in lattice["number_38_0"]  # 2^53 + 1: the first integer a double can't hold
    assert "'nan'" in lattice["float"] and "'inf'" in lattice["float"]
    assert "'2.718281828459045'" in lattice["float"] and "'0.30000000000000004'" in lattice["float"]  # 16-17 digits
    assert "-05:00" in lattice["timestamp_tz"] and "1969-12-31" in lattice["timestamp_ntz_9"]


def test_only_the_errors_scenario_expects_errors_and_only_the_session_zone_compares_wall_clocks():
    rules = {(s["id"], st["cmd"][2]): (st.get("expect"), st.get("compare")) for s in load() for st in s["steps"]}
    expected = {k for k, (e, _) in rules.items() if e is not None}
    assert expected == {("errors", "syntax"), ("errors", "missing-table"), ("errors", "division-by-zero")}
    assert {e for e, _ in rules.values()} <= {None, "error"}
    assert {k for k, (_, c) in rules.items() if c is not None} == {("session-settings", "ltz")}
    assert rules[("session-settings", "ltz")][1] == "wall_clock"
