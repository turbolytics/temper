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
