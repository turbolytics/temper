"""Knock-ons: differences that follow from an earlier divergence, against real
PostgreSQL servers with a planted difference on side b."""
import json

from compat import replay
from compat.corpus import parse_file

S = "postgres.reference"


def outcomes(ledger):
    return [json.loads(l) for l in (ledger / S / "outcomes.jsonl").read_text().splitlines()]


def plant(monkeypatch, rewrites=None, lies=None):
    """On side b, run `rewrites[sql]` instead of sql (its state really differs),
    and replace the rows of any statement in `lies` (its answer differs)."""
    real = replay.execute
    rewrites, lies = rewrites or {}, lies or {}

    def planted(conn, stmt, side, **kw):
        if side == "b" and stmt.sql in rewrites:
            kw["sql"] = rewrites[stmt.sql]
        r = real(conn, stmt, side, **kw)
        if side == "b" and stmt.sql in lies:
            r["rows"] = lies[stmt.sql]
        return r

    monkeypatch.setattr(replay, "execute", planted)


INSERT = "INSERT INTO t VALUES (1),(2) RETURNING a"
WRONG = "INSERT INTO t VALUES (1),(3) RETURNING a"


def by_sql(lines, sql):
    return next(l for l in lines if l["sql"] == sql)


def test_candidate_points_at_the_write(tmp_path, monkeypatch):
    plant(monkeypatch, rewrites={INSERT: WRONG})
    f = parse_file("t", f"CREATE TABLE t(a int); {INSERT}; SELECT a FROM t ORDER BY a;")
    replay.run(S, [f], tmp_path, isolate=False)
    lines = outcomes(tmp_path)
    ins, sel = by_sql(lines, INSERT), by_sql(lines, "SELECT a FROM t ORDER BY a")
    assert sel["outcome"] == "differs"
    assert sel["candidate"] == {"root": {"file": "t", "line": ins["line"]}, "via": ["public.t"]}


def test_untouched_read_has_no_candidate(tmp_path, monkeypatch):
    plant(monkeypatch, rewrites={INSERT: WRONG}, lies={"SELECT a FROM u": [["9"]]})
    f = parse_file("t", f"CREATE TABLE t(a int); {INSERT}; CREATE TABLE u(a int); INSERT INTO u VALUES (1); SELECT a FROM u;")
    replay.run(S, [f], tmp_path, isolate=False)
    sel = by_sql(outcomes(tmp_path), "SELECT a FROM u")
    assert sel["outcome"] == "differs"
    assert "candidate" not in sel


def test_shared_database_keeps_divergence(tmp_path, monkeypatch):
    plant(monkeypatch, rewrites={INSERT: WRONG})
    f1 = parse_file("one", f"CREATE TABLE t(a int); {INSERT};", shared_db=True)
    f2 = parse_file("two", "SELECT a FROM t ORDER BY a;", shared_db=True)
    replay.run(S, [f1, f2], tmp_path, isolate=False)
    sel = by_sql(outcomes(tmp_path), "SELECT a FROM t ORDER BY a")
    assert sel["candidate"]["root"]["file"] == "one"


def test_own_database_starts_clean(tmp_path, monkeypatch):
    plant(monkeypatch, rewrites={INSERT: WRONG}, lies={"SELECT a FROM t ORDER BY a": [["7"]]})
    f1 = parse_file("one", f"CREATE TABLE t(a int); {INSERT};")
    f2 = parse_file("two", "CREATE TABLE t(a int); INSERT INTO t VALUES (5); SELECT a FROM t ORDER BY a;")
    replay.run(S, [f1, f2], tmp_path, isolate=False)
    sel = by_sql(outcomes(tmp_path), "SELECT a FROM t ORDER BY a")
    assert sel["outcome"] == "differs"
    assert "candidate" not in sel


def test_lines_record_reads_writes_and_akey(tmp_path):
    f = parse_file("t", "CREATE TABLE t(a int); INSERT INTO t VALUES (1); SELECT a FROM t;")
    replay.run(S, [f], tmp_path, isolate=False)
    for line in outcomes(tmp_path):
        assert isinstance(line["reads"], list) and isinstance(line["writes"], list)
        assert line["akey"] is None or isinstance(line["akey"], str)
    assert by_sql(outcomes(tmp_path), "SELECT a FROM t")["reads"] == ["public.t"]


