"""The isolated check's pure parts: which earlier statements a difference
needs, and how its isolated answers decide knock-on, root or unverified."""
import pytest

from compat.alone import decide, infrastructure, setup_for
from compat.corpus import Stmt
from compat.replay import answer_key


def line(n, sql, reads=(), writes=(), creates=(), uses=(), session=False, txn=None, state=None, file="f"):
    return {"file": file, "line": n, "sql": sql, "reads": list(reads), "writes": list(writes),
            "creates": list(creates), "uses": list(uses), "session": session, "txn": txn,
            "a": {"sqlstate": state}, "outcome": "match"}


def stmts(lines):
    return [Stmt(l["file"], l["line"], l["sql"]) for l in lines]


def sqls(setup):
    return [s.sql for s in setup]


def test_setup_walks_back_to_writers():
    L = [line(1, "CREATE TABLE t", creates=["public.t"]),
         line(2, "CREATE TABLE u", creates=["public.u"]),
         line(3, "INSERT INTO t", writes=["public.t"]),
         line(4, "INSERT INTO u", writes=["public.u"]),
         line(5, "SELECT FROM t", reads=["public.t"])]
    assert sqls(setup_for(4, L, stmts(L), [False] * 5)) == ["CREATE TABLE t", "INSERT INTO t"]


def test_setup_stops_at_create():
    L = [line(1, "CREATE t 1", creates=["public.t"]), line(2, "INSERT t 1", writes=["public.t"]),
         line(3, "DROP t"), line(4, "CREATE t 2", creates=["public.t"]),
         line(5, "INSERT t 2", writes=["public.t"]), line(6, "SELECT t", reads=["public.t"])]
    assert sqls(setup_for(5, L, stmts(L), [False] * 6)) == ["CREATE t 2", "INSERT t 2"]


def test_setup_skips_statements_postgres_rejected():
    L = [line(1, "CREATE t", creates=["public.t"]), line(2, "INSERT bad", writes=["public.t"], state="23505"),
         line(3, "SELECT t", reads=["public.t"])]
    assert sqls(setup_for(2, L, stmts(L), [False] * 3)) == ["CREATE t"]


def test_setup_keeps_session_and_open_transaction():
    L = [line(1, "CREATE t", creates=["public.t"]), line(2, "SET search_path = public", session=True),
         line(3, "BEGIN", txn=["begin", None]), line(4, "INSERT INTO u", writes=["public.u"]),
         line(5, "SELECT t", reads=["public.t"])]
    assert sqls(setup_for(4, L, stmts(L), [False] * 5)) == ["CREATE t", "SET search_path = public", "BEGIN",
                                                             "INSERT INTO u"]


def test_setup_pulls_functions_and_views_it_uses():
    L = [line(1, "CREATE t", creates=["public.t"]), line(2, "CREATE VIEW v", reads=["public.t"], creates=["public.v"]),
         line(3, "CREATE FUNCTION f", creates=["fn:public.f"]), line(4, "SELECT f() FROM v", reads=["public.v"],
                                                                     uses=["fn:public.f"])]
    assert sqls(setup_for(3, L, stmts(L), [False] * 4)) == ["CREATE t", "CREATE VIEW v", "CREATE FUNCTION f"]


def test_shared_stream_spans_files_but_own_files_do_not():
    L = [line(1, "CREATE t", creates=["public.t"], file="one"), line(1, "SELECT t", reads=["public.t"], file="two")]
    assert sqls(setup_for(1, L, stmts(L), [True, True])) == ["CREATE t"]
    assert sqls(setup_for(1, L, stmts(L), [False, False])) == []


R1 = {"cols": [["n", "int8"]], "rows": [["1"]], "sqlstate": None, "error": None}
R2 = dict(R1, rows=[["2"]])
IN_ORDER = {"sql": "SELECT count(*) FROM t", "akey": answer_key(R1, False)}


def test_decide_table():
    assert decide(IN_ORDER, {"a": R1, "a2": R1, "b": R1, "error": "setup failed on a", "copied": []})["result"] == "unverified"
    assert decide(IN_ORDER, {"a": R1, "a2": R2, "b": R1, "error": None, "copied": []})["result"] == "unverified"
    assert decide(IN_ORDER, {"a": R2, "a2": R2, "b": R2, "error": None, "copied": []})["result"] == "unverified"
    assert decide(IN_ORDER, {"a": R1, "a2": R1, "b": R1, "error": None, "copied": ["public.t"]})["result"] == "knock_on"
    assert decide(IN_ORDER, {"a": R1, "a2": R1, "b": R2, "error": None, "copied": []})["result"] == "root"


