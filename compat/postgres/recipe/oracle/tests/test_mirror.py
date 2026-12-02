"""pg_clickhouse only runs queries on foreign tables, so side b mirrors the
corpus's tables into ClickHouse (compat/mirror.py)."""
from types import SimpleNamespace

import pytest

from compat import db, mirror, replay


# -- the type table ------------------------------------------------------------

@pytest.mark.parametrize("pg, notnull, ch", [
    ("integer", False, "Nullable(Int32)"),
    ("integer", True, "Int32"),
    ("bigint", False, "Nullable(Int64)"),
    ("text", False, "Nullable(String)"),
    ("character varying(10)", False, "Nullable(String)"),
    ("character(3)", True, "String"),
    ("numeric(10,2)", False, "Nullable(Decimal(10, 2))"),
    ("numeric(5,0)", True, "Decimal(5, 0)"),
    ("timestamp with time zone", False, "Nullable(DateTime64(6, 'UTC'))"),
    ("timestamp(3) with time zone", True, "DateTime64(3, 'UTC')"),
    ("time without time zone", False, "Nullable(Time64(6))"),
    ("date", False, "Nullable(Date32)"),
    ("jsonb", False, "Nullable(JSON)"),
    ("integer[]", False, "Array(Nullable(Int32))"),
    ("polygon", False, "Ring"),             # ClickHouse refuses Nullable(Ring)
])
def test_a_postgres_type_maps_to_the_type_tables_clickhouse_type(pg, notnull, ch):
    assert mirror.ch_column(pg, notnull) == ch


@pytest.mark.parametrize("pg", [
    "numeric",                       # Decimal needs a precision
    "numeric(100,2)",                # past Decimal256
    "timestamp without time zone",   # the type table maps DateTime to timestamptz only
    "interval", "inet", "money", "xml", "tsvector", "integer[][]", "polygon[]", "my_domain", "int4range",
])
def test_a_type_the_table_has_no_single_clickhouse_type_for_is_not_mapped(pg):
    assert mirror.ch_column(pg, False) is None


# -- which CREATE TABLE is mirrored -------------------------------------------

@pytest.mark.parametrize("sql, why", [
    ("CREATE TEMP TABLE t (a int)", "temporary or unlogged"),
    ("CREATE UNLOGGED TABLE t (a int)", "temporary or unlogged"),
    ("CREATE TABLE t (a int) INHERITS (p)", "inherits from another table"),
    ("CREATE TABLE t (a int) PARTITION BY RANGE (a)", "partitioned"),
    ("CREATE TABLE t PARTITION OF p FOR VALUES IN (1)", "partitioned"),
    ("CREATE TABLE t OF typ", "a typed table"),
    ("CREATE TABLE t (LIKE o)", "copied from another table (LIKE)"),
    ("CREATE TABLE t ()", "no columns"),
    ("CREATE TABLE t AS SELECT 1", "not a plain CREATE TABLE"),
])
def test_a_table_that_cannot_be_mirrored_says_why(sql, why):
    assert mirror.why_ordinary(mirror.parse_one(sql)) == why


def test_a_plain_permanent_table_is_mirrored():
    assert mirror.why_ordinary(mirror.parse_one("CREATE TABLE s.t (a int PRIMARY KEY, b text)")) is None


def test_the_foreign_table_keeps_columns_and_drops_what_postgres_refuses():
    node = mirror.parse_one(
        "CREATE TABLE IF NOT EXISTS s.t (a serial PRIMARY KEY, b text DEFAULT 'x' NOT NULL, c int REFERENCES o, "
        "d int UNIQUE, e int CHECK (e > 0), CHECK (a > 0), UNIQUE (b), FOREIGN KEY (c) REFERENCES o) WITH (fillfactor=10)")
    ddl = mirror.foreign_ddl(node, "cmp_b_x", "t1")
    assert ddl.startswith("CREATE FOREIGN TABLE IF NOT EXISTS s.t (a serial NOT NULL, b text DEFAULT 'x' NOT NULL, "
                          "c integer, d integer, e integer CHECK (e > 0), CHECK (a > 0)) SERVER compat_ch")
    assert "database 'cmp_b_x'" in ddl and "table_name 't1'" in ddl
    for gone in ("PRIMARY KEY", "REFERENCES", "UNIQUE", "fillfactor"):
        assert gone not in ddl


