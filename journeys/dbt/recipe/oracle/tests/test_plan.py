import os

from journeys import plan

REPORT = """id: dbt-motherduck
title: t
answer_key: duckdb.local
subjects: [duckdb.local, motherduck]
journeys: [first-project, snapshots]
"""


def _root(tmp_path):
    root = tmp_path / "proj"
    for sub in ("journeys", "subjects", "reports"):
        os.makedirs(root / sub)
    (root / "reports" / "dbt-motherduck.yml").write_text(REPORT)
    (root / "subjects" / "duckdb.local.yml").write_text("id: duckdb.local\nadapter: dbt-duckdb\nconnect: {via: file}\n")
    (root / "subjects" / "motherduck.yml").write_text(
        "id: motherduck\nadapter: dbt-duckdb\nconnect: {via: motherduck, database: pg_test1, secret_env: MOTHERDUCK_TOKEN}\n")
    (root / "subjects" / "postgres.local.yml").write_text(
        "id: postgres.local\nadapter: dbt-postgres\nconnect: {via: compose, service: postgres_local}\n")
    return str(root)


def test_plan_lists_every_cell_with_the_reports_answer_key(tmp_path):
    cells = plan.cells(_root(tmp_path), "dbt-motherduck")
    assert cells == [
        ("first-project", "duckdb.local", "duckdb.local", 5),
        ("first-project", "motherduck", "duckdb.local", 2),  # credentialed: fewer repeats
        ("snapshots", "duckdb.local", "duckdb.local", 5),
        ("snapshots", "motherduck", "duckdb.local", 2),
    ]


def test_plan_names_the_compose_services_a_report_needs(tmp_path):
    root = _root(tmp_path)
    assert plan.services(root, "dbt-motherduck") == []  # DuckDB and MotherDuck need no services
    with open(os.path.join(root, "reports", "pg.yml"), "w") as fh:
        fh.write("id: pg\ntitle: t\nanswer_key: postgres.local\nsubjects: [postgres.local]\njourneys: [first-project]\n")
    assert plan.services(root, "pg") == ["postgres_local"]
