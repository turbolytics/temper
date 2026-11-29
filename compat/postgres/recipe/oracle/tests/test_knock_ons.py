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
