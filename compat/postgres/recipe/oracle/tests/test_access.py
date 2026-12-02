"""What each statement reads and writes, from its parse tree."""
from compat.access import access

P = ["public"]
B = {"length", "count", "generate_series", "nextval", "setval"}


def a(sql, path=P):
    return access(sql, path, builtins=B)


def test_select_reads():
    r = a("SELECT a FROM t JOIN s.u ON true")
    assert r.reads == {"public.t", "s.u"}
    assert r.writes == set()


def test_insert_select():
    r = a("INSERT INTO t2 SELECT * FROM t")
    assert r.writes == {"public.t2"}
    assert r.reads == {"public.t"}


def test_update_from():
    r = a("UPDATE t SET a = 1 FROM u WHERE t.a = u.a")
    assert r.writes == {"public.t"}
    assert "public.u" in r.reads


def test_cte_write():
    r = a("WITH x AS (INSERT INTO t VALUES (1) RETURNING *) SELECT * FROM x")
    assert r.writes == {"public.t"}
    assert "public.x" not in r.reads


def test_ctas():
    r = a("CREATE TABLE t2 AS SELECT * FROM t")
    assert r.creates == {"public.t2"}
    assert r.writes == {"public.t2"}
    assert r.reads == {"public.t"}


def test_view():
    r = a("CREATE VIEW v AS SELECT * FROM t")
    assert r.creates == {"public.v"}
    assert r.view_sources == {"public.v": {"public.t"}}


def test_drop_truncate():
    assert a("DROP TABLE t").drops == {"public.t"}
    r = a("TRUNCATE u")
    assert r.truncates == {"public.u"}
    assert r.writes == {"public.u"}


def test_sequence():
    assert a("SELECT nextval('s')").writes == {"public.s"}


def test_serial_insert():
    assert a("INSERT INTO t DEFAULT VALUES").writes == {"public.t"}


def test_search_path():
    assert a("SELECT * FROM t", ["s", "public"]).reads == {"s.t"}
    r = a("SET search_path = s, public")
    assert r.search_path == ["s", "public"]
    assert r.session is True


def test_temp_table():
    assert a("CREATE TEMP TABLE tt (a int)").creates == {"pg_temp.tt"}


def test_txn():
    assert a("BEGIN").txn == ("begin", None)
    assert a("SAVEPOINT p").txn == ("savepoint", "p")
    assert a("ROLLBACK TO SAVEPOINT p").txn == ("rollback_to", "p")
    assert a("COMMIT").txn == ("commit", None)


def test_functions_and_types():
    assert a("CREATE FUNCTION f() RETURNS int LANGUAGE sql AS 'SELECT 1'").creates == {"fn:public.f"}
    r = a("SELECT f(), 1::mytype")
    assert r.uses == {"fn:public.f", "type:public.mytype"}
    assert r.known is False


def test_builtin_call_is_known():
    r = a("SELECT length('x') FROM t")
    assert r.known is True
    assert r.uses == set()


def test_unparsable():
    r = a("NOT SQL")
    assert (r.reads, r.writes, r.creates, r.drops, r.uses) == (set(), set(), set(), set(), set())
    assert r.known is False


# Review Focus 1 and 2: names resolve the same way in reads and writes.
def test_qualified_and_temp_names_match():
    assert a("INSERT INTO pg_temp.tt VALUES (1)").writes == {"pg_temp.tt"}
    assert a("SELECT * FROM public.t").reads == {"public.t"}
    assert a("SELECT setval('s.q', 5)").writes == {"s.q"}


def test_unqualified_name_finds_the_sessions_temp_table():
    assert access("SELECT * FROM tt", P, temps={"tt"}, builtins=B).reads == {"pg_temp.tt"}


def test_drops_of_other_objects_are_ignored():
    # DROP CAST names types, not relations; only relation drops are tracked.
    assert a("DROP CAST (text AS mytype)").drops == set()
    assert a("DROP INDEX i").drops == {"public.i"}


def test_schemas_are_tracked():
    assert a("CREATE SCHEMA s").creates == {"schema:s"}
    assert a("DROP SCHEMA s CASCADE").drops == {"schema:s"}
    r = a("CREATE TABLE s.t (a int)")
    assert "schema:s" in r.uses
    assert "schema:s" in a("SELECT * FROM t", ["s", "public"]).uses
    assert not any(u.startswith("schema:") for u in a("SELECT * FROM t").uses)


def test_cursors_are_tracked():
    r = a("DECLARE c1 CURSOR FOR SELECT * FROM t")
    assert r.creates == {"cursor:c1"} and r.reads == {"public.t"}
    assert a("FETCH 2 FROM c1").uses == {"cursor:c1"}
    assert a("DELETE FROM t WHERE CURRENT OF c1").uses == {"cursor:c1"}
    assert a("CLOSE c1").uses == {"cursor:c1"}


# --- Roles are server-wide objects a setup must create first ---

def test_create_role_creates_it():
    assert a("CREATE ROLE regress_alice").creates == {"role:regress_alice"}
    assert a("CREATE USER regress_bob").creates == {"role:regress_bob"}


def test_switching_role_uses_it():
    assert "role:regress_alice" in a("SET SESSION AUTHORIZATION regress_alice").uses
    assert "role:regress_bob" in a("SET ROLE regress_bob").uses
    assert not any(u.startswith("role:") for u in a("SET ROLE NONE").uses)
    assert not any(u.startswith("role:") for u in a("RESET SESSION AUTHORIZATION").uses)


def test_grants_change_the_grantee():
    acc = a("GRANT SELECT ON t TO regress_alice, PUBLIC")
    assert "role:regress_alice" in acc.writes
    assert not any("public" == x.split(":")[-1] for x in acc.writes if x.startswith("role:"))
    acc = a("GRANT regress_admin TO regress_bob")
    assert "role:regress_bob" in acc.writes and "role:regress_admin" in acc.uses


def test_ownership_and_policies_use_the_role():
    assert "role:regress_alice" in a("ALTER TABLE t OWNER TO regress_alice").uses
    assert "role:regress_bob" in a("CREATE POLICY p ON t TO regress_bob USING (true)").uses
    assert "role:regress_bob" in a("ALTER ROLE regress_bob SET work_mem = '1MB'").writes


def test_drop_role_drops_it():
    assert a("DROP ROLE IF EXISTS regress_alice, regress_bob").drops == {"role:regress_alice", "role:regress_bob"}


def test_grants_use_their_objects():
    assert "schema:s1" in a("REVOKE USAGE ON SCHEMA s1 FROM regress_r").uses
    assert "fdw:foo" in a("GRANT USAGE ON FOREIGN DATA WRAPPER foo TO regress_r").uses
    assert "server:s" in a("GRANT USAGE ON FOREIGN SERVER s TO regress_r").uses


def test_foreign_data_wrappers_and_servers():
    assert a("CREATE FOREIGN DATA WRAPPER foo").creates == {"fdw:foo"}
    acc = a("CREATE SERVER s FOREIGN DATA WRAPPER foo")
    assert acc.creates == {"server:s"} and "fdw:foo" in acc.uses
    assert a("DROP FOREIGN DATA WRAPPER foo").drops == {"fdw:foo"}
    assert a("DROP SERVER s").drops == {"server:s"}


def test_create_view_records_its_sources_as_a_plain_view():
    acc = a("CREATE VIEW v AS SELECT * FROM t")
    assert acc.views == {"public.v": {"public.t"}}


def test_matview_is_not_a_plain_view():
    acc = a("CREATE MATERIALIZED VIEW m AS SELECT * FROM t")
    assert acc.views == {}
