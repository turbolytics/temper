"""The Starburst driver scenarios: valid client protocol, attributed, in the spec's order, and the
drivers and warehouse limits tp import clients reads."""
import os

import yaml

from journeys.client.run import ACTIONS

PATH = os.path.join(os.environ.get("JOURNEYS_ROOT", "/journeys"), "recipe", "clients", "scenarios",
                    "starburst-drivers.yml")
# Prefixed: scenario slugs are public on the platform, and the Snowflake driver file uses the plain names.
ORDER = ["trino-" + s for s in ("connect", "count", "type-lattice", "timestamp-precision", "binds", "errors",
                                "large-result", "cancel", "concurrency", "transaction", "session-settings",
                                "federated-types")]
DRIVERS = {"trino-python": ("0.341.0", "/clients/bin/trino-python"),
           "trino-jdbc": ("484", "/clients/bin/trino-jdbc"),
           "trino-go": ("v1.6.0", "/clients/bin/trino-go"),
           "trino-node": ("0.2.9", "/clients/bin/trino-node"),
           "trino-adbc": ("0.9.0", "/clients/bin/trino-adbc"),
           "starburst-odbc": ("3.2.6.286", "/clients/bin/starburst-odbc")}


def load():
    with open(PATH) as fh:
        return yaml.safe_load(fh)


def test_starburst_scenarios_load_and_attribute_every_step():
    scenarios = load()["scenarios"]
    assert [s["id"] for s in scenarios] == ORDER
    for s in scenarios:
        ids = [st["cmd"][2] for st in s["steps"]]
        assert len(ids) == len(set(ids)), s["id"]
        for st in s["steps"]:
            assert st["cmd"][0] == "client" and st["cmd"][1] in ACTIONS and len(st["cmd"]) == 3, st
            assert st.get("quote") and st.get("read"), st
            assert st["source"].startswith(("https://trino.io/", "https://docs.starburst.io/")), st
            if st["cmd"][1] in ("query", "execute", "cancel", "concurrent"):
                assert st.get("sql"), st


def test_only_federated_types_is_limited_to_a_warehouse():
    limited = {s["id"]: s["warehouse"] for s in load()["scenarios"] if "warehouse" in s}
    assert limited == {"trino-federated-types": "trino-federated"}


def test_every_driver_maps_its_version_to_its_client():
    drivers = {d["slug"]: (d["version"], d["bin"][d["version"]]) for d in load()["drivers"]}
    assert drivers == DRIVERS
    assert all(d.get("name") for d in load()["drivers"])


def test_the_timestamp_lattice_covers_every_precision_the_drivers_disagree_on():
    rows = {s["id"]: {st["cmd"][2]: st.get("sql") for st in s["steps"]} for s in load()["scenarios"]}
    lattice = rows["trino-type-lattice"]
    for p in (0, 3, 6):
        assert f"timestamp({p})" in lattice[f"timestamp_{p}"], p
    # Finer than microseconds is its own row: Python's datetime can't hold 9999-12-31 at p >= 9 and ADBC's
    # Arrow nanoseconds can't either, so in the type lattice the reference (Python) would stop mid-row.
    assert set(rows["trino-timestamp-precision"]) == {"timestamp_9", "timestamp_12"}
    for p in (9, 12):
        assert f"timestamp({p})" in rows["trino-timestamp-precision"][f"timestamp_{p}"] and "9999-12-31" in rows["trino-timestamp-precision"][f"timestamp_{p}"]
    assert "99999999999999999999999999999999999999" in lattice["decimal_38_0"]
    assert "9007199254740993" in lattice["bigint"]  # 2^53 + 1: the first integer a double can't hold
    for st in lattice.values():
        assert "ORDER BY i" in st and "NULL" in st, st


def test_only_the_errors_and_the_refused_write_expect_errors_and_only_the_session_zone_compares_wall_clocks():
    rules = {(s["id"], st["cmd"][2]): (st.get("expect"), st.get("compare"))
             for s in load()["scenarios"] for st in s["steps"]}
    assert {k for k, (e, _) in rules.items() if e is not None} == {
        ("trino-errors", "syntax"), ("trino-errors", "missing-table"), ("trino-errors", "division-by-zero"),
        ("trino-transaction", "insert")}  # a write inside a transaction is refused (the Starburst triage)
    assert {k for k, (_, c) in rules.items() if c is not None} == {("trino-session-settings", "zoned")}


def test_every_expected_error_says_what_the_server_means():
    """The server's own words, which every driver passes on (Starburst run 6): the bad token echoed back, not
    just "mismatched input", since ODBC's JSON envelope on Trino fails with "mismatched input '{'"."""
    says = {(s["id"], st["cmd"][2]): st.get("error_says") for s in load()["scenarios"] for st in s["steps"]
            if st.get("expect") == "error"}
    assert says == {("trino-errors", "syntax"): "mismatched input 'SELEC'",
                    ("trino-errors", "missing-table"): "does not exist",
                    ("trino-errors", "division-by-zero"): "Division by zero",
                    ("trino-transaction", "insert"): "only supports writes using autocommit"}


def test_no_starburst_scenario_shares_a_slug_with_the_snowflake_drivers():
    with open(PATH.replace("starburst-drivers.yml", "snowflake-drivers.yml")) as fh:
        snowflake = {s["id"] for s in yaml.safe_load(fh)["scenarios"]}
    assert not snowflake & {s["id"] for s in load()["scenarios"]}


def test_the_transaction_scenario_uses_the_drivers_transactions():
    """A write inside a transaction is refused, the same way by every driver (the Starburst triage): the
    transaction opens through each driver's own API, never as START TRANSACTION sent as SQL."""
    sc = next(s for s in load()["scenarios"] if s["id"] == "trino-transaction")
    steps = sc["steps"]
    assert [s["cmd"][1] for s in steps] == ["execute", "begin", "execute", "rollback", "query"]
    assert steps[2].get("expect") == "error"
    assert not any("START TRANSACTION" in (s.get("sql") or "").upper() for s in steps)
