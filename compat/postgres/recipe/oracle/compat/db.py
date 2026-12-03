"""Where each side of a comparison runs.

Side "a" is PostgreSQL. Side "a2" is PostgreSQL again: the negative control,
so a statement whose result changes from run to run (random(), now()) is
seen and dropped. Side "b" is the subject.
"""
from dataclasses import dataclass, field

import psycopg
import psycopg.sql

USER, PASSWORD = "postgres", "postgres"


@dataclass(frozen=True)
class Subject:
    host_a: str
    host_a2: str
    host_b: str
    db_a: str
    db_a2: str
    db_b: str
    # Run on every new side-b session, and again after RESET ALL / DISCARD ALL.
    setup_b: list = field(default_factory=list)
    # "duckdb": a query only counts when EXPLAIN shows DuckDB ran it.
    # "clickhouse": a query only counts when EXPLAIN shows a Foreign Scan, and
    # a write only when its target is a foreign table.
    # "probe-only": run the probe and the table-less rewrite but never skip a
    # statement: the control that runs pg_duckdb's code paths against itself.
    engine_check: str | None = None
    # Session settings for every side, in place of pg_regress's when given.
    session: tuple = ()
    # Seconds before the harness drops a side-b connection that hasn't
    # answered, for a server that ignores statement_timeout and cancels.
    client_timeout_s: float = 0
    # Side b's port. YugabyteDB's SQL port is 5433.
    port_b: int = 5432
    # Side b's tables are mirrored into ClickHouse behind foreign tables
    # (compat/mirror.py), for a product that only runs queries on those.
    mirror: bool = False
    # Isolated checks take databases from a warm pool (compat/pool.py). Off
    # for a server whose background creates slow the checks down.
    pool: bool = True


# Doltgres rejects PST8PDT, the zone pg_regress sets. America/Los_Angeles has
# PST8PDT's current rules, and every side gets it, so the comparison is fair.
DOLTGRES_SESSION = (
    "SET TimeZone = 'America/Los_Angeles'",
    "SET DateStyle = 'Postgres, MDY'",
    "SET extra_float_digits = 3",
)

SUBJECTS = {
    # One server per side: roles and tablespaces are server-wide.
    "postgres.reference": Subject("reference", "reference_a2", "reference_b", "cmp_a", "cmp_a2", "cmp_b"),
    "pg_duckdb.release": Subject(
        "pg_duckdb_a", "pg_duckdb_a2", "pg_duckdb", "cmp_a", "cmp_a2", "cmp_b",
        setup_b=["SET duckdb.force_execution = true"], engine_check="duckdb",
    ),
    # pg_duckdb against itself, DuckDB off on every side, with the probe and
    # the rewrite on: any difference is the harness's, never pg_duckdb's.
    "pg_duckdb.control": Subject(
        "pg_duckdb_a", "pg_duckdb_a2", "pg_duckdb", "cmp_a", "cmp_a2", "cmp_b", engine_check="probe-only",
    ),
    # Doltgres is its own server. Its sides a and a2 are fresh PostgreSQL
    # servers, because roles another subject's run leaves are server-wide.
    "doltgres.release": Subject(
        "doltgres_ref_a", "doltgres_ref_a2", "doltgres", "cmp_a", "cmp_a2", "cmp_b",
        session=DOLTGRES_SESSION, client_timeout_s=30,
    ),
    # YugabyteDB is its own server, on its own port, with fresh PostgreSQL
    # servers for sides a and a2. The harness sets no statement_timeout, so
    # the client timeout keeps a statement it never answers from stopping
    # the run.
    "yugabyte.release": Subject(
        "yugabyte_ref_a", "yugabyte_ref_a2", "yugabyte", "cmp_a", "cmp_a2", "cmp_b",
        client_timeout_s=120, port_b=5433,
        # Measured 2026-12-02: creating databases while a check runs DDL made
        # 25 checks take 163-363 s instead of 112 s, and concurrent creates
        # fail with "Keyspace ... already exists".
        pool=False,
    ),
    # pg_clickhouse only runs a query that reads a foreign table, so side b
    # mirrors each table the corpus creates into ClickHouse. Sides a and a2
    # are the same image with ordinary tables.
    "pg_clickhouse.release": Subject(
        "pg_clickhouse_a", "pg_clickhouse_a2", "pg_clickhouse", "cmp_a", "cmp_a2", "cmp_b",
        engine_check="clickhouse", mirror=True,
    ),
    # The image against itself with mirroring off: any difference is the
    # harness's or the image's PostgreSQL build's, never ClickHouse's.
    "pg_clickhouse.control": Subject(
        "pg_clickhouse_a", "pg_clickhouse_a2", "pg_clickhouse", "cmp_a", "cmp_a2", "cmp_b",
    ),
    # A product's base PostgreSQL release, stock (subjects.BASES). It runs only
    # inside oracle inherit, never in the replay scenario.
    "postgres15.base": Subject("reference", "reference_a2", "pg15", "cmp_a", "cmp_a2", "cmp_b"),
}

