from compat.capture import from_log, weights


def test_from_log_inlines_parameters():
    log = "LOG:  execute <unnamed>: SELECT $1::int, $10, $2\nDETAIL:  parameters: $1 = '7', $2 = NULL, $10 = 'x'\n"
    assert from_log(log) == ["SELECT '7'::int, 'x', NULL"]


def test_from_log_keeps_simple_and_multiline_statements():
    log = ("LOG:  statement: BEGIN\n"
           "LOG:  statement: SELECT a,\n\tb FROM t\n"
           "LOG:  duration: 0.1 ms\n"
           "LOG:  statement: COMMIT\n")
    assert from_log(log) == ["BEGIN", "SELECT a,\nb FROM t", "COMMIT"]


def test_from_log_skips_other_messages():
    log = "LOG:  checkpoint starting: time\nERROR:  relation \"x\" does not exist\nSTATEMENT:  SELECT * FROM x\n"
    assert from_log(log) == []


def test_weights_normalised_with_floor():
    w = weights({"app": ["SELECT abs(1)", "SELECT abs(2)", "SELECT 1"]},
                {"sql.function": {"abs", "round"}, "sql.command": {"SELECT"}})
    assert w["sql.command/SELECT"] == 1.0
    assert w["sql.function/abs"] == 2 / 3
    assert w["sql.function/round"] == 0.01


def test_distinct_keeps_first_of_each_shape_in_order():
    from compat.capture import distinct
    stmts = ["CREATE TABLE t (a int)", "SELECT a FROM t WHERE a = 1", "SELECT a FROM t WHERE a = 2",
             "INSERT INTO t VALUES (3)", "SELECT a FROM t WHERE a = 5", "not sql at all"]
    assert distinct(stmts) == ["CREATE TABLE t (a int)", "SELECT a FROM t WHERE a = 1", "INSERT INTO t VALUES (3)"]


def test_counts_cover_the_full_traffic():
    from compat.capture import ref_counts, weights_from_counts
    inv = {"sql.function": {"abs"}, "sql.command": {"SELECT"}}
    c = ref_counts(["SELECT abs(1)", "SELECT abs(2)", "SELECT 1"], inv)
    assert c == {"sql.command/SELECT": 3, "sql.function/abs": 2}
    assert weights_from_counts([c], inv)["sql.function/abs"] == 2 / 3


def test_postgres_17_capitalises_parameters():
    log = "LOG:  execute <unnamed>: SELECT $1\nDETAIL:  Parameters: $1 = 'UTC'\n"
    assert from_log(log) == ["SELECT 'UTC'"]


def test_a_rarely_used_member_never_weighs_less_than_an_unused_one():
    from compat.capture import weights_from_counts
    inv = {"sql.command": {"SELECT"}, "sql.function": {"rare", "unused"}}
    w = weights_from_counts([{"sql.command/SELECT": 100000, "sql.function/rare": 1}], inv)
    assert w["sql.function/rare"] >= w["sql.function/unused"] == 0.01


def _conv(*pairs):
    """A connection's records from (direction, type) pairs, in order."""
    return [{"c": 0, "i": i, "d": d, "t": t, "b": ""} for i, (d, t) in enumerate(pairs)]


HELLO = [("F", "startup"), ("B", "R"), ("B", "S"), ("B", "Z")]


def _log(n):
    return "".join(f"LOG:  statement: SELECT {k}\n" for k in range(n))


def test_transparency_counts_simple_and_extended_queries():
    from compat.capture import transparency
    records = _conv(*HELLO,
                    ("F", "Q"), ("B", "T"), ("B", "D"), ("B", "C"), ("B", "Z"),
                    ("F", "P"), ("F", "B"), ("F", "E"), ("F", "S"), ("B", "1"), ("B", "2"), ("B", "C"), ("B", "Z"),
                    ("F", "Q"), ("B", "C"), ("B", "Z"))
    assert transparency(records, _log(3)) == (3, 3)


