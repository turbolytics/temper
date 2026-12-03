from compat.db import SUBJECTS


def test_pg_duckdb_side_b_forces_duckdb():
    s = SUBJECTS["pg_duckdb.release"]
    assert s.setup_b == ["SET duckdb.force_execution = true"]
    assert s.engine_check == "duckdb"
    assert len({s.host_a, s.host_a2, s.host_b}) == 3  # one server per side


def test_reference_sides_are_three_servers():
    # Roles and tablespaces are server-wide: sides sharing a server interfere.
    s = SUBJECTS["postgres.reference"]
    assert len({s.host_a, s.host_a2, s.host_b}) == 3
    assert s.setup_b == [] and s.engine_check is None


def test_connect_reaches_every_side():
    from compat.db import connect
    for subject in SUBJECTS:
        for side in ("a", "a2", "b"):
            with connect(subject, side) as c:
                assert c.execute("SELECT 1").fetchone() == (1,)


def test_side_b_of_pg_duckdb_has_force_execution_on():
    from compat.db import connect
    with connect("pg_duckdb.release", "b") as c:
        assert c.execute("SHOW duckdb.force_execution").fetchone()[0] == "on"
    with connect("pg_duckdb.release", "a") as c:
        assert c.execute("SHOW duckdb.force_execution").fetchone()[0] == "off"


def test_doltgres_runs_against_its_own_postgres_servers():
    # Fresh reference servers: roles left by another subject's run would
    # make sides a and a2 disagree with a fresh Doltgres.
    s = SUBJECTS["doltgres.release"]
    assert len({s.host_a, s.host_a2, s.host_b}) == 3
    assert s.host_b == "doltgres"
    assert {s.host_a, s.host_a2}.isdisjoint({SUBJECTS["postgres.reference"].host_a, SUBJECTS["postgres.reference"].host_a2})
    assert s.engine_check is None


def test_doltgres_sessions_use_a_zone_it_knows_on_every_side():
    # Doltgres rejects PST8PDT. All three sides use America/Los_Angeles,
    # which has PST8PDT's current rules, so the comparison stays fair.
    from compat.replay import session_for
    for side in ("a", "a2", "b"):
        assert "SET TimeZone = 'America/Los_Angeles'" in session_for("doltgres.release")
    assert "SET TimeZone = 'PST8PDT'" in session_for("pg_duckdb.release")


def test_doltgres_has_a_client_side_timeout():
    # Doltgres ignores statement_timeout and cancel requests.
    assert SUBJECTS["doltgres.release"].client_timeout_s == 30
    assert SUBJECTS["pg_duckdb.release"].client_timeout_s == 0


def test_drop_db_works_without_with_force():
    from compat.db import connect, drop_db, host, USER, PASSWORD
    import psycopg
    from compat import db
    with connect("doltgres.release", "b", "cmp_b_dropme") as c:
        c.execute("SELECT 1")
    drop_db("doltgres.release", "b", "cmp_b_dropme")
    with psycopg.connect(host=host("doltgres.release", "b"), user=USER, password=PASSWORD,
                         dbname="postgres", autocommit=True) as c:
        assert c.execute("SELECT 1 FROM pg_database WHERE datname = 'cmp_b_dropme'").fetchone() is None


def test_every_subject_has_a_topology_in_the_scenario():
    # temper runs a subject only when the scenario names its containers.
    import yaml
    from compat.subjects import SCENARIO_HEAD
    topology = yaml.safe_load(SCENARIO_HEAD.split("covers:")[0] + "\n")[0]["subjects"]
    for subject, s in SUBJECTS.items():
        if subject.endswith(".control"):
            continue  # the control runs on its subject's containers
        if subject.endswith(".base"):
            continue  # a base release runs only inside oracle inherit, on its own containers
        assert subject in topology, f"{subject} has no topology in the compat scenario"
        for host in (s.host_a, s.host_a2, s.host_b):
            assert host in topology[subject], f"{subject}: {host} is not started"


def test_doltgres_reconnects_for_up_to_ten_minutes():
    # A statement Doltgres keeps running after the harness drops it can leave
    # the server unresponsive for minutes. 90 seconds ended a run at 16,077
    # statements.
    from compat.replay import reconnect_wait_s
    assert reconnect_wait_s("doltgres.release") == 600
    assert reconnect_wait_s("pg_duckdb.release") == 90


def test_yugabyte_side_b_listens_on_its_own_port():
    # YugabyteDB's SQL port is 5433. Every other server listens on 5432.
    s = SUBJECTS["yugabyte.release"]
    assert s.host_b == "yugabyte" and s.port_b == 5433
    assert len({s.host_a, s.host_a2, s.host_b}) == 3
    assert {s.host_a, s.host_a2}.isdisjoint({SUBJECTS["postgres.reference"].host_a, SUBJECTS["postgres.reference"].host_a2})
    assert all(SUBJECTS[k].port_b == 5432 for k in SUBJECTS if k != "yugabyte.release")
    assert s.engine_check is None and s.session == ()


def test_port_is_side_b_only():
    from compat.db import port
    assert port("yugabyte.release", "b") == 5433
    assert port("yugabyte.release", "a") == 5432
    assert port("yugabyte.release", "a2") == 5432


def test_yugabyte_has_a_client_side_timeout():
    # The harness sets no statement_timeout. A statement a distributed server
    # never answers would otherwise stop the run.
    assert SUBJECTS["yugabyte.release"].client_timeout_s == 120


def test_a_new_database_writes_almost_no_wal():
    # CREATE DATABASE's default strategy since PostgreSQL 15 copies the template
    # into the WAL; on parallel stacks the WAL filled the Docker disk (2026-12-02).
    import psycopg
    from compat import db
    S = "postgres.reference"
    with psycopg.connect(host=db.host(S, "a"), port=db.port(S, "a"), user=db.USER, password=db.PASSWORD,
                         dbname="postgres", autocommit=True) as c:
        db.drop_db(S, "a", "wal_probe")
        before = c.execute("SELECT pg_current_wal_lsn()").fetchone()[0]
        db.ensure_db(S, "a", "wal_probe")
        grew = c.execute("SELECT pg_current_wal_lsn() - %s::pg_lsn", (before,)).fetchone()[0]
        db.drop_db(S, "a", "wal_probe")
    assert grew < 1024 * 1024


def test_a_server_without_strategy_gets_a_plain_create():
    from compat import db
    S = "doltgres.release"
    db.drop_db(S, "b", "strategy_probe")
    db.ensure_db(S, "b", "strategy_probe")
    db.drop_db(S, "b", "strategy_probe")
    assert db._FILE_COPY[(db.host(S, "b"), db.port(S, "b"))] is False
