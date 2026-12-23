"""The client path: a scenario's actions through one client program, compared with the reference."""
import gzip
import json
import os
import stat
import sys

import pytest

from journeys import cli_cell, cli_reference, runner_io
from journeys.client import run as client_run
from journeys.run import read_ledger

SF = {"adapter": "dbt-snowflake",
      "connect": {"via": "hosted", "user": "TEMPER_SVC", "role": "TEMPER_ROLE", "warehouse": "TEMPER_WH"},
      "fresh": {"new_database": True}}
BIN = {"bin": {"5.4.0": "/clients/bin/python-connector", "4": "/clients/bin/jdbc"}}


def step(action, id_, **kw):
    return {"phase": "run", "cmd": ["client", action, id_], "quote": "q", "source": "https://docs.snowflake.com/x",
            "read": "2026-12-12", **kw}


def binding(role, component, version="", connect=None, secret_env=None, host_env=""):
    return {"role": role, "component": component, "track": "t", "version": version, "image": "", "kind": "k",
            "image_repository": "", "connect": connect or {}, "secret_env": secret_env or [], "host_env": host_env}


def spec_for(client_path, version="5.4.0", steps=None):
    return {"scenario": "types", "target": "snowflake", "variant": "python", "reference": False, "settings": {},
            "k": 1, "implementation": {"slug": "drivers", "runner": "client", "revision": 1, "fingerprint": "f",
                                       "source": "https://docs.snowflake.com/x", "source_commit": "", "project": "",
                                       "steps": steps or [step("connect", "c"),
                                                          step("query", "q", sql="SELECT 1 AS N")]},
            "bindings": [binding("driver", "python", version, {"bin": {version: client_path}}),
                         binding("warehouse", "snowflake", "", SF, ["SNOWFLAKE_PASSWORD"], "SNOWFLAKE_ACCOUNT")]}


@pytest.fixture
def snowflake(monkeypatch):
    """A fake Snowflake connection that records statements, and credentials in the environment."""
    sql = []

    class Conn:
        def cursor(self):
            return self

        def execute(self, q, *a):
            sql.append(q)
            return self

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(runner_io, "_sf_conn", lambda cp, database=None: Conn())
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "acme-x1")
    monkeypatch.setenv("SNOWFLAKE_PASSWORD", "tok-secret")
    return sql


