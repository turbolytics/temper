"""Which objects a non-matching write diverged, and which later statements touch them."""
from compat.access import access
from compat.graph import Diverged

B = {"count", "length"}


def acc(sql):
    return access(sql, ["public"], builtins=B)


def at(line):
    return {"file": "f", "line": line}


def step(g, sql, outcome="match", line=1):
    g.after(acc(sql), at(line), outcome)


def test_differing_write_diverges():
    g = Diverged()
    step(g, "INSERT INTO t VALUES (1)", "differs", 3)
    assert g.touched(acc("SELECT * FROM t")) == {"public.t": at(3)}


def test_matching_write_does_not_diverge():
    g = Diverged()
    step(g, "INSERT INTO t VALUES (1)", "match", 3)
    assert g.touched(acc("SELECT * FROM t")) == {}


def test_untouched_table():
    g = Diverged()
    step(g, "INSERT INTO t VALUES (1)", "differs", 3)
    assert g.touched(acc("SELECT * FROM u")) == {}


def test_propagation():
    g = Diverged()
    step(g, "INSERT INTO t VALUES (1)", "differs", 3)
    step(g, "CREATE TABLE t2 AS SELECT * FROM t", "match", 5)
    assert g.touched(acc("SELECT * FROM t2")) == {"public.t2": at(3)}


def test_view_expands():
    g = Diverged()
    step(g, "INSERT INTO t VALUES (1)", "differs", 3)
    step(g, "CREATE VIEW v AS SELECT * FROM t", "match", 4)
    assert "public.t" in g.touched(acc("SELECT * FROM v"))


def test_recovery():
    g = Diverged()
    step(g, "INSERT INTO t VALUES (1)", "differs", 3)
    step(g, "DROP TABLE t", "match", 4)
    step(g, "CREATE TABLE t (a int)", "match", 5)
    assert g.touched(acc("SELECT * FROM t")) == {}


def test_truncate_recovers():
    g = Diverged()
    step(g, "INSERT INTO t VALUES (1)", "differs", 3)
    step(g, "TRUNCATE t", "match", 4)
    assert g.touched(acc("SELECT * FROM t")) == {}


def test_rollback_undoes():
    g = Diverged()
    step(g, "BEGIN")
    step(g, "INSERT INTO t VALUES (1)", "differs", 3)
    step(g, "ROLLBACK")
    assert g.touched(acc("SELECT * FROM t")) == {}


def test_commit_keeps():
    g = Diverged()
    step(g, "BEGIN")
    step(g, "INSERT INTO t VALUES (1)", "differs", 3)
    step(g, "COMMIT")
    assert g.touched(acc("SELECT * FROM t")) == {"public.t": at(3)}


def test_rollback_to_savepoint():
    g = Diverged()
    step(g, "BEGIN")
    step(g, "INSERT INTO t VALUES (1)", "differs", 3)
    step(g, "SAVEPOINT p")
    step(g, "INSERT INTO u VALUES (1)", "differs", 5)
    step(g, "ROLLBACK TO SAVEPOINT p")
    assert set(g.objects()) == {"public.t"}


def test_unknown_does_not_diverge():
    g = Diverged()
    step(g, "SELECT f()", "differs", 3)
    assert g.objects() == {}


def test_refused_write_diverges_and_timeout_too():
    g = Diverged()
    step(g, "ALTER TABLE t ADD COLUMN b int", "refused", 3)
    step(g, "INSERT INTO u VALUES (1)", "timeout", 4)
    assert set(g.objects()) == {"public.t", "public.u"}
