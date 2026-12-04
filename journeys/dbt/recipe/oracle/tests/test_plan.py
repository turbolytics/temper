import os

from journeys import plan

REPORT = """id: hosted-report
title: t
answer_key: duckdb.local
subjects: [duckdb.local, hosted]
journeys: [first-project, snapshots]
"""


def _root(tmp_path):
    root = tmp_path / "proj"
    for sub in ("journeys", "subjects", "reports"):
        os.makedirs(root / sub)
    (root / "reports" / "hosted-report.yml").write_text(REPORT)
    (root / "subjects" / "duckdb.local.yml").write_text("id: duckdb.local\nadapter: dbt-duckdb\nconnect: {via: file}\n")
    (root / "subjects" / "hosted.yml").write_text(
        "id: hosted\nadapter: dbt-duckdb\nconnect: {via: duckdb, path: 'hosted:db', shared: true, secret_env: HOSTED_TOKEN}\n")
    (root / "subjects" / "postgres.local.yml").write_text(
        "id: postgres.local\nadapter: dbt-postgres\nconnect: {via: compose, service: postgres_local}\n")
    return str(root)


def test_plan_lists_every_cell_with_the_reports_answer_key(tmp_path):
    assert plan.cells(_root(tmp_path), "hosted-report") == [
        ("first-project", "duckdb.local", "duckdb.local", 5),
        ("first-project", "hosted", "duckdb.local", 2),  # credentialed: fewer repeats
        ("snapshots", "duckdb.local", "duckdb.local", 5),
        ("snapshots", "hosted", "duckdb.local", 2),
    ]


def test_plan_names_the_compose_services_a_report_needs(tmp_path):
    root = _root(tmp_path)
    assert plan.services(root, "hosted-report") == []  # a local file and a hosted service need none
    with open(os.path.join(root, "reports", "pg.yml"), "w") as fh:
        fh.write("id: pg\ntitle: t\nanswer_key: postgres.local\nsubjects: [postgres.local]\njourneys: [first-project]\n")
    assert plan.services(root, "pg") == ["postgres_local"]


def test_plan_names_the_secrets_a_report_needs_by_variable_only(tmp_path):
    assert plan.secret_envs(_root(tmp_path), "hosted-report") == ["HOSTED_TOKEN"]


def test_plan_passes_a_host_variable_along_with_the_secret(tmp_path):
    root = _root(tmp_path)
    (tmp_path / "proj" / "subjects" / "hosted.yml").write_text(
        "id: hosted\nadapter: dbt-redshift\nconnect: {via: hosted, host_env: HOSTED_HOST, secret_env: HOSTED_TOKEN, shared: true}\n")
    assert plan.secret_envs(root, "hosted-report") == ["HOSTED_TOKEN", "HOSTED_HOST"]
