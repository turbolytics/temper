import os

from journeys.subjects import load_subject

HERE = os.path.dirname(__file__)
SUBJECTS = os.path.normpath(os.path.join(HERE, "..", "..", "..", "subjects"))


def test_subject_reads_connect_and_fresh():
    s = load_subject(os.path.join(SUBJECTS, "postgres.local.yml"))
    assert s.adapter == "dbt-postgres"
    assert s.connect["via"] == "compose"
    assert s.fresh["new_database"] is True


def test_subject_id_is_compound_and_from_the_file():
    s = load_subject(os.path.join(SUBJECTS, "pg_duckdb.yml"))
    assert s.id == "pg_duckdb"
    assert s.label  # a human column label is present


def test_teardown_optional():
    s = load_subject(os.path.join(SUBJECTS, "postgres.local.yml"))
    assert s.teardown is None


def test_a_subject_names_the_dbt_it_runs_with(tmp_path):
    p = tmp_path / "rs.yml"
    p.write_text("id: rs.dbt2\nadapter: dbt-redshift\ndbt_bin: /opt/dbt2/bin/dbt\nconnect: {via: hosted}\n")
    assert load_subject(str(p)).dbt_bin == "/opt/dbt2/bin/dbt"


def test_dbt_defaults_to_the_runner_dbt_on_path(tmp_path):
    p = tmp_path / "pg.yml"
    p.write_text("id: pg\nadapter: dbt-postgres\nconnect: {via: compose}\n")
    assert load_subject(str(p)).dbt_bin == "dbt"


def test_clickhouse_subjects_load():
    v1 = load_subject(os.path.join(SUBJECTS, "clickhouse.local.yml"))
    v2 = load_subject(os.path.join(SUBJECTS, "clickhouse.dbt2.yml"))
    assert (v1.adapter, v2.adapter) == ("dbt-clickhouse", "dbt-clickhouse")
    assert v1.connect == v2.connect == {"via": "compose", "service": "clickhouse_local"}
    assert (v1.dbt_bin, v2.dbt_bin) == ("dbt", "/opt/dbt2/bin/dbt")