def test_a_table_level_primary_key_keeps_its_columns_not_null():
    ddl = mirror.foreign_ddl(mirror.parse_one("CREATE TABLE t (a int, b int, PRIMARY KEY (a, b))"), "d", "t1")
    assert "a integer NOT NULL, b integer NOT NULL" in ddl


def test_the_clickhouse_table_has_the_update_settings_the_docs_require():
    ddl = mirror.ch_create("d", "t1", [("a", "Int32"), ("we`ird", "Nullable(String)")])
    assert ddl == ("CREATE TABLE `d`.`t1` (`a` Int32, `we\\`ird` Nullable(String)) ENGINE = MergeTree ORDER BY tuple() "
                   "SETTINGS enable_block_number_column = 1, enable_block_offset_column = 1")


# -- which engine ran it ---------------------------------------------------------

def test_one_foreign_scan_is_full_pushdown():
    plan = ("Foreign Scan\n  Output: (count(*))\n  Relations: Aggregate on (t)\n"
            '  Remote SQL: SELECT count(*) FROM "d".t1')
    assert replay.pushdown(plan) == {"pushdown": "full", "remote": 'SELECT count(*) FROM "d".t1'}


def test_a_local_node_over_a_foreign_scan_is_partial_pushdown():
    plan = ("Hash Join\n  Hash Cond: (t.a = v.x)\n  ->  Foreign Scan on public.t\n"
            '        Remote SQL: SELECT a FROM "d".t1\n  ->  Hash\n        ->  Values Scan on "*VALUES*"')
    assert replay.pushdown(plan)["pushdown"] == "partial"


def test_a_table_less_select_is_not_rewritten_for_pg_clickhouse():
    # A query counts only when it reads a ClickHouse table as written.
    assert db.SUBJECTS["pg_clickhouse.release"].engine_check == "clickhouse"
    assert db.SUBJECTS["pg_clickhouse.release"].mirror
    assert not db.SUBJECTS["pg_clickhouse.control"].mirror
    assert db.SUBJECTS["pg_clickhouse.control"].engine_check is None


# -- against the servers -----------------------------------------------------------

SUBJECT = "pg_clickhouse.release"


def _stmt(sql):
    return SimpleNamespace(sql=sql, copy_data=None, copy_file=None, file="t.sql", line=1, replay="sql")


@pytest.fixture
def sides():
    s = replay._Sides(SUBJECT, "mirrortest", 30000)
    s.fresh()
    yield s
    s.drop()


def run(sides, sql):
    return replay.execute(sides.get("b"), _stmt(sql), "b", mirror=sides.mirror)


def relkind(sides, name):
    row = sides.get("b").execute("SELECT relkind FROM pg_class WHERE oid = to_regclass(%s)", (name,)).fetchone()
    return row and row[0]


def test_create_table_becomes_a_foreign_table_over_clickhouse(sides):
    r = run(sides, "CREATE TABLE t (a int PRIMARY KEY, b text, c numeric(8,2), d int[])")
    assert r["sqlstate"] is None and r["mirror"]["as"] == "clickhouse"
    assert relkind(sides, "t") == "f"
    assert run(sides, "INSERT INTO t VALUES (1, 'x', 1.50, '{1,2}'), (2, NULL, NULL, '{}')")["sqlstate"] is None
    r = run(sides, "SELECT a, b, c, d FROM t ORDER BY a")
    assert r["rows"] == [["1", "x", "1.50", "{1,2}"], ["2", None, None, "{}"]]
    conn = sides.get("b")
    assert replay._engine_after(conn, "SELECT count(*) FROM t", True, r, "clickhouse") == "clickhouse"
    assert r["pushdown"] == "full" and "count" in r["remote"]
    assert replay._engine_after(conn, "INSERT INTO t VALUES (3)", False, {"sqlstate": None}, "clickhouse") == "clickhouse"
    assert replay._engine_after(conn, "SELECT 1", True, {"sqlstate": None}, "clickhouse") == "postgres"
    assert replay._engine_after(conn, "CREATE INDEX ON t (a)", False, {"sqlstate": None}, "clickhouse") == "postgres"