def fake_client(tmp_path, results=None, exit_code=0, stderr=""):
    """A client program that writes the given results (or none) and exits with exit_code."""
    path = tmp_path / "client.py"
    body = (f"import json, sys\nsys.stderr.write({stderr!r})\n"
            + (f"json.dump({json.dumps(results)}, open(sys.argv[2], 'w'))\n" if results is not None else "")
            + f"sys.exit({exit_code})\n")
    path.write_text(f"#!{sys.executable}\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


OK = {"driver": "fake 1.0", "results": [
    {"id": "c", "status": "ok", "elapsed_ms": 5, "rows": [["10.44.101"]]},
    {"id": "q", "status": "ok", "elapsed_ms": 7, "columns": ["N"], "types": ["NUMBER"], "rows": [["1"]]}]}


def test_steps_become_protocol_actions():
    spec = spec_for("/x", steps=[step("connect", "c"), step("query", "q", sql="SELECT 1", params=["a"]),
                                 step("cancel", "x", sql="SELECT SYSTEM$WAIT(30)", cancel_after_s=2),
                                 step("concurrent", "p", sql="SELECT 1", n=8)])
    base = {"sql": None, "params": None, "cancel_after_s": None, "n": None, "as_text": False}
    assert client_run.actions_from(spec) == [
        {**base, "id": "c", "action": "connect"},
        {**base, "id": "q", "action": "query", "sql": "SELECT 1", "params": ["a"]},
        {**base, "id": "x", "action": "cancel", "sql": "SELECT SYSTEM$WAIT(30)", "cancel_after_s": 2},
        {**base, "id": "p", "action": "concurrent", "sql": "SELECT 1", "n": 8}]


def test_the_runner_keeps_a_steps_compare_rule_and_expected_error_out_of_the_actions():
    spec = spec_for("/x", steps=[step("query", "q", sql="SELECT 1", compare="wall_clock"),
                                 step("query", "e", sql="SELECT 1/0", expect="error", error_says="Division by zero")])
    assert [set(a) for a in client_run.actions_from(spec)] == [{"id", "action", "sql", "params", "cancel_after_s", "n", "as_text"}] * 2
    assert client_run.step_rules(spec) == {"q": {"compare": "wall_clock", "expect": None, "says": None},
                                           "e": {"compare": None, "expect": "error", "says": "Division by zero"}}


def test_a_steps_compare_rule_reaches_the_comparison(tmp_path, snowflake):
    ref = {"driver": "ref", "results": [{"id": "q", "status": "ok", "columns": ["T"], "rows": [["2024-07-01T08:00:00-04:00"]]}]}
    got = {"driver": "d", "results": [{"id": "q", "status": "ok", "columns": ["T"], "rows": [["2024-07-01T12:00:00+00:00"]]}]}
    spec = spec_for(fake_client(tmp_path, got), steps=[step("query", "q", sql="SELECT 1", compare="wall_clock")])
    run = client_run.client_cell(spec, str(tmp_path / "out"), ref_of(ref)).runs[0]
    assert run.outputs["q"]["equal"] is False and run.outputs["q"]["rule"] == "wall_clock"


def test_a_ddl_row_count_never_makes_a_cell_different(tmp_path, snowflake):
    ref = {"driver": "ref", "results": [{"id": "t", "status": "ok", "rowcount": 1}]}
    got = {"driver": "d", "results": [{"id": "t", "status": "ok"}]}  # no row count, as Node reports DDL
    spec = spec_for(fake_client(tmp_path, got), steps=[step("execute", "t", sql="CREATE TABLE T (I INT)")])
    assert client_run.client_cell(spec, str(tmp_path / "out"), ref_of(ref)).runs[0].outputs["t"]["equal"]


def test_a_reference_whose_step_fails_unexpectedly_is_stopped_not_completed(tmp_path, snowflake):
    denied = {"driver": "ref", "results": [
        {"id": "c", "status": "error", "error": {"code": "000606", "message": "No active warehouse"}},
        {"id": "e", "status": "error", "error": {"code": "100051", "message": "Division by zero"}}]}
    spec = spec_for(fake_client(tmp_path, denied), steps=[step("connect", "c"), step("query", "e", sql="SELECT 1/0", expect="error")])
    saved = client_run.client_reference(spec, str(tmp_path / "ref"))
    assert saved["ending"].startswith("stopped at step 1") and "No active warehouse" in saved["ending"]
    expected = {"driver": "ref", "results": [denied["results"][1]]}
    spec = spec_for(fake_client(tmp_path, expected), steps=[step("query", "e", sql="SELECT 1/0", expect="error")])
    assert client_run.client_reference(spec, str(tmp_path / "ref2"))["ending"] == "completed"


def test_a_steps_error_text_reaches_the_comparison(tmp_path, snowflake):
    ref = {"driver": "ref", "results": [{"id": "e", "status": "error", "error": {"code": "8", "message": "Division by zero"}}]}
    got = {"driver": "d", "results": [{"id": "e", "status": "error",
                                       "error": {"code": "", "sqlstate": "42000", "message": "mismatched input '{'"}}]}
    steps = [step("query", "e", sql="SELECT 1/0", expect="error", error_says="Division by zero")]
    run = client_run.client_cell(spec_for(fake_client(tmp_path, got), steps=steps), str(tmp_path / "out"), ref_of(ref)).runs[0]
    assert run.outputs["e"]["equal"] is False and "Division by zero" in run.outputs["e"]["difference"]


def test_a_reference_whose_error_isnt_the_one_the_step_means_is_stopped(tmp_path, snowflake):
    wrong = {"driver": "ref", "results": [{"id": "e", "status": "error", "error": {"message": "Access denied"}}]}
    steps = [step("query", "e", sql="SELECT 1/0", expect="error", error_says="Division by zero")]
    saved = client_run.client_reference(spec_for(fake_client(tmp_path, wrong), steps=steps), str(tmp_path / "ref"))
    assert saved["ending"].startswith("stopped at step 1") and "Division by zero" in saved["ending"]


def test_a_reference_reads_error_says_that_isnt_text(tmp_path, snowflake):
    ok = {"driver": "ref", "results": [{"id": "e", "status": "error", "error": {"message": "error 1003"}}]}
    steps = [step("query", "e", sql="SELEC 1", expect="error", error_says=1003)]
    assert client_run.client_reference(spec_for(fake_client(tmp_path, ok), steps=steps), str(tmp_path / "ref"))["ending"] == "completed"


def test_a_failure_outside_the_client_is_a_redacted_crash_not_a_traceback(tmp_path, snowflake, monkeypatch):
    def boom(cp, database=None):
        raise RuntimeError("could not reach https://acme-x1.snowflakecomputing.com")
    monkeypatch.setattr(runner_io, "_sf_conn", boom)
    out = tmp_path / "out"
    assert client_run.main_cell(spec_for(fake_client(tmp_path, OK)), str(out), ref_of(OK)) == 0
    run = read_ledger(str(out / "ledger.jsonl")).runs[0]
    assert run.crash_count == 1 and run.ending.startswith("crashed:")
    assert "acme-x1" not in open(out / "ledger.jsonl").read().lower()
    saved = client_run.client_reference(spec_for(fake_client(tmp_path, OK)), str(tmp_path / "ref"))
    assert saved["ending"].startswith("stopped") and "acme-x1" not in json.dumps(saved).lower()


def test_a_failed_drop_keeps_the_runs_results(tmp_path, snowflake, monkeypatch):
    real = runner_io._sf_conn

    class Failing:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self):
            return self

        def execute(self, q, *a):
            raise RuntimeError("drop failed")

    monkeypatch.setattr(runner_io, "_sf_conn", lambda cp, database=None: real(cp) if not snowflake else Failing())
    run = client_run.client_cell(spec_for(fake_client(tmp_path, OK)), str(tmp_path / "out"), ref_of(OK)).runs[0]
    assert run.ending == "completed" and all(v["equal"] for v in run.outputs.values())


