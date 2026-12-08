import os

from journeys.reports import load_report

HERE = os.path.dirname(__file__)
REPORTS = os.path.normpath(os.path.join(HERE, "..", "..", "..", "reports"))


def test_report_lists_subjects_and_answer_key():
    r = load_report(os.path.join(REPORTS, "dbt-postgres.yml"))
    assert r.id == "dbt-postgres"
    assert r.answer_key == "postgres.local"
    assert r.subjects == ["postgres.local", "pg_duckdb", "pg_clickhouse", "yugabyte"]
    assert r.title


def test_report_orders_journeys_as_onboarding():
    r = load_report(os.path.join(REPORTS, "dbt-postgres.yml"))
    assert r.journeys == ["first-project", "project-build", "observability", "incremental", "snapshots"]


def test_dbt_clickhouse_report_names_its_answer_key():
    r = load_report(os.path.join(REPORTS, "dbt-clickhouse.yml"))
    assert r.answer_key == "clickhouse.local"
    assert r.subjects == ["clickhouse.local", "clickhouse.dbt2"]
    assert r.journeys == ["first-project", "project-build", "observability", "incremental", "snapshots"]