def test_an_unmappable_column_keeps_the_table_ordinary(sides):
    r = run(sides, "CREATE TABLE t (a int, b interval)")
    assert r["sqlstate"] is None and r["mirror"] == {"as": "postgres", "why": "no ClickHouse type for column b interval"}
    assert relkind(sides, "t") == "r"
    assert run(sides, "CREATE TEMP TABLE tt (a int)")["mirror"]["why"] == "temporary or unlogged"


def test_create_inside_a_transaction_rolls_back_with_it(sides):
    assert run(sides, "BEGIN")["sqlstate"] is None
    assert run(sides, "CREATE TABLE t (a int)")["mirror"]["as"] == "clickhouse"
    assert run(sides, "CREATE TABLE u (a interval)")["mirror"]["as"] == "postgres"
    assert relkind(sides, "t") == "f" and relkind(sides, "u") == "r"
    assert run(sides, "ROLLBACK")["sqlstate"] is None
    assert relkind(sides, "t") is None and relkind(sides, "u") is None


def test_postgres_own_error_for_create_table_is_kept(sides):
    assert run(sides, "CREATE TABLE t (a int)")["sqlstate"] is None
    assert run(sides, "CREATE TABLE t (a int)")["sqlstate"] == "42P07"
    assert run(sides, "CREATE TABLE IF NOT EXISTS t (a int)")["sqlstate"] is None
    assert run(sides, "CREATE TABLE bad (a nosuchtype)")["sqlstate"] == "42704"


def test_drop_table_drops_a_foreign_table(sides):
    run(sides, "CREATE TABLE t (a int)")
    run(sides, "CREATE TABLE u (a interval)")
    assert run(sides, "DROP TABLE t, u")["sqlstate"] is None
    assert relkind(sides, "t") is None and relkind(sides, "u") is None
    assert run(sides, "DROP TABLE t")["sqlstate"] == "42P01"
    assert run(sides, "DROP TABLE IF EXISTS t")["sqlstate"] is None


def test_the_clickhouse_table_follows_a_column_change(sides):
    run(sides, "CREATE TABLE t (a int, b text)")
    run(sides, "INSERT INTO t VALUES (1, 'x')")
    assert run(sides, "ALTER TABLE t ADD COLUMN c bigint")["sqlstate"] is None
    assert run(sides, "ALTER TABLE t RENAME COLUMN b TO bb")["sqlstate"] is None
    assert run(sides, "INSERT INTO t VALUES (2, 'y', 20)")["sqlstate"] is None
    assert run(sides, "SELECT a, bb, c FROM t ORDER BY a")["rows"] == [["1", "x", None], ["2", "y", "20"]]
    assert run(sides, "ALTER TABLE t DROP COLUMN bb")["sqlstate"] is None
    assert run(sides, "SELECT * FROM t ORDER BY a")["rows"] == [["1", None], ["2", "20"]]


def test_a_change_clickhouse_cannot_follow_is_refused_and_undone(sides):
    run(sides, "CREATE TABLE t (a int)")
    r = run(sides, "ALTER TABLE t ADD COLUMN i interval")
    assert r["sqlstate"] == "0A000" and r["mirror"]["as"] == "refused"
    assert run(sides, "SELECT * FROM t")["cols"] == [["a", "integer"]]


def test_a_rolled_back_column_change_is_undone_in_clickhouse(sides):
    run(sides, "CREATE TABLE t (a int)")
    run(sides, "BEGIN")
    assert run(sides, "ALTER TABLE t ADD COLUMN c int")["sqlstate"] is None
    run(sides, "ROLLBACK")
    assert run(sides, "INSERT INTO t VALUES (1)")["sqlstate"] is None
    assert run(sides, "SELECT * FROM t")["rows"] == [["1"]]


def test_dropping_the_database_drops_its_clickhouse_database(sides):
    run(sides, "CREATE TABLE t (a int)")
    name = sides.mirror.database
    assert name in mirror.http("SHOW DATABASES")
    sides.drop()
    assert name not in mirror.http("SHOW DATABASES")