def test_answer_key_ignores_row_order_when_unordered_and_server_local_values():
    a = {"cols": [["x", "int4"]], "rows": [["1"], ["2"]], "sqlstate": None, "error": None}
    b = dict(a, rows=[["2"], ["1"]])
    assert replay.answer_key(a, False) == replay.answer_key(b, False)
    assert replay.answer_key(a, True) != replay.answer_key(b, True)
    e1 = {"cols": None, "rows": None, "sqlstate": "42P01", "error": "relation \"t\" does not exist"}
    e2 = dict(e1, error="other words")
    assert replay.answer_key(e1, False) == replay.answer_key(e2, False)
    assert replay.answer_key(None, False) is None


def test_reference_has_no_candidates(tmp_path):
    f = parse_file("t", "CREATE TABLE t(a int); INSERT INTO t VALUES (1),(2); SELECT a FROM t ORDER BY a; SELECT random();")
    replay.run(S, [f], tmp_path, isolate=False)
    assert not any("candidate" in l for l in outcomes(tmp_path))


def writes_of(tmp_path, sql, target):
    replay.run(S, [parse_file("t", sql)], tmp_path, isolate=False)
    return by_sql(outcomes(tmp_path), target)["writes"]


def test_insert_through_a_view_writes_its_table(tmp_path):
    sql = "CREATE TABLE t(a int); CREATE VIEW v AS SELECT * FROM t; INSERT INTO v VALUES (1);"
    assert writes_of(tmp_path, sql, "INSERT INTO v VALUES (1)") == ["public.t", "public.v"]


def test_nested_view_write_reaches_the_table(tmp_path):
    sql = ("CREATE TABLE t(a int); CREATE VIEW v1 AS SELECT * FROM t; CREATE VIEW v2 AS SELECT * FROM v1; "
           "INSERT INTO v2 VALUES (1);")
    assert writes_of(tmp_path, sql, "INSERT INTO v2 VALUES (1)") == ["public.t", "public.v1", "public.v2"]


def test_dropped_view_stops_expanding(tmp_path):
    sql = ("CREATE TABLE t(a int); CREATE VIEW v AS SELECT * FROM t; DROP VIEW v; CREATE TABLE v(a int); "
           "INSERT INTO v VALUES (1);")
    assert writes_of(tmp_path, sql, "INSERT INTO v VALUES (1)") == ["public.v"]


def test_replaced_view_expands_to_new_sources(tmp_path):
    sql = ("CREATE TABLE t(a int); CREATE TABLE u(a int); CREATE VIEW v AS SELECT * FROM t; "
           "CREATE OR REPLACE VIEW v AS SELECT * FROM u; INSERT INTO v VALUES (1);")
    assert writes_of(tmp_path, sql, "INSERT INTO v VALUES (1)") == ["public.u", "public.v"]


def test_recursive_view_expansion_terminates(tmp_path):
    sql = "CREATE RECURSIVE VIEW r(n) AS VALUES (1) UNION ALL SELECT n+1 FROM r WHERE n < 3; UPDATE r SET n = 0;"
    assert "public.r" in writes_of(tmp_path, sql, "UPDATE r SET n = 0")


VIEW = "create view insertconflictv as select * from insertconflict with cascaded check option"
UPSERT = "insert into insertconflictv values (1,'foo') on conflict (f1) do update set f2 = excluded.f2"


def test_view_refused_on_the_product_makes_the_read_a_knock_on(tmp_path, monkeypatch):
    plant(monkeypatch, rewrites={VIEW: "select 1/0"})
    f = parse_file("t", f"create table insertconflict (f1 int primary key, f2 text); {VIEW}; {UPSERT}; "
                        "select * from insertconflict;")
    replay.run(S, [f], tmp_path)
    sel = by_sql(outcomes(tmp_path), "select * from insertconflict")
    assert sel["outcome"] == "drift"
    assert sel["isolated"]["result"] == "knock_on"


# The isolated check, end to end.

SELECT_T = "SELECT a FROM t ORDER BY a"


def test_knock_on_confirmed_alone(tmp_path, monkeypatch):
    plant(monkeypatch, rewrites={INSERT: WRONG})
    f = parse_file("t", f"CREATE TABLE t(a int); {INSERT}; {SELECT_T};")
    replay.run(S, [f], tmp_path)
    lines = outcomes(tmp_path)
    ins, sel = by_sql(lines, INSERT), by_sql(lines, SELECT_T)
    assert sel["outcome"] == "drift"
    assert sel["isolated"]["result"] == "knock_on"
    assert sel["isolated"]["copied"] == ["public.t"]
    assert (sel["root"]["file"], sel["root"]["line"]) == ("t", ins["line"])
    assert sel["reason"] == f"state diverged earlier: public.t at t:{ins['line']}"
    assert ins["outcome"] == "differs" and ins["isolated"]["result"] == "root"