def test_a_driver_version_picks_its_client():
    def bindings(version):
        return [binding("driver", "d", version, BIN), binding("warehouse", "snowflake", "", SF)]
    assert client_run.client_for(bindings("5.4.0"))[0] == "/clients/bin/python-connector"
    assert client_run.client_for(bindings("4.4.2"))[0] == "/clients/bin/jdbc"
    with pytest.raises(ValueError):
        client_run.client_for(bindings("9"))


def ref_of(results):
    return {"ending": "completed", "tables": {r["id"]: r for r in results["results"]}}


def test_a_cell_matching_the_reference_completes_with_equal_outputs(tmp_path, snowflake):
    cell = client_run.client_cell(spec_for(fake_client(tmp_path, OK)), str(tmp_path / "out"), ref_of(OK))
    run = cell.runs[0]
    assert run.ending == "completed"
    assert {k: v["equal"] for k, v in run.outputs.items()} == {"c": True, "q": True}
    assert cell.dbt_version == "fake 1.0"  # the ledger records which driver ran


def test_a_value_that_differs_makes_the_cell_different(tmp_path, snowflake):
    got = json.loads(json.dumps(OK))
    got["results"][1]["rows"] = [["1.0000000001"]]
    run = client_run.client_cell(spec_for(fake_client(tmp_path, got)), str(tmp_path / "out"), ref_of(OK)).runs[0]
    assert run.ending == "completed"
    assert run.outputs["q"]["equal"] is False and "column N" in run.outputs["q"]["difference"]


def test_an_action_that_fails_where_the_reference_passed_stops_the_cell(tmp_path, snowflake):
    got = json.loads(json.dumps(OK))
    got["results"][1] = {"id": "q", "status": "error", "error": {"code": "001003", "sqlstate": "42000",
                                                                 "message": "syntax error"}}
    run = client_run.client_cell(spec_for(fake_client(tmp_path, got)), str(tmp_path / "out"), ref_of(OK)).runs[0]
    assert run.ending.startswith("stopped at step 2")


def test_a_client_that_crashes_is_a_crash_with_its_stderr(tmp_path, snowflake):
    run = client_run.client_cell(spec_for(fake_client(tmp_path, None, 3, "segfault in driver")),
                                 str(tmp_path / "out"), ref_of(OK)).runs[0]
    assert run.crash_count == 1 and run.ending != "completed"
    assert "segfault in driver" in json.dumps(run.evidence)


def test_results_and_logs_never_carry_the_account_or_token(tmp_path, snowflake):
    got = json.loads(json.dumps(OK))
    got["results"][1] = {"id": "q", "status": "error",
                         "error": {"code": "390100", "sqlstate": "08001",
                                   "message": "login to https://ACME-X1.snowflakecomputing.com with tok-secret failed"}}
    out = tmp_path / "out"
    client_run.main_cell(spec_for(fake_client(tmp_path, got, 0, "ACME-X1 tok-secret")), str(out), ref_of(OK))
    for root, _, files in os.walk(out):
        for f in files:
            text = open(os.path.join(root, f)).read().lower()
            assert "acme-x1" not in text and "tok-secret" not in text, f


def test_the_run_database_is_dropped_when_the_client_fails(tmp_path, snowflake):
    client_run.client_cell(spec_for(fake_client(tmp_path, None, 3)), str(tmp_path / "out"), ref_of(OK))
    assert len(snowflake) == 2
    assert snowflake[0].startswith('CREATE DATABASE "J_') and snowflake[1].startswith('DROP DATABASE IF EXISTS "J_')
    assert snowflake[0].split('"')[1] == snowflake[1].split('"')[1]