def test_the_engine_probe_runs_inside_a_transaction_without_changing_it(sides):
    run(sides, "CREATE TABLE t (a int)")
    run(sides, "BEGIN")
    run(sides, "INSERT INTO t VALUES (1)")
    conn = sides.get("b")
    r = {"sqlstate": None}
    assert replay._engine_after(conn, "SELECT a FROM t", True, r, "clickhouse") == "clickhouse"
    # A probe that fails leaves the transaction usable.
    assert replay._engine_after(conn, "SELECT nosuch FROM t", True, {"sqlstate": None}, "clickhouse") is None
    assert conn.info.transaction_status == replay.psycopg.pq.TransactionStatus.INTRANS
    assert run(sides, "SELECT a FROM t")["rows"] == [["1"]]
    run(sides, "COMMIT")


# -- a schema change the mirror can't follow -------------------------------------

def _line(outcome, reason="", mirror=None):
    return {"file": "f", "line": 1, "outcome": outcome, "reason": reason, "b": {"mirror": mirror} if mirror else {}}


def test_a_change_the_mirror_cannot_follow_blocks_later_statements_on_that_table():
    from compat.access import access
    state = replay._Db()
    alter = _line("refused", "harness", {"as": "refused", "why": "no ClickHouse type for column i interval"})
    replay._record(alter, access("ALTER TABLE t ADD COLUMN i interval", state.path), state)
    assert alter["outcome"] == "drift" and "couldn't follow this change" in alter["reason"]
    later = _line("differs", "only the subject errored: 42703")
    replay._record(later, access("SELECT i FROM t", state.path), state)
    assert later["outcome"] == "drift" and "public.t" in later["reason"]
    other = _line("differs", "different rows")
    replay._record(other, access("SELECT * FROM u", state.path), state)
    assert other["outcome"] == "differs"
    # A matching statement on the table still proves its features.
    fine = _line("match")
    replay._record(fine, access("SELECT a FROM t", state.path), state)
    assert fine["outcome"] == "match"
    # Dropping the table ends it.
    replay._record(_line("match"), access("DROP TABLE t", state.path), state)
    again = _line("differs", "different rows")
    replay._record(again, access("SELECT * FROM t", state.path), state)
    assert again["outcome"] == "differs"


def test_the_table_fingerprint_works_on_a_foreign_table(sides):
    from compat import alone
    for side in ("a", "b"):
        replay.execute(sides.get(side), _stmt("CREATE TABLE t (a int, b text)"), side,
                       mirror=sides.mirror if side == "b" else None)
        sides.get(side).execute("INSERT INTO t VALUES (2, 'y'), (1, NULL)")
    want = alone._fingerprint(sides, sides.get("a"), "public.t")
    assert want[0] == 2 and alone._fingerprint(sides, sides.get("b"), "public.t") == want
    sides.get("b").execute("INSERT INTO t VALUES (3, 'z')")
    assert alone._fingerprint(sides, sides.get("b"), "public.t") != want


def test_the_isolated_check_copies_rows_into_a_foreign_table_in_batches(sides):
    from compat import alone
    for side in ("a", "b"):
        replay.execute(sides.get(side), _stmt("CREATE TABLE big (a int, b text)"), side,
                       mirror=sides.mirror if side == "b" else None)
    sides.get("a").execute("INSERT INTO big SELECT g, 'r' || g FROM generate_series(1, 2500) g")
    assert alone._copy_inputs(sides, sides.get("a"), sides.get("b"), ["public.big"]) == ["public.big"]
    assert alone._fingerprint(sides, sides.get("b"), "public.big") == alone._fingerprint(sides, sides.get("a"), "public.big")
    # 2,500 rows arrive as three inserts, so ClickHouse holds three parts at most.
    parts = mirror.http(f"SELECT count() FROM system.parts WHERE database = '{sides.mirror.database}' AND active")
    assert int(parts) <= 3


# -- what the product's reference covers --------------------------------------

@pytest.mark.parametrize("sql, yes", [
    ("SELECT 1", True), ("TABLE t", True), ("VALUES (1)", True), ("WITH x AS (SELECT 1) SELECT * FROM x", True),
    ("INSERT INTO t VALUES (1)", True), ("UPDATE t SET a = 1", True), ("DELETE FROM t", True),
    ("COPY t FROM STDIN", True), ("TRUNCATE t", True), ("EXPLAIN SELECT 1", True),
    ("PREPARE p AS SELECT 1", True), ("EXECUTE p", True), ("DEALLOCATE p", True),
    ("CREATE INDEX ON t (a)", False), ("ALTER TABLE t ADD PRIMARY KEY (a)", False), ("COMMENT ON TABLE t IS 'x'", False),
    ("LOCK TABLE t", False), ("MERGE INTO t USING s ON true WHEN MATCHED THEN DELETE", False), ("BEGIN", False),
])
def test_only_the_statements_the_reference_documents_are_claimed(sql, yes):
    assert mirror.claimed(sql) is yes