def test_infrastructure_messages():
    assert infrastructure("Write to tablet abc rejected. Node xyz has insufficient disk space")
    assert infrastructure("could not extend file: No space left on device")
    assert not infrastructure("relation \"t\" does not exist")
    assert not infrastructure(None)


@pytest.mark.parametrize("alone_out, code", [
    ({"error": "x", "code": "setup_failed"}, "setup_failed"),
    ({"error": "x", "code": "copy_failed"}, "copy_failed"),
    ({"error": "x", "code": "product_crashed"}, "product_crashed"),
    ({"error": "x", "code": "product_timeout"}, "product_timeout"),
    ({"error": "x", "code": "postgres_timeout"}, "postgres_timeout"),
    ({"error": "x", "code": "transient"}, "transient"),
])
def test_decide_carries_the_code(alone_out, code):
    assert decide(IN_ORDER, dict(alone_out, a=R1, a2=R1, b=R1))["code"] == code


def test_postgres_changing_its_answer_is_postgres_changed():
    disagrees = decide(IN_ORDER, {"a": R1, "a2": R2, "b": R1, "error": None, "copied": []})
    changed = decide(IN_ORDER, {"a": R2, "a2": R2, "b": R2, "error": None, "copied": []})
    assert (disagrees["result"], disagrees["code"]) == ("unverified", "postgres_changed")
    assert (changed["result"], changed["code"]) == ("unverified", "postgres_changed")
    assert "code" not in decide(IN_ORDER, {"a": R1, "a2": R1, "b": R2, "error": None, "copied": []})


def test_setup_follows_foreign_keys_to_the_parents_rows():
    L = [line(1, "CREATE parent", creates=["public.p"]),
         line(2, "CREATE child", creates=["public.c"], reads=["public.p"]),
         line(3, "INSERT parent", writes=["public.p"]),
         line(4, "INSERT child", writes=["public.c"]),
         line(5, "SELECT child", reads=["public.c"])]
    assert sqls(setup_for(4, L, stmts(L), [False] * 5)) == ["CREATE parent", "CREATE child", "INSERT parent",
                                                             "INSERT child"]


def test_setup_creates_everything_an_included_statement_writes():
    L = [line(1, "CREATE a", creates=["public.a"]), line(2, "CREATE b", creates=["public.b"]),
         line(3, "INSERT a", writes=["public.a"]), line(4, "TRUNCATE a, b", writes=["public.a", "public.b"]),
         line(5, "SELECT a", reads=["public.a"])]
    assert sqls(setup_for(4, L, stmts(L), [False] * 5)) == ["CREATE a", "CREATE b", "INSERT a", "TRUNCATE a, b"]


def test_setup_includes_a_cursors_declaration_and_its_tables():
    L = [line(1, "CREATE t", creates=["public.t"]), line(2, "INSERT t", writes=["public.t"]),
         line(3, "BEGIN", txn=["begin", None]),
         line(4, "DECLARE c1", creates=["cursor:c1"], reads=["public.t"]),
         line(5, "FETCH c1", uses=["cursor:c1"])]
    assert sqls(setup_for(4, L, stmts(L), [False] * 5)) == ["CREATE t", "INSERT t", "BEGIN", "DECLARE c1"]


# --- Surviving product failures during the isolated checks ---

import json
from types import SimpleNamespace

import psycopg

from compat import alone, db


def _no_sleep(monkeypatch):
    monkeypatch.setattr(alone.time, "sleep", lambda s: None)


def test_reset_waits_for_the_product_to_restart(monkeypatch):
    # Docker restarts a product that dies; the next check waits for it.
    _no_sleep(monkeypatch)
    calls = []

    def drop(subject, side, name):
        calls.append(side)
        if side == "b" and calls.count("b") <= 2:
            raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(db, "drop_db", drop)
    alone._reset(SimpleNamespace(subject="doltgres.release", close=lambda: None,
                                 name=lambda side: "x_alone", get=lambda side: None))
    assert calls.count("b") == 3


def test_reset_that_keeps_failing_is_unverified(monkeypatch):
    # YugabyteDB: DROP DATABASE fails with "Attempted to commit expired transaction".
    _no_sleep(monkeypatch)

    def drop(subject, side, name):
        if side == "b":
            raise psycopg.errors.InternalError_("Attempted to commit expired transaction")

    monkeypatch.setattr(db, "drop_db", drop)
    out = alone.run_alone("yugabyte.release", [], Stmt("f", 1, "SELECT 1"), [])
    assert out["error"].startswith("couldn't reset the product's database")
    assert "expired transaction" in out["error"]
    assert decide({"sql": "SELECT 1", "akey": None}, out)["result"] == "unverified"


