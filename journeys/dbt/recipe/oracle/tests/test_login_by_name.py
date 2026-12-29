"""A hosted login named whole by environment variable: user, role, warehouse, database and path, as the
password and host are. And a credential is redacted before a message is cut, so a cut never leaves part of one."""
import gzip
import json
import os

import pytest
import yaml

from journeys import cli_cell, cli_reference, cli_run, plan, runner_io
from journeys.client import phases
from journeys.client import run as client_run
from journeys.run import first_line
from journeys.runner_io import LocalRunnerIO, profile_yaml
from journeys.subjects import Subject
from tests.test_cli_cell import DBT, SPEC, binding
from tests.test_client_phases import RAN, phase_dir, trino_spec
from tests.test_client_run import fake_trino, ref_of, snowflake, spec_for  # noqa: F401

SECRET = "Zq8wXv5tRn2kLm7pJc4d"


def subject(adapter, **connect):
    return Subject(id="s", adapter=adapter, label="s", connect=connect)


def assert_no_piece(text, secret=SECRET, size=4):
    """No run of ``size`` characters of the secret is in the text."""
    for i in range(len(secret) - size + 1):
        assert secret[i:i + size] not in text, text[-80:]


def across(limit, before=""):
    """An error message that has the secret across character ``limit``, counting what the caller puts first."""
    return "x" * (limit - len(before) - len(SECRET) // 2) + SECRET + " refused"


# -- a login by name ------------------------------------------------------
def test_a_snowflake_login_is_read_whole_from_the_environment(monkeypatch):
    for k, v in {"SF_USER": "ACME_SVC", "SF_ROLE": "ACME_ROLE", "SF_WAREHOUSE": "ACME_WH"}.items():
        monkeypatch.setenv(k, v)
    cp = runner_io._sf_cp(subject("dbt-snowflake", user="TEMPER_SVC", role="TEMPER_ROLE", warehouse="TEMPER_WH",
                                  user_env="SF_USER", role_env="SF_ROLE", warehouse_env="SF_WAREHOUSE"))
    assert (cp["user"], cp["role"], cp["warehouse"]) == ("ACME_SVC", "ACME_ROLE", "ACME_WH")


@pytest.mark.parametrize("build", [runner_io._cp, runner_io._ch_cp, runner_io._sf_cp, runner_io._trino_cp])
def test_every_warehouses_user_can_be_named(monkeypatch, build):
    monkeypatch.setenv("WH_USER", "acme_svc")
    assert build(subject("x", user="admin", user_env="WH_USER"))["user"] == "acme_svc"
    assert build(subject("x", user="admin"))["user"] == "admin"


@pytest.mark.parametrize("value", [None, ""])
def test_a_named_field_with_no_value_is_an_error_never_the_literal(monkeypatch, value):
    monkeypatch.delenv("WH_USER", raising=False)
    if value is not None:
        monkeypatch.setenv("WH_USER", value)
    with pytest.raises(ValueError, match="user_env names WH_USER"):
        runner_io._cp(subject("dbt-redshift", host="h", user="admin", user_env="WH_USER"))


def _profile(io, subj, run, path):
    io._start(subj, run)
    text = (path / "prof" / "profiles.yml").read_text()
    return text, yaml.safe_load(text)["p"]["outputs"]["subject"]


def _io(subj, tmp_path):
    (tmp_path / "dbt_project.yml").write_text("name: p\nprofile: p\n")
    return LocalRunnerIO(subj, subj, project_dir=str(tmp_path), profiles_dir=str(tmp_path / "prof"),
                         log_dir=str(tmp_path))


def test_a_redshift_profile_names_the_user_and_database(monkeypatch, tmp_path):
    monkeypatch.setenv("RS_USER", "acme_svc")
    monkeypatch.setenv("RS_DATABASE", "acme_db")
    rs = subject("dbt-redshift", host="h", user_env="RS_USER", dbname_env="RS_DATABASE", shared=True)
    text, out = _profile(_io(rs, tmp_path), rs, "j_1", tmp_path)
    assert (out["user"], out["dbname"]) == ("{{ env_var('RS_USER') }}", "{{ env_var('RS_DATABASE') }}")
    assert "acme" not in text


def test_a_run_with_a_database_of_its_own_is_profiled_in_that_one(monkeypatch, tmp_path):
    """dbname_env is the database to connect to; a subject that isn't shared runs in the one it creates there."""
    monkeypatch.setenv("RS_DATABASE", "acme_db")
    seen = []

    class Conn:
        def execute(self, q):
            seen.append(q)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(runner_io, "_conn", lambda cp, dbname: seen.append(dbname) or Conn())
    rs = subject("dbt-redshift", host="h", dbname_env="RS_DATABASE")
    _, out = _profile(_io(rs, tmp_path), rs, "j_1", tmp_path)
    assert seen == ["acme_db", 'CREATE DATABASE "j_1"'] and out["dbname"] == "j_1"


def test_a_snowflake_profile_names_the_whole_login(monkeypatch, tmp_path):
    values = {"SF_ACCOUNT": "acme-x1", "SF_PASSWORD": "acme-tok", "SF_USER": "acme-svc", "SF_ROLE": "acme-role",
              "SF_WAREHOUSE": "acme-wh"}
    for k, v in values.items():
        monkeypatch.setenv(k, v)

    class Conn:
        def cursor(self):
            return self

        def execute(self, q):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(runner_io, "_sf_conn", lambda cp, database=None: Conn())
    sf = subject("dbt-snowflake", host_env="SF_ACCOUNT", secret_env="SF_PASSWORD", user_env="SF_USER",
                 role_env="SF_ROLE", warehouse_env="SF_WAREHOUSE")
    text, out = _profile(_io(sf, tmp_path), sf, "j_1", tmp_path)
    assert [out[k] for k in ("account", "password", "user", "role", "warehouse")] == \
        ["{{ env_var('%s') }}" % n for n in values]
    assert "acme" not in text


def test_a_clickhouse_profile_names_the_user(monkeypatch, tmp_path):
    monkeypatch.setenv("CH_USER", "acme_svc")
    ch = subject("dbt-clickhouse", host="h", user_env="CH_USER")
    text, out = _profile(_io(ch, tmp_path), ch, "j_1", tmp_path)
    assert out["user"] == "{{ env_var('CH_USER') }}" and "acme" not in text


def test_a_duckdb_service_reads_its_path_by_name(monkeypatch, tmp_path):
    monkeypatch.setenv("MD_DATABASE", "md:acme")
    md = subject("dbt-duckdb", path="md:pg_test1", path_env="MD_DATABASE", shared=True)
    io = _io(md, tmp_path)
    assert io._loc(md, "j_1")["path"] == "md:acme"
    text, out = _profile(io, md, "j_1", tmp_path)
    assert out["path"] == "{{ env_var('MD_DATABASE') }}" and "acme" not in text


def test_a_login_with_no_names_is_profiled_as_before():
    text = profile_yaml("p", "dbt-redshift", threads=4, host="h", port=5439, user="admin", password="x",
                        password_env="PW", dbname="d", schema="s")
    assert yaml.safe_load(text)["p"]["outputs"]["subject"]["user"] == "admin"


def test_a_cells_binding_carries_the_names_to_the_subject():
    wh = binding("warehouse", "redshift", kind="hosted", connect={
        "adapter": "dbt-redshift", "connect": {"via": "hosted", "user_env": "RS_USER"}})
    s = cli_cell.subject_from([binding("dbt", "dbt", "1.12.8", DBT, "runner-tool"), wh], "redshift")
    assert s.connect["user_env"] == "RS_USER"


def test_a_client_gets_the_login_the_names_hold(monkeypatch, snowflake):  # noqa: F811
    monkeypatch.setenv("SF_USER", "ACME_SVC")
    sf = subject("dbt-snowflake", host_env="SNOWFLAKE_ACCOUNT", secret_env="SNOWFLAKE_PASSWORD", user_env="SF_USER")
    with client_run.session_env(sf) as env:
        assert env["SNOWFLAKE_USER"] == "ACME_SVC"


def test_a_plan_names_every_variable_a_subject_reads(tmp_path, monkeypatch):
    class Report:
        subjects = ["s"]

    s = subject("dbt-snowflake", secret_env="A_PASSWORD", host_env="A_ACCOUNT", user_env="A_USER", role_env="A_ROLE",
                warehouse_env="A_WAREHOUSE", dbname_env="A_DATABASE", path_env="B_DATABASE")
    monkeypatch.setattr(plan, "_report", lambda root, rid: (Report, {"s": s}, None))
    assert plan.secret_envs("r", "x") == ["A_PASSWORD", "A_ACCOUNT", "A_USER", "A_ROLE", "A_WAREHOUSE", "A_DATABASE",
                                          "B_DATABASE"]


# -- what is redacted, and when -------------------------------------------
def test_the_path_is_a_credential_and_the_user_is_not(monkeypatch):
    """A path can carry a token; a user name is a word like admin, and redacting it would garble other text."""
    for k, v in {"P": "md:acme?token=1", "U": "admin", "R": "reader", "PW": "pw-1"}.items():
        monkeypatch.setenv(k, v)
    assert cli_run._secrets(subject("dbt-duckdb", secret_env="PW", path_env="P", user_env="U", role_env="R")) == \
        ["pw-1", "md:acme?token=1"]


def test_first_line_redacts_before_it_cuts():
    text = first_line(RuntimeError(across(300)), [SECRET])
    assert_no_piece(text)
    assert first_line(RuntimeError("a\nb")) == "a" and first_line(RuntimeError("")) == "RuntimeError"
    assert len(first_line(RuntimeError("y" * 900), limit=200)) == 200


class FailingIO:
    """Every call into the warehouse fails with an error that has the secret across the cut."""
    secrets = [SECRET]

    def __init__(self, fresh=False):
        self.fail_fresh = fresh

    def fresh(self, s):
        if self.fail_fresh:
            raise RuntimeError(across(300))

    def exec_step(self, s, step, i):
        raise RuntimeError(across(300))

    def build_reference(self, journey):
        raise RuntimeError(across(200))

    def reference_snapshot(self):
        raise RuntimeError(across(200))


@pytest.fixture
def named_secret(monkeypatch):
    monkeypatch.setenv("WH_PASSWORD", SECRET)
    wh = binding("warehouse", "postgres", kind="hosted", connect={
        "adapter": "dbt-postgres", "connect": {"via": "hosted", "host": "h", "secret_env": "WH_PASSWORD"}})
    b = [binding("dbt", "dbt", "1.12.8", DBT, "runner-tool"), wh]
    return {**SPEC, "bindings": b, "reference_bindings": b}


@pytest.mark.parametrize("fresh", [True, False])
def test_a_cells_errors_never_keep_part_of_a_secret(tmp_path, named_secret, fresh):
    (tmp_path / "spec.json").write_text(json.dumps(named_secret))
    out = tmp_path / "out"
    assert cli_cell.main(["--spec", str(tmp_path / "spec.json"), "--out", str(out)], io=FailingIO(fresh)) == 0
    text = (out / "ledger.jsonl").read_text()
    assert "xxxx" in text
    assert_no_piece(text)


def test_a_reference_builds_errors_never_keep_part_of_a_secret(tmp_path, named_secret):
    (tmp_path / "spec.json").write_text(json.dumps(named_secret))
    out = tmp_path / "out"
    cli_reference.main(["--spec", str(tmp_path / "spec.json"), "--out", str(out)], io=FailingIO())
    with gzip.open(out / "reference.json.gz", "rt") as fh:
        ending = json.load(fh)["ending"]
    assert "could not be read" in ending
    assert_no_piece(ending)


def test_a_nodes_message_is_redacted_when_it_is_read(tmp_path):
    pg = subject("dbt-postgres", host="h")
    io = LocalRunnerIO(pg, pg, project_dir=str(tmp_path), profiles_dir="/r", log_dir=str(tmp_path), secrets=[SECRET])
    io._db = "j_1"
    os.makedirs(tmp_path / "target")
    (tmp_path / "target" / "run_results.json").write_text(json.dumps(
        {"results": [{"unique_id": "model.p.m", "status": "error", "message": across(300),
                      "relation_name": '"d"."j_1"."m"'}]}))
    nodes = io._nodes(pg)
    assert nodes and "xxxx" in json.dumps(nodes)
    assert_no_piece(json.dumps(nodes))


def test_an_unreadable_tables_error_never_keeps_part_of_a_secret(tmp_path, monkeypatch):
    pg = subject("dbt-postgres", host="h")
    io = LocalRunnerIO(pg, pg, project_dir=str(tmp_path), profiles_dir="/r", log_dir=str(tmp_path), secrets=[SECRET])
    io._built, io._ref_built = {"public.t": "j.t"}, {"public.t": "r.t"}

    def boom(*a):
        raise RuntimeError(across(200))

    monkeypatch.setattr(io, "_table", boom)
    text = io.compare_outputs(pg)["public.t"]["difference"]
    assert text.startswith("could not read: xxx")
    assert_no_piece(text)


def _boom(monkeypatch, limit, before=""):
    monkeypatch.setenv("SNOWFLAKE_PASSWORD", SECRET)

    def boom(*a, **k):
        raise RuntimeError(across(limit, before))
    return boom


def test_prepares_error_never_keeps_part_of_a_secret(tmp_path, snowflake, monkeypatch):  # noqa: F811
    monkeypatch.setattr(phases, "open_session", _boom(monkeypatch, 500, "RuntimeError: "))
    phases.prepare(spec_for("/unused"), str(tmp_path / "ev"))
    text = (tmp_path / "ev" / "prepare.json").read_text()
    assert "xxxx" in text
    assert_no_piece(text)


def _judge_text(tmp_path, spec, **kw):
    ev = phase_dir(tmp_path, prepare_state={"database": "J_0123ABCD", "error": None}, **kw)
    phases.judge(spec, ev, ref_of({"driver": "d", "results": []}), is_reference=False)
    return (tmp_path / "ev" / "ledger.jsonl").read_text()


def test_judges_malformed_results_error_never_keeps_part_of_a_secret(tmp_path, snowflake, monkeypatch):  # noqa: F811
    boom = _boom(monkeypatch, 300, "malformed results: RuntimeError: ")
    monkeypatch.setattr(phases, "results_cell", boom)
    text = _judge_text(tmp_path, spec_for("/unused"), run=RAN, out={"driver": "d", "results": []})
    assert "malformed results" in text
    assert_no_piece(text)


def test_judges_log_tail_never_keeps_part_of_a_secret(tmp_path, snowflake, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SNOWFLAKE_PASSWORD", SECRET)
    raw = "start " + SECRET + "y" * (2000 - len(SECRET) // 2)  # the last 2000 characters begin inside it
    text = _judge_text(tmp_path, spec_for("/unused"), run={**RAN, "missing": True}, raw_log=raw)
    assert "yyyy" in text
    assert_no_piece(text)


def test_a_clients_errors_never_keep_part_of_a_secret(tmp_path, snowflake, monkeypatch):  # noqa: F811
    client = tmp_path / "client"
    tail = "y" * (2000 - len(SECRET) // 2)  # the last 2000 characters begin inside the secret
    client.write_text(f'#!/bin/sh\nprintf "%s" "${{SNOWFLAKE_PASSWORD}}{tail}" >&2\nexit 3\n')
    client.chmod(0o755)
    monkeypatch.setenv("SNOWFLAKE_PASSWORD", SECRET)
    cell = client_run.client_cell(spec_for(str(client)), str(tmp_path / "out"), None)
    text = json.dumps(cell.runs[0].evidence)
    assert "yyyy" in text
    assert_no_piece(text)

    monkeypatch.setattr(client_run, "run_actions", _boom(monkeypatch, 500, "RuntimeError: "))
    assert_no_piece(client_run.client_cell(spec_for("/unused"), str(tmp_path / "o2"), None).runs[0].ending)
    monkeypatch.setattr(client_run, "run_actions", _boom(monkeypatch, 500, "stopped: RuntimeError: "))
    assert_no_piece(client_run.client_reference(spec_for("/unused"), str(tmp_path / "o3"))["ending"])