def test_knock_on_after_a_write_whose_output_matched(tmp_path, monkeypatch):
    # A plain INSERT reports "INSERT 0 2" on both sides, so it matches; the
    # stored rows still differ, and the copy step finds and repairs them.
    plant(monkeypatch, rewrites={"INSERT INTO t VALUES (1),(2)": "INSERT INTO t VALUES (1),(3)"})
    f = parse_file("t", f"CREATE TABLE t(a int); INSERT INTO t VALUES (1),(2); {SELECT_T};")
    replay.run(S, [f], tmp_path)
    lines = outcomes(tmp_path)
    sel = by_sql(lines, SELECT_T)
    assert sel["outcome"] == "drift", sel
    ins = by_sql(lines, "INSERT INTO t VALUES (1),(2)")
    assert sel["root"]["line"] == ins["line"]
    # The write that stored other rows is the difference that counts.
    assert ins["outcome"] == "differs"
    assert ins["reason"] == "its output matched, but it stored different rows in public.t"


def test_root_confirmed_alone(tmp_path, monkeypatch):
    plant(monkeypatch, lies={SELECT_T: [["7"]]})
    f = parse_file("t", f"CREATE TABLE t(a int); INSERT INTO t VALUES (1); {SELECT_T};")
    replay.run(S, [f], tmp_path)
    sel = by_sql(outcomes(tmp_path), SELECT_T)
    assert sel["outcome"] == "differs"
    assert sel["isolated"]["result"] == "root"


def test_guard_function_read_is_unverified(tmp_path, monkeypatch):
    plant(monkeypatch, lies={"SELECT f()": [["9"]]})
    f = parse_file("t", "CREATE TABLE t(a int); INSERT INTO t VALUES (1); "
                        "CREATE FUNCTION f() RETURNS bigint LANGUAGE sql AS 'SELECT count(*) FROM t'; SELECT f();")
    replay.run(S, [f], tmp_path)
    sel = by_sql(outcomes(tmp_path), "SELECT f()")
    assert sel["outcome"] == "differs"
    assert sel["isolated"]["result"] == "unverified"


def test_crash_alone_is_unverified(tmp_path, monkeypatch):
    real = replay.execute

    def crashing(conn, stmt, side, **kw):
        if side == "b" and kw.get("alone") and stmt.sql == "SELECT 41 + 1":
            raise replay.psycopg.OperationalError("server closed the connection unexpectedly")
        r = real(conn, stmt, side, **kw)
        if side == "b" and stmt.sql in ("SELECT 41 + 1", "SELECT 2 + 2"):
            r["rows"] = [["0"]]
        return r

    monkeypatch.setattr(replay, "execute", crashing)
    replay.run(S, [parse_file("t", "SELECT 41 + 1; SELECT 2 + 2;")], tmp_path)
    lines = outcomes(tmp_path)
    assert by_sql(lines, "SELECT 41 + 1")["isolated"]["result"] == "unverified"
    assert by_sql(lines, "SELECT 2 + 2")["isolated"]["result"] == "root"


def test_copy_from_in_setup(tmp_path, monkeypatch):
    plant(monkeypatch, lies={"SELECT count(*) FROM t": [["5"]]})
    f = parse_file("t", "CREATE TABLE t(a int);\nCOPY t FROM stdin;\n1\n2\n\\.\nSELECT count(*) FROM t;\n")
    replay.run(S, [f], tmp_path)
    sel = by_sql(outcomes(tmp_path), "SELECT count(*) FROM t")
    assert sel["isolated"]["result"] == "root"
    assert sel["isolated"]["setup"] == 2


def test_copy_many_rows(tmp_path, monkeypatch):
    big = "INSERT INTO t SELECT g FROM generate_series(1, 2000) g"
    plant(monkeypatch, rewrites={big: "INSERT INTO t SELECT g FROM generate_series(1, 1999) g"})
    f = parse_file("t", f"CREATE TABLE t(a int); {big}; SELECT count(*) FROM t;")
    replay.run(S, [f], tmp_path)
    sel = by_sql(outcomes(tmp_path), "SELECT count(*) FROM t")
    assert sel["outcome"] == "drift"
    assert sel["isolated"]["result"] == "knock_on"


def test_reference_stays_clean(tmp_path):
    f = parse_file("t", "CREATE TABLE t(a int); INSERT INTO t VALUES (1),(2); SELECT a FROM t ORDER BY a; SELECT random();")
    replay.run(S, [f], tmp_path)
    lines = outcomes(tmp_path)
    assert not any("isolated" in l for l in lines)
    assert [l["outcome"] for l in lines] == ["match", "match", "match", "noise"]