def test_reset_failure_on_postgresql_is_raised(monkeypatch):
    # PostgreSQL failing is the harness's problem, never a product's unverified check.
    _no_sleep(monkeypatch)

    def drop(subject, side, name):
        if side == "a":
            raise psycopg.errors.InternalError_("boom")

    monkeypatch.setattr(db, "drop_db", drop)
    with pytest.raises(psycopg.Error):
        alone._reset(SimpleNamespace(subject="yugabyte.release", close=lambda: None,
                                     name=lambda side: "x_alone", get=lambda side: None))


def _ledger(tmp_path, lines):
    d = tmp_path / "s"
    d.mkdir()
    (d / "outcomes.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lines))
    files = [SimpleNamespace(statements=stmts(lines), shared_db=False)]
    return files, d / "outcomes.jsonl"


def _differs(n):
    L = line(n, f"SELECT {n}")
    L.update(outcome="differs", akey=None)
    return L


ROOT = {"a": None, "a2": None, "b": None, "error": "the product's connection dropped", "copied": [], "setup": 0}


def test_check_skips_lines_already_checked(tmp_path, monkeypatch):
    lines = [_differs(1), _differs(2), _differs(3)]
    lines[1]["isolated"] = {"result": "root"}
    files, path = _ledger(tmp_path, lines)
    ran = []
    monkeypatch.setattr(alone, "run_alone", lambda subject, setup, target, *a, **k: ran.append(target.line) or ROOT)
    alone.check("s", files, tmp_path)
    assert ran == [1, 3]
    assert all("isolated" in json.loads(l) for l in path.read_text().splitlines())


def test_check_keeps_finished_checks_when_one_raises(tmp_path, monkeypatch):
    files, path = _ledger(tmp_path, [_differs(1), _differs(2), _differs(3)])

    def run(subject, setup, target, *a, **k):
        if target.line == 2:
            raise RuntimeError("harness bug")
        return ROOT

    monkeypatch.setattr(alone, "run_alone", run)
    before = path.read_bytes()
    with pytest.raises(RuntimeError):
        alone.check("s", files, tmp_path)
    # Part A keeps finished checks in its shard file; the ledger waits for part B.
    header, done = alone.read_shard(alone.shard_path(tmp_path, "s", 1, 0))
    assert list(done) == [0]
    assert path.read_bytes() == before


# --- A knock-on needs a cause: something it depends on diverged earlier ---

ANS = {"cols": [["n", "bigint"]], "rows": [["829"]], "sqlstate": None, "error": None, "nrows": 1}
MATCHES_ALONE = {"a": ANS, "a2": ANS, "b": ANS, "error": None, "copied": ["public.t"], "setup": 2}


def _writer(n, outcome, **kw):
    L = line(n, f"INSERT INTO t VALUES ({n})", writes=["public.t"])
    L.update(outcome=outcome, **kw)
    return L


def _reader(n):
    L = line(n, "SELECT count(*) FROM t", reads=["public.t"])
    L.update(outcome="differs", akey=answer_key(ANS, False))
    return L


def _check(tmp_path, monkeypatch, lines):
    files, path = _ledger(tmp_path, lines)
    monkeypatch.setattr(alone, "run_alone", lambda *a, **k: MATCHES_ALONE)
    alone.check("s", files, tmp_path)
    return [json.loads(l) for l in path.read_text().splitlines()]


def test_matching_alone_with_nothing_diverged_upstream_is_root(tmp_path, monkeypatch):
    # pg_duckdb counted 827 rows of a table both sides built identically.
    # Nothing it depends on diverged and no input differed: it's root.
    monkeypatch.setitem(MATCHES_ALONE, "copied", [])
    out = _check(tmp_path, monkeypatch, [_writer(1, "postgres_executed"), _writer(2, "match"), _reader(3)])
    assert out[2]["isolated"]["result"] == "root"
    assert out[2]["outcome"] == "differs"


def test_blame_skips_writers_that_matched(tmp_path, monkeypatch):
    w1 = _writer(1, "differs")
    w1.update(isolated={"result": "root"})
    out = _check(tmp_path, monkeypatch, [w1, _writer(2, "match"), _reader(3)])
    assert out[2]["isolated"]["result"] == "knock_on"
    assert out[2]["outcome"] == "drift"
    assert out[2]["root"] == {"file": "f", "line": 1, "n": 0}


def test_blame_follows_a_knock_on_chain_to_its_first_cause(tmp_path, monkeypatch):
    w1 = _writer(1, "refused")
    w2 = _writer(2, "drift", root={"file": "f", "line": 1}, via=["public.t"])
    out = _check(tmp_path, monkeypatch, [w1, w2, _reader(3)])
    assert out[2]["root"] == {"file": "f", "line": 1, "n": 0}
    assert out[2]["reason"] == "state diverged earlier: public.t at f:1"


def test_reset_retries_creating_the_products_database(monkeypatch):
    # YugabyteDB drops a database in the background: "Namespace Create Failed:
    # The namespace is in process of deletion" until it's done.
    _no_sleep(monkeypatch)
    monkeypatch.setattr(db, "drop_db", lambda subject, side, name: None)
    opens = []

    def get(side):
        opens.append(side)
        if len(opens) == 1:
            raise psycopg.errors.InternalError_("Namespace Create Failed: The namespace is in process of deletion")

    alone._reset(SimpleNamespace(subject="yugabyte.release", close=lambda: None,
                                 name=lambda side: "x_alone", get=get))
    assert opens == ["b", "b"]


def test_a_knock_on_keeps_what_it_was(tmp_path, monkeypatch):
    w1 = _writer(1, "differs")
    r = _reader(2)
    r["reason"] = "different rows"
    out = _check(tmp_path, monkeypatch, [w1, r])
    assert out[1]["outcome"] == "drift"
    assert out[1]["was"] == {"outcome": "differs", "reason": "different rows"}


def _proof(monkeypatch, culprit_lines):
    """The harness's replay of a setup prefix: the table differs once any of
    culprit_lines has run."""
    calls = []

    def stores(subject, setup, table, timeout_ms=30000):
        calls.append(len(setup))
        return any(st.line in culprit_lines for st in setup)

    monkeypatch.setattr(alone, "_stores_other_rows", stores)
    return calls


def test_a_proven_write_becomes_the_counted_difference(tmp_path, monkeypatch):
    # pg_duckdb's INSERT ... SELECT i/5 ran in DuckDB: "INSERT 0 1000" on both
    # sides, different rows stored. Its readers point at it, and it counts.
    _proof(monkeypatch, {1})
    out = _check(tmp_path, monkeypatch, [_writer(1, "postgres_executed"), _reader(2)])
    assert out[0]["outcome"] == "differs"
    assert out[0]["reason"] == "its output matched, but it stored different rows in public.t"
    assert out[0]["was"]["outcome"] == "postgres_executed"
    assert out[1]["outcome"] == "drift"
    assert out[1]["root"] == {"file": "f", "line": 1, "n": 0}


def test_the_proof_finds_the_write_that_made_the_table_differ(tmp_path, monkeypatch):
    idx = line(3, "CREATE INDEX ti ON t (a)", writes=["public.t"])
    idx.update(outcome="match")
    _proof(monkeypatch, {2})
    out = _check(tmp_path, monkeypatch, [_writer(1, "match"), _writer(2, "match"), idx, _reader(4)])
    assert out[3]["root"] == {"file": "f", "line": 2, "n": 1}
    assert [l["outcome"] for l in out[:3]] == ["match", "differs", "match"]


def test_an_unproven_copy_leaves_the_difference_root(tmp_path, monkeypatch):
    _proof(monkeypatch, set())
    out = _check(tmp_path, monkeypatch, [_writer(1, "match"), _reader(2)])
    assert out[1]["isolated"]["result"] == "root"
    assert out[0]["outcome"] == "match"


def test_the_proof_runs_once_per_write(tmp_path, monkeypatch):
    calls = _proof(monkeypatch, {1})
    _check(tmp_path, monkeypatch, [_writer(1, "match"), _reader(2), _reader(3)])
    assert len(calls) == 1


def test_statements_sharing_a_line_are_told_apart(tmp_path, monkeypatch):
    # "INSERT ...; SELECT ...;" on one line: the root is the INSERT, by position.
    _proof(monkeypatch, {1})
    w, r = _writer(1, "match"), _reader(1)
    out = _check(tmp_path, monkeypatch, [w, r])
    assert out[1]["root"]["n"] == 0
    assert out[0]["outcome"] == "differs"


def test_a_chain_through_an_aborted_transaction_reaches_the_error(tmp_path, monkeypatch):
    # Blocked by the older rule: "current transaction is aborted" on the
    # product, with no root recorded. The root is the statement in that
    # transaction that errored on the product but not on PostgreSQL.
    begin = line(1, "BEGIN", txn=["begin", None])
    bad = _writer(2, "differs")
    bad["a"], bad["b"] = {"sqlstate": None}, {"sqlstate": "XX000"}
    blocked = line(3, "SELECT 1")
    blocked.update(outcome="drift", reason="state diverged earlier: only the subject errored: 25P02",
                   b={"sqlstate": "25P02"})
    target = _reader(4)
    target["candidate"] = {"root": {"file": "f", "line": 3}, "via": ["public.t"]}
    out = _check(tmp_path, monkeypatch, [begin, bad, blocked, target])
    assert out[3]["root"]["n"] == 1


# --- Session history and older incarnations ---

def _sess(n, sql, uses=()):
    return line(n, sql, uses=uses, session=True)


def test_setup_keeps_only_the_last_setting_of_each_variable():
    lines = [_sess(1, "SET search_path = a"), _sess(2, "SET search_path = b"),
             _sess(3, "SET datestyle = 'ISO'"), line(4, "SELECT 1")]
    assert sqls(setup_for(3, lines, stmts(lines), [False] * 4)) == ["SET search_path = b", "SET datestyle = 'ISO'"]


def test_a_reset_role_drops_the_earlier_switch():
    lines = [line(1, "CREATE ROLE r", creates=["role:r"]),
             _sess(2, "SET SESSION AUTHORIZATION r", uses=["role:r"]),
             _sess(3, "RESET SESSION AUTHORIZATION"), line(4, "SELECT 1")]
    assert sqls(setup_for(3, lines, stmts(lines), [False] * 4)) == ["RESET SESSION AUTHORIZATION"]


def test_reset_all_clears_what_came_before():
    lines = [_sess(1, "SET search_path = a"), _sess(2, "RESET ALL"), line(3, "SELECT 1")]
    assert sqls(setup_for(2, lines, stmts(lines), [False] * 3)) == ["RESET ALL"]


def test_set_local_outside_an_open_transaction_is_not_kept():
    lines = [_sess(1, "SET search_path = a"), _sess(2, "SET LOCAL search_path = b"), line(3, "SELECT 1")]
    assert sqls(setup_for(2, lines, stmts(lines), [False] * 3)) == ["SET search_path = a"]


def test_setup_skips_a_write_that_refers_to_an_older_incarnation():
    # GRANT on a table later dropped and created again: in the setup that
    # older table never exists, so the GRANT would fail.
    lines = [line(1, "CREATE ROLE r", creates=["role:r"]),
             line(2, "CREATE TABLE t (a int)", creates=["public.t"]),
             line(3, "GRANT SELECT ON t TO r", reads=["public.t"], writes=["role:r"]),
             line(4, "DROP TABLE t"),
             line(5, "CREATE TABLE t (a int)", creates=["public.t"]),
             line(6, "SELECT 1", uses=["role:r"], reads=["public.t"])]
    assert sqls(setup_for(5, lines, stmts(lines), [False] * 6)) == ["CREATE ROLE r", "CREATE TABLE t (a int)"]


def test_a_proven_write_records_why_and_is_not_checked_again(tmp_path, monkeypatch):
    _proof(monkeypatch, {1})
    files, path = _ledger(tmp_path, [_writer(1, "postgres_executed"), _reader(2)])
    ran = []

    def run(subject, setup, target, *a, **k):
        ran.append(target.line)
        return MATCHES_ALONE

    monkeypatch.setattr(alone, "run_alone", run)
    alone.check("s", files, tmp_path)
    out = [json.loads(l) for l in path.read_text().splitlines()]
    assert out[0]["isolated"]["result"] == "root"
    assert "stored different rows" in out[0]["isolated"]["why"]
    ran.clear()
    alone.check("s", files, tmp_path)  # a resumed run
    assert ran == []


def test_a_full_disk_while_resetting_is_infrastructure(monkeypatch):
    # YugabyteDB out of disk fails the reset's CREATE DATABASE: the run stops instead of
    # recording the check as transient.
    _no_sleep(monkeypatch)

    def drop(subject, side, name):
        if side == "b":
            raise psycopg.errors.InternalError_("Write to tablet t rejected. Node n has insufficient disk space")

    monkeypatch.setattr(db, "drop_db", drop)
    with pytest.raises(alone.InfrastructureError):
        alone.run_alone("yugabyte.release", [], Stmt("f", 1, "SELECT 1"), [])