def test_a_schema_command_postgres_refuses_on_a_foreign_table_is_not_the_products_answer():
    from compat.access import access
    state = replay._Db()
    line = _line("postgres_executed", "not a statement the product's reference covers")
    line["unclaimed"] = "differs"
    replay._record(line, access("ALTER TABLE t ADD PRIMARY KEY (a)", state.path), state)
    assert line["outcome"] == "postgres_executed"
    # What it wrote has diverged, so a later difference on it names this statement.
    later = _line("differs", "only PostgreSQL errored: 23505")
    replay._record(later, access("INSERT INTO t VALUES (1)", state.path), state)
    assert later["candidate"]["via"] == ["public.t"]


def test_a_missing_integrity_error_is_documented_for_foreign_tables():
    from compat import documented
    rules = documented.load("pg_clickhouse.release")
    a = {"sqlstate": "23505", "error": "duplicate key"}
    ok = {"sqlstate": None, "error": None, "rows": None, "cols": None}
    assert documented.match(rules, "INSERT INTO t VALUES (1)", a, ok) == "Constraints are not enforced"
    assert documented.match(rules, "INSERT INTO t VALUES (1)", a, {"sqlstate": "22003", "error": "x"}) is None
    assert documented.match(rules, "SELECT 1", {"sqlstate": None}, ok) is None
    b = {"sqlstate": "0A000", "error": 'pg_clickhouse: cannot run UPDATE on foreign table "t" entirely in ClickHouse'}
    assert documented.match(rules, "UPDATE t SET a = 1 FROM u", {"sqlstate": None}, b) == "UPDATE and DELETE pushdown"


# -- what a foreign table can't have is skipped ------------------------------------

def test_an_index_or_constraint_on_a_mirrored_table_is_skipped(sides):
    run(sides, "CREATE TABLE t (a int, b text)")
    for sql in ("CREATE UNIQUE INDEX t_a ON t (a)", "ALTER TABLE t ADD CONSTRAINT t_pk PRIMARY KEY (a)",
                "ALTER TABLE t ADD CONSTRAINT t_u UNIQUE (b)", "COMMENT ON TABLE t IS 'x'"):
        r = run(sides, sql)
        assert r["sqlstate"] is None and r["mirror"]["as"] == "skipped", sql
    # Any other error is kept.
    assert run(sides, "CREATE INDEX ON nosuch (a)")["sqlstate"] == "42P01"
    assert run(sides, "ALTER TABLE t ADD COLUMN a int")["sqlstate"] == "42701"


def test_a_skipped_statement_does_not_abort_a_migration_transaction(sides):
    run(sides, "BEGIN")
    run(sides, "CREATE TABLE t (a int)")
    assert run(sides, "ALTER TABLE t ADD CONSTRAINT t_u UNIQUE (a)")["mirror"]["as"] == "skipped"
    assert run(sides, "CREATE INDEX t_a ON t (a)")["mirror"]["as"] == "skipped"
    assert run(sides, "CREATE TABLE u (a int)")["sqlstate"] is None
    assert run(sides, "COMMIT")["sqlstate"] is None
    assert relkind(sides, "t") == "f" and relkind(sides, "u") == "f"


def test_a_real_error_inside_a_transaction_still_aborts_it(sides):
    run(sides, "CREATE TABLE t (a int)")
    run(sides, "BEGIN")
    assert run(sides, "CREATE INDEX ON nosuch (a)")["sqlstate"] == "42P01"
    assert run(sides, "SELECT 1")["sqlstate"] == "25P02"
    run(sides, "ROLLBACK")
    run(sides, "BEGIN")
    assert run(sides, "ALTER TABLE t ADD COLUMN a int")["sqlstate"] == "42701"
    assert run(sides, "SELECT 1")["sqlstate"] == "25P02"
    run(sides, "ROLLBACK")
