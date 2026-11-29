"""The isolated check's pure parts: which earlier statements a difference
needs, and how its isolated answers decide knock-on, root or unverified."""
from compat.alone import decide, setup_for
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