def test_transparency_skips_executes_the_server_discarded_after_an_error():
    from compat.capture import transparency
    records = _conv(*HELLO,
                    ("F", "P"), ("F", "B"), ("F", "E"), ("F", "S"),
                    ("F", "P"), ("F", "B"), ("F", "E"), ("F", "S"),
                    ("B", "1"), ("B", "2"), ("B", "C"), ("B", "Z"),
                    ("B", "1"), ("B", "E"), ("B", "Z"))  # the Bind failed: its Execute never ran
    assert transparency(records, _log(1)) == (1, 1)


def test_transparency_counts_an_execute_that_fails_while_running():
    from compat.capture import transparency
    records = _conv(*HELLO, ("F", "P"), ("F", "B"), ("F", "E"), ("F", "S"),
                    ("B", "1"), ("B", "2"), ("B", "E"), ("B", "Z"))
    assert transparency(records, _log(1)) == (1, 1)


def test_transparency_reports_a_gap():
    from compat.capture import transparency
    records = _conv(*HELLO, ("F", "Q"), ("B", "C"), ("B", "Z"), ("F", "Q"), ("B", "C"), ("B", "Z"))
    assert transparency(records, _log(3)) == (2, 3)


def test_transparency_ignores_the_image_init_before_the_server_is_ready():
    from compat.capture import transparency
    log = ("LOG:  database system is ready to accept connections\n"
           "LOG:  statement: SELECT 1 FROM pg_database WHERE datname = 'postgres' ;\n"
           "LOG:  database system is shut down\n"
           "LOG:  database system is ready to accept connections\n"
           "LOG:  statement: SELECT 1\n")
    assert transparency(_conv(*HELLO, ("F", "Q"), ("B", "C"), ("B", "Z")), log) == (1, 1)


INV2 = {"sql.function": {"abs", "round"}, "sql.command": {"SELECT"}}


def test_each_app_counts_once():
    from compat.capture import weights_from_counts
    big = {"sql.command/SELECT": 1000, "sql.function/abs": 10}
    small = {"sql.command/SELECT": 1, "sql.function/round": 1}
    w = weights_from_counts([big, small], INV2)
    assert w["sql.command/SELECT"] == 1.0
    assert w["sql.function/round"] > w["sql.function/abs"]


def test_a_large_app_does_not_bury_a_small_ones_top_feature():
    from compat.capture import weights_from_counts
    big = {"sql.command/SELECT": 100000, "sql.function/abs": 50000}
    small = {"sql.function/round": 3}
    assert weights_from_counts([big, small], INV2)["sql.function/round"] >= 0.5


def _corpus(tmp_path, apps):
    d = tmp_path / "apps"
    d.mkdir()
    for app, version, n in apps:
        (d / f"{app}.sql").write_text(f"-- Captured from {app} {version} against PostgreSQL 17.12 with log_statement = all.\n"
                                      f"-- {n} statements captured; each statement shape appears once, in first-seen order.\n\nSELECT 1;\n")
    return tmp_path


def test_apps_file_lists_apps_most_statements_first(tmp_path):
    from compat.capture import apps_file
    f = apps_file(_corpus(tmp_path, [("pgdump", "pg_dump 17.12", 285), ("django", "django 6.1.3", 9000),
                                     ("psycopg", "psycopg 3.3.9", 715)]))
    assert [(a["id"], a["name"], a["version"], a["statements"]) for a in f["apps"]] == [
        ("django", "Django", "6.1.3", 9000), ("psycopg", "psycopg", "3.3.9", 715), ("pgdump", "pg_dump", "17.12", 285)]
    assert f["apps"][0]["share"] == "90.0%" and f["apps"][0]["what"] == "Django's ORM test suites"


def test_apps_file_names_and_weights_note(tmp_path):
    from compat.capture import apps_file
    f = apps_file(_corpus(tmp_path, [("pgdump", "pg_dump 17.12", 1), ("django", "django 6.1.3", 3),
                                     ("psycopg", "psycopg 3.3.9", 2)]))
    assert f["names"] == "Django, psycopg and pg_dump"
    assert f["weights_note"] == ("Each of the 3 test applications counts once in the feature weights, "
                                 "however many statements it sent.")


def test_display_names_cover_the_new_stacks():
    from compat import apps
    assert apps.NAMES["hibernate"] == "Hibernate ORM" and apps.NAMES["prisma"] == "Prisma"
    assert set(apps.WHAT) == set(apps.NAMES)
