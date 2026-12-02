"""The pool of fresh databases that isolated checks take from, against real
postgres.reference servers unless a test replaces how databases are made."""
import psycopg
import pytest

from compat import alone, db, replay
from compat.corpus import Stmt
from compat.pool import Pool

S = "postgres.reference"


def _names(side):
    with psycopg.connect(host=db.host(S, side), port=db.port(S, side), user=db.USER, password=db.PASSWORD,
                         dbname="postgres", autocommit=True) as c:
        return [r[0] for r in c.execute("SELECT datname FROM pg_database").fetchall()]


def _user_tables(side, dbname):
    with psycopg.connect(host=db.host(S, side), port=db.port(S, side), user=db.USER, password=db.PASSWORD,
                         dbname=dbname, autocommit=True) as c:
        return c.execute("SELECT count(*) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"
                         ).fetchone()[0]


def test_take_gives_an_empty_database_on_every_side():
    with Pool(S) as p:
        name = p.take()
        for side in db.SIDES:
            full = f"{db.base_db(S, side)}_{name}"
            assert full in _names(side)
            assert _user_tables(side, full) == 0
        p.done(name)


def test_no_name_is_handed_out_twice():
    seen = []
    with Pool(S) as p:
        for _ in range(6):
            seen.append(p.take())
            p.done(seen[-1])
    assert len(set(seen)) == 6


def test_close_drops_every_pool_database():
    p = Pool(S)
    p.done(p.take())
    p.take()  # taken and never handed back
    p.close()
    for side in db.SIDES:
        assert [n for n in _names(side) if p.prefix in n] == []


def test_take_gives_up_with_transient(monkeypatch):
    monkeypatch.setattr(replay, "reconnect_wait_s", lambda subject: 1)

    def create(subject, name):
        raise psycopg.OperationalError("connection refused")

    with Pool(S, create=create) as p:
        with pytest.raises(alone._Unverified) as e:
            p.take()
    assert e.value.code == "transient"


def test_take_raises_infrastructure_for_a_full_disk():
    def create(subject, name):
        raise psycopg.errors.InternalError_("Node n has insufficient disk space")

    with Pool(S, create=create) as p:
        with pytest.raises(alone.InfrastructureError):
            p.take()


def test_run_alone_with_a_pool_matches_without():
    setup = [Stmt("t", 1, "CREATE TABLE t(a int)"), Stmt("t", 2, "INSERT INTO t VALUES (1), (2)")]
    target = Stmt("t", 3, "SELECT a FROM t ORDER BY a")
    plain = alone.run_alone(S, setup, target, ["public.t"])
    with Pool(S) as p:
        pooled = alone.run_alone(S, setup, target, ["public.t"], pool=p)
    assert plain["error"] is None and pooled["error"] is None
    assert [pooled[s] for s in db.SIDES] == [plain[s] for s in db.SIDES]


@pytest.mark.parametrize("subject, env, want", [
    ("postgres.reference", None, True),
    ("yugabyte.release", None, False),   # background creates slow its checks down (measured 2026-12-02)
    ("yugabyte.release", "1", True),
    ("postgres.reference", "0", False),
])
def test_whether_a_subject_uses_the_pool(monkeypatch, subject, env, want):
    from compat.pool import wanted
    if env is None:
        monkeypatch.delenv("POOL", raising=False)
    else:
        monkeypatch.setenv("POOL", env)
    assert wanted(subject) is want


def test_take_raises_a_creator_s_unexpected_error_instead_of_hanging():
    def create(subject, name):
        raise RuntimeError("a bug in create")

    import threading
    p = Pool(S, create=create)
    got = []
    t = threading.Thread(target=lambda: got.append(_raised(p.take)), daemon=True)
    t.start()
    t.join(10)
    assert got and isinstance(got[0], RuntimeError) and "a bug in create" in str(got[0])
    p.close()


def _raised(fn):
    try:
        fn()
    except Exception as e:
        return e
    return None