def test_oracle_cell_and_reference_dispatch_on_the_runner(tmp_path, snowflake):
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(spec_for(fake_client(tmp_path, OK))))
    assert cli_reference.main(["--spec", str(spec_path), "--out", str(tmp_path / "ref")]) == 0
    with gzip.open(tmp_path / "ref" / "reference.json.gz", "rt") as fh:
        saved = json.load(fh)
    assert saved["ending"] == "completed" and set(saved["tables"]) == {"c", "q"}
    assert cli_cell.main(["--spec", str(spec_path), "--out", str(tmp_path / "cell"),
                          "--reference-snapshot", str(tmp_path / "ref" / "reference.json.gz")]) == 0
    cell = read_ledger(str(tmp_path / "cell" / "ledger.jsonl"))
    assert cell.runs[0].ending == "completed" and all(v["equal"] for v in cell.runs[0].outputs.values())


# -- Trino: each run in its own schema of the lake catalog --------------------------------------------
TRINO = {"adapter": "dbt-trino",
         "connect": {"via": "compose", "service": "starburst-local", "port": 8080, "user": "temper",
                     "catalog": "lake"},
         "fresh": {"new_schema": True}}


def trino_subject(service="starburst-local"):
    from journeys.subjects import Subject
    return Subject(id="starburst-enterprise", adapter="dbt-trino", label="SEP",
                   connect={**TRINO["connect"], "service": service}, fresh={"new_schema": True})


@pytest.fixture
def fake_trino(monkeypatch):
    """A fake Trino connection that records statements; fail_on(word) makes statements containing it raise."""
    class Recorder:
        executed, failing = [], []

        def fail_on(self, word):
            self.failing.append(word)

    rec = Recorder()
    rec.executed, rec.failing = [], []

    class Cursor:
        def execute(self, q, *a):
            rec.executed.append(q)
            if any(w in q for w in rec.failing):
                raise RuntimeError("refused")

        def fetchall(self):
            return []

    class Conn:
        def cursor(self):
            return Cursor()

        def close(self):
            pass

    monkeypatch.setattr(runner_io, "_trino_conn", lambda cp: Conn())
    from journeys.client import server_log
    monkeypatch.setattr(server_log, "_connect", lambda cp: Conn())  # judge's read of the query history
    return rec


def test_trino_session_creates_its_own_schema_and_drops_it(fake_trino):
    import re
    with client_run.session_env(trino_subject()) as env:
        assert env["TRINO_HOST"] == "starburst-local" and env["TRINO_PORT"] == "8080"
        assert env["TRINO_USER"] == "temper" and env["TRINO_CATALOG"] == "lake"
        assert re.fullmatch(r"j_[0-9a-f]{8}", env["TRINO_SCHEMA"])
        assert fake_trino.executed == [f'CREATE SCHEMA lake."{env["TRINO_SCHEMA"]}"']
    assert fake_trino.executed[-1] == f'DROP SCHEMA lake."{env["TRINO_SCHEMA"]}"'


def test_two_sessions_in_one_execution_get_different_schemas(fake_trino):
    with client_run.session_env(trino_subject()) as a, client_run.session_env(trino_subject()) as b:
        assert a["TRINO_SCHEMA"] != b["TRINO_SCHEMA"]


def test_a_failed_trino_drop_never_replaces_the_runs_outcome(fake_trino):
    fake_trino.fail_on("DROP")
    with client_run.session_env(trino_subject()) as env:
        pass
    assert env["TRINO_SCHEMA"]


def test_a_trino_cell_runs_the_client_with_the_trino_environment(tmp_path, fake_trino):
    seen = tmp_path / "env.json"
    path = tmp_path / "client.py"
    path.write_text(f"#!{sys.executable}\nimport json, os, sys\n"
                    f"json.dump({{k: v for k, v in os.environ.items() if k.startswith('TRINO_')}}, open({str(seen)!r}, 'w'))\n"
                    f"json.dump({json.dumps(OK)}, open(sys.argv[2], 'w'))\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    spec = spec_for(str(path))
    spec["bindings"][1] = binding("warehouse", "starburst-enterprise", "482-e.13", TRINO)
    cell = client_run.client_cell(spec, str(tmp_path / "out"), ref_of(OK))
    env = json.loads(seen.read_text())
    assert env["TRINO_HOST"] == "starburst-local" and env["TRINO_SCHEMA"].startswith("j_")
    assert cell.runs[0].ending == "completed"
    assert not any("SNOWFLAKE" in q for q in fake_trino.executed)



def test_a_reference_builds_actions_ask_for_text():
    """The reference build reads values as the server sent them: the answer key is server-side text."""
    spec = spec_for("/x")
    assert all(a["as_text"] for a in client_run.actions_from({**spec, "kind": "reference"}))
    assert not any(a["as_text"] for a in client_run.actions_from(spec))


def test_begin_and_rollback_are_client_actions():
    acts = client_run.actions_from({"implementation": {"steps": [
        {"cmd": ["client", "begin", "b"]}, {"cmd": ["client", "rollback", "r"]}]}})
    assert [a["action"] for a in acts] == ["begin", "rollback"]
