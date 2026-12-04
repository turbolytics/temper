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
