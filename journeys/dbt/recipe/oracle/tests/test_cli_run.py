import os
import textwrap

from journeys import cli_run
from journeys.run import StepExec

JOURNEY = """
    id: first-project
    name: A first dbt project
    source: https://example
    commit: abc123
    phases:
      - id: load
        steps:
          - cmd: [dbt, seed]
            quote: "$ dbt seed"
            source: https://example/#run
            read: 2026-12-03
"""

SUBJECT = """
    id: pg_duckdb
    label: pg_duckdb
    adapter: dbt-postgres
    connect: {via: compose, service: pg_duckdb}
    fresh: {new_database: true}
"""

REFERENCE = """
    id: postgres.local
    label: Local PostgreSQL
    adapter: dbt-postgres
    connect: {via: compose, service: postgres_local}
    fresh: {new_database: true}
"""


class FakeIO:
    def fresh(self, s):
        pass

    def exec_step(self, s, step, i):
        return StepExec(exit_code=0)

    def fetch_table(self, s, n):
        raise AssertionError("no answer key in this journey")

    def reference_table(self, r, j, n):
        raise AssertionError("no answer key in this journey")


def _root(tmp_path):
    os.makedirs(tmp_path / "journeys")
    os.makedirs(tmp_path / "subjects")
    (tmp_path / "journeys" / "first-project.yml").write_text(textwrap.dedent(JOURNEY))
    (tmp_path / "subjects" / "pg_duckdb.yml").write_text(textwrap.dedent(SUBJECT))
    (tmp_path / "subjects" / "postgres.local.yml").write_text(textwrap.dedent(REFERENCE))
    return str(tmp_path)


def test_project_dir_derived_from_journey_source():
    from journeys.cli_run import project_dir_for
    from journeys.load import Journey

    j = Journey(id="x", name="x", source="https://github.com/dbt-labs/jaffle-shop-classic", commit="a", phases=[])
    assert project_dir_for(j) == "/projects/jaffle-shop-classic"
    j2 = Journey(id="y", name="y", source="https://github.com/dbt-labs/jaffle-shop.git", commit="a", phases=[])
    assert project_dir_for(j2) == "/projects/jaffle-shop"
    j3 = Journey(id="z", name="z", source="https://github.com/dbt-labs/jaffle-shop-classic", commit="a", phases=[], project="jaffle-elementary")
    assert project_dir_for(j3) == "/projects/jaffle-elementary"


def test_cli_run_writes_ledger_path(tmp_path):
    root = _root(tmp_path)
    out = str(tmp_path / "results")
    rc = cli_run.main(
        [
            "--journey", "first-project",
            "--subject", "pg_duckdb",
            "--reference", "postgres.local",
            "--k", "2",
            "--root", root,
            "--out", out,
        ],
        io=FakeIO(),
    )
    assert rc == 0
    ledger = os.path.join(out, "ledger", "first-project.pg_duckdb", "runs.jsonl")
    assert os.path.exists(ledger)
    assert len([l for l in open(ledger) if l.strip()]) == 2  # k=2 runs


class RefIO(FakeIO):
    def build_reference(self, journey):
        return "stopped at step 1"


def _args(root, out, k="1"):
    return ["--journey", "first-project", "--subject", "pg_duckdb", "--reference", "postgres.local",
            "--k", k, "--root", root, "--out", out]


def test_the_reference_build_outcome_is_recorded(tmp_path):
    from journeys.run import read_ledger

    root, out = _root(tmp_path), str(tmp_path / "results")
    cli_run.main(_args(root, out), io=RefIO())
    cell = read_ledger(os.path.join(out, "ledger", "first-project.pg_duckdb", "runs.jsonl"))
    assert cell.reference_ending == "stopped at step 1"


def test_a_stale_ledger_never_survives_a_rerun(tmp_path):
    root, out = _root(tmp_path), str(tmp_path / "results")
    ledger_dir = os.path.join(out, "ledger", "first-project.pg_duckdb")
    os.makedirs(ledger_dir)
    with open(os.path.join(ledger_dir, "runs.jsonl"), "w") as fh:
        fh.write('{"stale": true}\n' * 7)
    cli_run.main(_args(root, out, k="2"), io=FakeIO())
    assert len([l for l in open(os.path.join(ledger_dir, "runs.jsonl")) if l.strip()]) == 2


def test_a_host_read_from_the_environment_is_redacted_too(monkeypatch):
    """A host kept out of the repository (it carries an AWS account id) must not land in a log."""
    from journeys.cli_run import _secrets
    from journeys.subjects import Subject
    monkeypatch.setenv("RS_HOST", "wg.123456789012.us-east-2.redshift-serverless.amazonaws.com")
    monkeypatch.setenv("RS_PASSWORD", "pw")
    s = Subject(id="rs", adapter="dbt-redshift", label="rs", connect={"host_env": "RS_HOST", "secret_env": "RS_PASSWORD"})
    assert set(_secrets(s)) == {"pw", "wg.123456789012.us-east-2.redshift-serverless.amazonaws.com"}