def test_identical_tables_are_not_copied_on_pg_duckdb():
    # pg_duckdb ran the md5 fingerprint in DuckDB and called identical tables
    # different, so every check copied every table and rewrote its storage.
    from compat import alone
    sides = replay._Sides("pg_duckdb.release", "copycheck", 30000)
    try:
        sides.fresh()
        for side in ("a", "b"):
            c = sides.get(side)
            c.execute("CREATE TABLE t (a INT, b BIGINT, c float8, d timestamptz)")
            # Literal rows: an INSERT ... SELECT would run in DuckDB on side b.
            with c.cursor() as cur:
                cur.executemany("INSERT INTO t VALUES (%s, %s, %s, %s)",
                                [(i // 5, i // 10, i / 3, f"2020-01-01 {i % 24:02}:00:00+00") for i in range(1, 1001)])
        assert alone._copy(sides, ["public.t"]) == []
        sides.get("b").execute("DELETE FROM t WHERE a = 7")
        assert alone._copy(sides, ["public.t"]) == ["public.t"]
    finally:
        sides.drop()


def test_a_check_creates_the_roles_its_setup_uses(tmp_path, monkeypatch):
    # On a fresh server "SET SESSION AUTHORIZATION regress_k1" fails unless the
    # setup creates the role; a role left by the main pass or an earlier check
    # must not make CREATE ROLE fail either.
    q1, q2 = "SELECT a FROM t ORDER BY a", "SELECT a + 1 FROM t ORDER BY 1"
    plant(monkeypatch, lies={q1: [["7"]], q2: [["8"]]})
    f = parse_file("t", "CREATE ROLE regress_k1; CREATE TABLE t(a int); INSERT INTO t VALUES (1); "
                        f"GRANT SELECT ON t TO regress_k1; SET SESSION AUTHORIZATION regress_k1; {q1}; {q2}; "
                        "RESET SESSION AUTHORIZATION;")
    try:
        replay.run(S, [f], tmp_path)
        lines = outcomes(tmp_path)
        for q in (q1, q2):
            iso = by_sql(lines, q)["isolated"]
            assert iso["result"] == "root", iso
    finally:
        from compat import db
        for side in db.SIDES:
            with db.connect(S, side) as c:
                c.execute("DROP ROLE IF EXISTS regress_k1")


def test_dropping_a_database_removes_its_subscriptions():
    # The regression suite's CREATE SUBSCRIPTION blocks DROP DATABASE ... WITH (FORCE).
    from compat import db
    db.drop_db(S, "a", "cmp_a_subtest")  # a leftover from an interrupted run
    db.ensure_db(S, "a", "cmp_a_subtest")
    with db.connect(S, "a", "cmp_a_subtest") as c:
        c.execute("CREATE SUBSCRIPTION regress_sub CONNECTION 'dbname=nowhere' PUBLICATION p WITH (connect = false)")
    db.drop_db(S, "a", "cmp_a_subtest")
    with db.connect(S, "a") as c:
        assert not c.execute("SELECT 1 FROM pg_database WHERE datname = 'cmp_a_subtest'").fetchone()


CTE = "with x as (insert into t values (1) returning a) select a from x"


def test_dropped_cte_rows_are_proven_and_confirmed(tmp_path, monkeypatch):
    from compat import alone, buckets, confirm
    plant(monkeypatch, rewrites={CTE: "select 1 as a"})
    f = parse_file("t", f"create temp table t(a int); {CTE}; select a from t;")
    replay.run(S, [f], tmp_path)
    lines = outcomes(tmp_path)
    n = next(i for i, l in enumerate(lines) if l["sql"] == CTE)
    assert lines[n]["isolated"]["stored"] == "pg_temp.t"
    k = buckets.kind(lines[n])
    b = {"id": "b1", "type": k, "signature": buckets.signature(lines[n], k), "positions": [n],
         "representative": {"file": "t", "line": lines[n]["line"], "sql": CTE, "n": n}}
    _, _, _, ok, why = confirm._once(S, lines, f.statements, [False] * len(lines), alone._index(lines), b,
                                     alone.run_alone)
    assert (ok, why) == (True, "")


def test_insufficient_disk_on_the_product_is_infrastructure(monkeypatch):
    import pytest
    from compat import alone
    from compat.corpus import Stmt
    real = replay.execute

    def full(conn, stmt, side, **kw):
        r = real(conn, stmt, side, **kw)
        if side == "b" and stmt.sql == "SELECT 1":
            r.update(rows=None, sqlstate="XX000", error="Write to tablet t1 rejected. Node n has insufficient disk space")
        return r

    monkeypatch.setattr(replay, "execute", full)
    with pytest.raises(alone.InfrastructureError):
        alone.run_alone(S, [], Stmt("t", 1, "SELECT 1"), [])