SIDES = ("a", "a2", "b")


def host(subject: str, side: str) -> str:
    s = SUBJECTS[subject]
    return {"a": s.host_a, "a2": s.host_a2, "b": s.host_b}[side]


def port(subject: str, side: str) -> int:
    return SUBJECTS[subject].port_b if side == "b" else 5432


def base_db(subject: str, side: str) -> str:
    s = SUBJECTS[subject]
    return {"a": s.db_a, "a2": s.db_a2, "b": s.db_b}[side]


def setup(subject: str, side: str) -> list:
    return list(SUBJECTS[subject].setup_b) if side == "b" else []


_FILE_COPY = {}  # (host, port) -> whether the server takes CREATE DATABASE ... STRATEGY FILE_COPY


def ensure_db(subject: str, side: str, dbname: str) -> None:
    """Create dbname on that side's server when it doesn't exist. Since
    PostgreSQL 15, CREATE DATABASE copies the template into the WAL; the
    checks create databases faster than checkpoints recycle it, which filled
    the Docker disk. STRATEGY FILE_COPY copies the files instead, and gives
    the same database. A server that doesn't take it gets a plain CREATE."""
    server = (host(subject, side), port(subject, side))
    with psycopg.connect(host=server[0], port=server[1], user=USER, password=PASSWORD,
                         dbname="postgres", autocommit=True) as c:
        if c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)).fetchone():
            return
        if _FILE_COPY.get(server, True):
            try:
                c.execute(f'CREATE DATABASE "{dbname}" STRATEGY FILE_COPY')
                _FILE_COPY[server] = True
                return
            except psycopg.Error as e:
                # Doltgres: "STRATEGY clause is not yet supported"; others refuse the syntax.
                if not (isinstance(e, (psycopg.errors.SyntaxError, psycopg.errors.FeatureNotSupported))
                        or "strategy" in str(e).lower()):
                    raise
                _FILE_COPY[server] = False
        c.execute(f'CREATE DATABASE "{dbname}"')


def _drop_subscriptions(subject: str, side: str, dbname: str) -> None:
    """A subscription blocks DROP DATABASE even WITH (FORCE). Detach it from
    its replication slot first, so dropping it doesn't need the publisher."""
    with psycopg.connect(host=host(subject, side), port=port(subject, side), user=USER, password=PASSWORD,
                         dbname=dbname, autocommit=True) as c:
        for (name,) in c.execute("SELECT subname FROM pg_subscription s JOIN pg_database d ON d.oid = s.subdbid "
                                 "WHERE d.datname = current_database()").fetchall():
            ident = psycopg.sql.Identifier(name)
            c.execute(psycopg.sql.SQL("ALTER SUBSCRIPTION {} DISABLE").format(ident))
            c.execute(psycopg.sql.SQL("ALTER SUBSCRIPTION {} SET (slot_name = NONE)").format(ident))
            c.execute(psycopg.sql.SQL("DROP SUBSCRIPTION {}").format(ident))


def drop_db(subject: str, side: str, dbname: str) -> None:
    try:
        _drop_db(subject, side, dbname)
    except psycopg.errors.ObjectInUse as e:
        if "subscription" not in str(e):
            raise
        _drop_subscriptions(subject, side, dbname)
        _drop_db(subject, side, dbname)


def _drop_db(subject: str, side: str, dbname: str) -> None:
    with psycopg.connect(host=host(subject, side), port=port(subject, side), user=USER, password=PASSWORD,
                         dbname="postgres", autocommit=True) as c:
        try:
            c.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
        except psycopg.errors.FeatureNotSupported:
            # Doltgres has no WITH (FORCE). The harness closes its sessions first.
            c.execute(f'DROP DATABASE IF EXISTS "{dbname}"')
        except psycopg.Error as e:
            if "not yet supported" not in str(e):
                raise
            c.execute(f'DROP DATABASE IF EXISTS "{dbname}"')


def connect(subject: str, side: str, dbname: str | None = None) -> psycopg.Connection:
    """An autocommit session on one side, with that side's setup applied."""
    if side not in SIDES:
        raise ValueError(f"side {side!r} is not one of {SIDES}")
    dbname = dbname or base_db(subject, side)
    ensure_db(subject, side, dbname)
    conn = psycopg.connect(host=host(subject, side), port=port(subject, side), user=USER, password=PASSWORD,
                           dbname=dbname, autocommit=True)
    for stmt in setup(subject, side):
        conn.execute(stmt)
    return conn
