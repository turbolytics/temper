"""Replay the corpus on PostgreSQL (side a), PostgreSQL again (side a2, the
negative control) and the subject (side b), and compare.

    oracle replay SUBJECT [LEDGER]    writes LEDGER/SUBJECT/outcomes.jsonl

One line per statement, with one outcome:
  match              same rows (order compared only under a top-level ORDER BY),
                     same column names and types; or the same SQLSTATE on both
  differs            both answered differently, or only one errored
  refused            the subject errors with "not supported" where PostgreSQL ran it
  documented         a difference the subject's docs already list
  postgres_executed  the subject handed the statement to PostgreSQL (its own engine never ran it)
  crash              the subject's connection dropped
  noise              side a and side a2 differ: the result changes run to run
"""
import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
from pathlib import Path

import psycopg
from psycopg.adapt import Loader

from compat import db, documented, mirror as mirroring
from compat.access import access
from compat.graph import Diverged
from compat.tag import is_query, ordered, plan_dependent, tag

SESSION = [
    # pg_regress's settings, so regression statements mean what they were written for.
    "SET TimeZone = 'PST8PDT'",
    "SET DateStyle = 'Postgres, MDY'",
    "SET extra_float_digits = 3",
]
MAX_ROWS = 100000     # rows compared per statement; a result this long is "truncated"
KEEP_ROWS = 20        # rows kept in the ledger
REFUSED = re.compile(r"not (yet )?supported|unsupported|not implemented", re.I)
# A session-state change the subject refused can make later statements differ.
# Postgres failing on an object the subject has (or the reverse, after the
# subject refused a statement) is that drift, not an incompatibility.
OBJECT_STATES = {"42P01", "42704", "3F000", "3D000", "42P07", "42P06", "42710", "42883"}
ROLE_REFUSAL = re.compile(r"DuckDB execution is not allowed because you have not been granted", re.I)
RESETS = re.compile(r"^\s*(RESET\s+ALL|DISCARD\s+ALL)\s*$", re.I)
ROOT = Path("/pg")
# Functions whose answer is meant to change from call to call: random values,
# the clock, and session identity. A statement using one is noise whenever any
# side disagrees, even if the two PostgreSQL runs happened to agree.
NONDETERMINISTIC = {f"sql.function/{n}" for n in (
    "random", "random_normal", "array_sample", "array_shuffle", "gen_random_uuid", "setseed",
    "now", "clock_timestamp", "statement_timestamp", "transaction_timestamp", "timeofday",
    "current_timestamp", "current_time", "localtime", "localtimestamp", "current_date",
    "pg_backend_pid", "inet_client_port", "inet_client_addr", "txid_current", "pg_current_xact_id",
    "pg_postmaster_start_time", "pg_conf_load_time", "pg_current_wal_lsn", "pg_current_wal_insert_lsn",
)}
COPY_OUT = re.compile(r"^\s*COPY\b.*\bTO\s+STDOUT\b", re.I | re.S)
COPY_IN = re.compile(r"^\s*COPY\b.*\bFROM\s+STDIN\b", re.I | re.S)


class _Text(Loader):
    def load(self, data):
        return bytes(data).decode("utf-8", "replace")


def _text_everything(conn):
    """Every value as PostgreSQL's text output, so values compare as printed.
    If the server can't read its own pg_type (Doltgres can leave it broken),
    use the types psycopg knows: it returns any other type as text anyway."""
    try:
        oids = [oid for (oid,) in conn.execute("SELECT oid FROM pg_type").fetchall()]
    except psycopg.Error:
        try:
            conn.rollback()
        except psycopg.Error:
            pass
        oids = []
        for t in psycopg.adapters.types:
            oids.append(t.oid)
            if getattr(t, "array_oid", 0):
                oids.append(t.array_oid)
    for oid in oids:
        conn.adapters.register_loader(oid, _Text)


def session_for(subject: str) -> list:
    """The session settings every side of a subject gets: pg_regress's, or
    the subject's own where it can't take them."""
    own = db.SUBJECTS[subject].session
    return list(own) if own else list(SESSION)


def reconnect_wait_s(subject: str) -> int:
    """How long to keep trying to reopen a side after its session is lost. A
    server that ignores timeouts can keep working on a dropped statement for
    minutes, so such a subject gets ten."""
    return 600 if db.SUBJECTS[subject].client_timeout_s else 90


def _settings(conn, subject, side, timeout_ms):
    for s in session_for(subject) + [f"SET statement_timeout = {int(timeout_ms)}"]:
        conn.execute(s)
    for s in db.setup(subject, side):
        conn.execute(s)


def open_side(subject, side, dbname, timeout_ms):
    conn = db.connect(subject, side, dbname)
    _text_everything(conn)
    _settings(conn, subject, side, timeout_ms)
    return conn


_TYPNAMES = {}  # (server host, oid) -> format_type name


def _typname(conn, oid) -> str:
    """A result column's type by name: OIDs of user-defined types differ
    from server to server, names don't."""
    key = (conn.info.host, conn.info.dbname, oid)
    name = _TYPNAMES.get(key)
    if name is None:
        try:
            with conn.cursor(binary=False) as cur:
                cur.execute("SELECT format_type(%s::oid, NULL)", (oid,), prepare=False)
                name = str(cur.fetchone()[0])
        except psycopg.Error:
            return f"oid {oid}"  # in an aborted transaction; not cached
        if oid >= 16384:  # FirstNormalObjectId: user objects may be dropped and recreated
            return name
        _TYPNAMES[key] = name
    return name


def _digest(rows):
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]


def _drop_after(conn, seconds):
    """A timer that shuts the connection's socket after seconds, for a server
    that ignores statement_timeout and cancel requests. Its .fired says
    whether it did."""
    timer = threading.Timer(seconds, lambda: None)

    def fire():
        timer.fired = True
        try:
            s = socket.socket(fileno=os.dup(conn.fileno()))
            s.shutdown(socket.SHUT_RDWR)
            s.close()
        except OSError:
            pass
    timer.fired = False
    timer.function = fire
    timer.daemon = True
    return timer


def execute(conn, stmt, side, **kw):
    """Run one statement; return {cols, rows, digest, sqlstate, error}. With
    timeout_s, a statement that hasn't answered by then drops the connection
    and returns PostgreSQL's timeout code, 57014, marked "timeout"."""
    sql = kw.get("sql") or stmt.sql
    if kw.get("mirror") is not None:
        # A product that only runs queries on foreign tables: the mirror
        # handles the few statements a foreign table needs help with.
        plain = dict(kw, mirror=None)
        handled = kw["mirror"].run(conn, sql, lambda s: execute(conn, stmt, side, **dict(plain, sql=s)))
        if handled is not None:
            return handled
    out = {"cols": None, "rows": None, "digest": None, "sqlstate": None, "error": None}
    timer = _drop_after(conn, kw["timeout_s"]) if kw.get("timeout_s") else None
    if timer:
        timer.start()
    try:
        with conn.cursor(binary=False) as cur:
            if COPY_OUT.search(sql):
                # COPY ... TO STDOUT: the copied text is the result.
                chunks = []
                with cur.copy(sql) as cp:
                    for data in cp:
                        chunks.append(bytes(data).decode("utf-8", "replace"))
                out["rows"] = [["".join(chunks)]]
                return out
            if COPY_IN.search(sql) or stmt.copy_data is not None or stmt.copy_file is not None:
                data = stmt.copy_data
                if data is None and stmt.copy_file is not None:
                    data = (ROOT / stmt.copy_file).read_text(errors="replace")
                with cur.copy(sql) as cp:
                    if data:
                        cp.write(data)
                return out
            cur.execute(sql, prepare=False)
            if cur.description is not None:
                out["cols"] = [[d.name, _typname(conn, d.type_code)] for d in cur.description]
                rows = [list(r) for r in cur.fetchmany(MAX_ROWS)]
                out["rows"] = rows
                if len(rows) >= MAX_ROWS:
                    out["truncated"] = True
    except psycopg.OperationalError as e:
        if timer and timer.fired:
            out.update(sqlstate="57014", error=f"harness: no answer within {kw['timeout_s']:g}s; the connection was dropped",
                       timeout=True)
            return out
        if conn.closed or conn.broken:
            raise  # the session is gone: a crash, for the caller to record
        out["sqlstate"] = getattr(e, "sqlstate", None) or "08000"
        out["error"] = (str(e).splitlines() or [""])[0][:300]
        if conn.pgconn.transaction_status == psycopg.pq.TransactionStatus.ACTIVE:
            conn.close()
    except psycopg.Error as e:
        out["sqlstate"] = getattr(e, "sqlstate", None) or "XX000"
        out["error"] = (str(e).splitlines() or [""])[0][:300]
    except (UnicodeEncodeError, UnicodeDecodeError) as e:
        # The harness couldn't send or read this statement in the session's
        # encoding; every side fails the same way, and nothing is proven.
        out["sqlstate"] = "HX000"
        out["error"] = f"harness: {e}"[:300]
    finally:
        if timer:
            timer.cancel()
        if not out.get("timeout"):
            _utf8(conn)
    return out


def _utf8(conn):
    """The oracle reads and writes UTF-8: undo a corpus statement's client_encoding."""
    try:
        if not conn.closed and conn.info.encoding.lower().replace("-", "") != "utf8":
            conn.execute("SET client_encoding TO 'UTF8'")
    except psycopg.Error:
        pass


def _canon(result, is_ordered):
    rows = result["rows"]
    if rows is not None and not is_ordered:
        rows = sorted(rows, key=lambda r: [(v is None, "" if v is None else str(v)) for v in r])
    return result["cols"], rows, result["sqlstate"]


# Values each server assigns for itself: object identifiers, transaction ids,
# WAL positions. Two servers legitimately differ on them.
SERVER_LOCAL_TYPES = {"oid", "regclass", "regproc", "regprocedure", "regtype", "regnamespace", "regrole",
                      "regoper", "regoperator", "regconfig", "regdictionary", "regcollation",
                      "xid", "xid8", "cid", "tid", "pg_lsn"}
SERVER_LOCAL_TEXT = [(re.compile(r"pg_toast_\d+"), "pg_toast_<oid>"),
                     (re.compile(r"Query Identifier: -?\d+"), "Query Identifier: <id>"),
                     # EXPLAIN ANALYZE measures time, which no two runs share.
                     (re.compile(r"actual time=[\d.]+\.\.[\d.]+"), "actual time=<t>"),
                     (re.compile(r"(Planning|Execution|Serialization) Time: [\d.]+ ms"), r"\1 Time: <t> ms"),
                     (re.compile(r"(Planning|Execution|Serialization) time: [\d.]+ ms"), r"\1 time: <t> ms")]
# EXPLAIN describes how an engine runs a query, which differs by design.
EXPLAIN = re.compile(r"^\s*EXPLAIN\b", re.I)
# Statistics views count what the server did, which differs between servers.
STATISTICS = re.compile(r"\bpg_stat(io|_\w+|io_\w+)?\b|\bpg_statio_\w+", re.I)


def _masked(r):
    if r.get("rows") is None:
        return r
    local = [t in SERVER_LOCAL_TYPES for _, t in (r.get("cols") or [])]
    rows = []
    for row in r["rows"]:
        out = []
        for i, v in enumerate(row):
            if i < len(local) and local[i] and v is not None:
                v = "<server-local>"
            elif isinstance(v, str):
                for rx, sub in SERVER_LOCAL_TEXT:
                    v = rx.sub(sub, v)
            out.append(v)
        rows.append(out)
    return dict(r, rows=rows)


def server_local_only(a, b, is_ordered) -> bool:
    """The answers differ, but only in values each server assigns for itself."""
    return not _same(a, b, is_ordered) and _same(_masked(a), _masked(b), is_ordered)


def drift(a, b, tainted: bool) -> bool:
    """The two sides' states have diverged: a knock-on failure, never a
    verdict on the statement itself."""
    sa, sb = a.get("sqlstate"), b.get("sqlstate")
    if sb == "25P02" and sa != "25P02":
        return True  # b's transaction was already aborted by an earlier statement
    if sa in OBJECT_STATES and sb != sa:
        return True  # PostgreSQL lacks (or already has) an object the subject doesn't
    if tainted and sa != sb and (sa in OBJECT_STATES or sb in OBJECT_STATES or sb == "25P02"):
        return True
    return False


def answer_key(r, is_ordered: bool):
    """A short key for an answer, equal exactly when _same() would call two
    answers the same (server-local values masked). None for no answer."""
    if r is None:
        return None
    cols, rows, state = _canon(_masked(r), is_ordered)
    key = {"sqlstate": state} if state else {"cols": cols, "rows": rows}
    return hashlib.sha256(json.dumps(key, default=str).encode()).hexdigest()[:16]


def _same_set(x, y) -> bool:
    return _canon(x, False) == _canon(y, False)


def _same(x, y, is_ordered) -> bool:
    cx, rx, sx = _canon(x, is_ordered)
    cy, ry, sy = _canon(y, is_ordered)
    if sx or sy:
        return sx == sy and sx is not None
    return cx == cy and rx == ry


def _ties_only(sql, a, b):
    """For rows that came back in another order under ORDER BY: True when
    only rows tied on the ORDER BY keys moved, False when the keys themselves
    come in another order (a sorting difference), None when the keys aren't
    plain output columns the harness can read."""
    import pglast
    from pglast import ast
    try:
        stmt = pglast.parse_sql(sql)[0].stmt
    except Exception:
        return None
    sort = getattr(stmt, "sortClause", None)
    names = [str(n).lower() for n, _ in (a.get("cols") or [])]
    if not sort or not names:
        return None
    idx = []
    for s in sort:
        key = s.node
        if isinstance(key, ast.ColumnRef) and key.fields and isinstance(key.fields[-1], ast.String):
            name = key.fields[-1].sval.lower()
            if names.count(name) != 1:
                return None
            idx.append(names.index(name))
        elif isinstance(key, ast.A_Const) and isinstance(key.val, ast.Integer) and 0 < key.val.ival <= len(names):
            idx.append(key.val.ival - 1)
        else:
            return None
    keys = lambda r: [tuple(row[i] for i in idx) for row in r.get("rows") or []]
    return keys(a) == keys(b)


def compare(a, b, is_ordered, sql=None) -> tuple:
    """(outcome, reason) for a statement both sides ran."""
    if _same(a, b, is_ordered):
        return "match", ""
    if a["sqlstate"] is None and b["sqlstate"] is not None:
        if b["sqlstate"] == "0A000" or REFUSED.search(b["error"] or ""):
            return "refused", b["error"]
        return "differs", f"only the subject errored: {b['sqlstate']} {b['error']}"
    if a["sqlstate"] is not None and b["sqlstate"] is None:
        return "differs", f"only PostgreSQL errored: {a['sqlstate']} {a['error']}"
    if a["sqlstate"] is not None:
        return "differs", f"different errors: {a['sqlstate']} vs {b['sqlstate']}"
    if is_ordered and _same_set(a, b):
        # Same rows in another order: rows tied on the ORDER BY keys may come
        # back in any order, so this neither proves nor disproves anything.
        return "order", "same rows in another order"
    if a["cols"] != b["cols"]:
        same_values = _canon(a, is_ordered)[1] == _canon(b, is_ordered)[1]
        if not same_values and is_ordered and sql and _canon(a, False)[1] == _canon(b, False)[1]:
            # Rows tied on the ORDER BY keys may come back in any order; keys
            # in another order are a sorting difference, and stay one.
            same_values = _ties_only(sql, a, b) is True
        if same_values:
            if [t for _, t in a["cols"]] == [t for _, t in b["cols"]]:
                # A default name such as ?column? is not a wrong answer.
                return "names", "different column names, same types and values"
            return "differs", "different column types, same values"
        return "differs", "different columns or types"
    return "differs", "different rows"


def _tableless(sql: str) -> bool:
    import pglast
    from pglast import ast
    stmt = pglast.parse_sql(sql)[0].stmt
    return (isinstance(stmt, ast.SelectStmt) and not stmt.fromClause and not stmt.valuesLists
            and stmt.op is not None and getattr(stmt.op, "name", "") == "SETOP_NONE"
            and stmt.withClause is None and not stmt.sortClause and stmt.limitCount is None
            and stmt.intoClause is None)


# The plan node that shows a product's own engine ran a query.
ENGINE_NODE = {"duckdb": "DuckDBScan", "clickhouse": "Foreign Scan"}
ENGINE_NAME = {"duckdb": "DuckDB", "clickhouse": "ClickHouse"}


def _plan(conn, sql, options="COSTS OFF") -> str | None:
    """EXPLAIN's text on side b; None if EXPLAIN failed."""
    try:
        with conn.cursor(binary=False) as cur:
            cur.execute(f"EXPLAIN ({options}) " + sql, prepare=False)
            return "\n".join(str(r[0]) for r in cur.fetchall())
    except psycopg.OperationalError:
        if conn.closed or conn.broken:
            raise  # the session is gone: a crash
        return None
    except psycopg.Error:
        return None


def _engine(conn, sql, product="duckdb") -> str | None:
    """The product's engine or 'postgres', from EXPLAIN on side b; None if EXPLAIN failed."""
    plan = _plan(conn, sql)
    if plan is None:
        return None
    return product if ENGINE_NODE[product] in plan else "postgres"


def pushdown(plan: str) -> dict:
    """How much of a query a foreign data wrapper sent to its server: "full"
    when the whole plan is one Foreign Scan, else "partial" (PostgreSQL
    finished the query over the rows the server returned). With the first
    statement it sent."""
    nodes = [l for l in plan.splitlines() if "->" in l or not l.startswith(" ")]
    full = len(nodes) == 1 and nodes[0].lstrip().startswith("Foreign Scan")
    remote = next((l.split("Remote SQL:", 1)[1].strip() for l in plan.splitlines() if "Remote SQL:" in l), None)
    return {"pushdown": "full" if full else "partial", "remote": remote[:500] if remote else None}


def _shorten(r):
    if r is None:
        return None
    s = dict(r)
    if s["rows"] is not None:
        s["digest"] = _digest(s["rows"])
        s["nrows"] = len(s["rows"])
        s["rows"] = s["rows"][:KEEP_ROWS]
    return s


class _Sides:
    """The three sessions for one database name, reopened after a crash."""

    def __init__(self, subject, dbname, timeout_ms):
        self.subject, self.dbname, self.timeout_ms = subject, dbname, timeout_ms
        self.conns = {}
        self.tainted = False  # the subject refused a state change earlier in this file
        # The ClickHouse database behind side b's, for a subject whose tables are mirrored.
        self.mirror = mirroring.Mirror(self.name("b")) if db.SUBJECTS[subject].mirror else None

    def name(self, side):
        return f"{db.base_db(self.subject, side)}_{self.dbname}"

    def get(self, side):
        c = self.conns.get(side)
        if c is None or c.closed or c.broken:
            c = self._reopen(side)
        return c

    def _reopen(self, side, wait_s=None):
        deadline = time.time() + (wait_s if wait_s is not None else reconnect_wait_s(self.subject))
        while True:
            try:
                c = open_side(self.subject, side, self.name(side), self.timeout_ms)
                self.conns[side] = c
                return c
            except psycopg.OperationalError:
                if time.time() > deadline:
                    raise
                time.sleep(1)

    def fresh(self):
        self.close()
        if self.mirror:
            self.mirror.reset()
        for side in db.SIDES:
            db.drop_db(self.subject, side, self.name(side))

    def drop(self):
        self.close()
        if self.mirror:
            self.mirror.reset()
        for side in db.SIDES:
            try:
                db.drop_db(self.subject, side, self.name(side))
            except psycopg.Error:
                pass

    def close(self):
        for c in self.conns.values():
            try:
                c.close()
            except Exception:
                pass
        self.conns = {}


def _inventory():
    from compat.inventory import keys, load
    try:
        return keys(load(Path("/lattices")))
    except (FileNotFoundError, OSError):
        return {}


class _Db:
    """What the knock-on graph knows about one database across statements."""

    def __init__(self):
        self.graph = Diverged()
        self.path = ["public"]
        self.temps = set()
        # Mirrored tables whose ClickHouse table the harness couldn't change
        # with a schema change: name -> why. Nothing run on one is a fair test.
        self.stale = {}
        self.views = {}  # plain view -> the relations it reads

    def new_session(self):
        # Each file opens a new session: its search path and temporary
        # tables are gone.
        self.path = ["public"]
        self.temps = set()
        self.graph.map = {k: v for k, v in self.graph.map.items() if not k.startswith("pg_temp.")}
        self.views = {k: v for k, v in self.views.items() if not k.startswith("pg_temp.")}


def _through_views(writes: set, views: dict) -> set:
    """A write through a view also writes the relations under it, through
    nested views too. A view that reads itself stops the walk."""
    out, todo = set(), list(writes)
    while todo:
        n = todo.pop()
        if n not in out:
            out.add(n)
            todo.extend(views.get(n, ()))
    return out


def _record(line: dict, acc, state: _Db) -> None:
    """Add the statement's reads and writes to its ledger line, name a
    candidate root for a difference that touches a diverged object, and
    update the graph."""
    for n in acc.drops:
        state.views.pop(n, None)
    state.views.update(acc.views)
    acc.writes = _through_views(acc.writes, state.views)
    line["reads"], line["writes"] = sorted(acc.reads), sorted(acc.writes)
    line["creates"], line["uses"] = sorted(acc.creates), sorted(acc.uses)
    line["session"], line["txn"] = acc.session, list(acc.txn) if acc.txn else None
    follows = line.get("unclaimed") or line["outcome"]
    unfollowed = ((line.get("b") or {}).get("mirror") or {}).get("as") == "refused"
    if unfollowed:
        # The harness couldn't make the ClickHouse table follow this schema
        # change. That is the harness's limit, not the product's answer.
        why = line["b"]["mirror"]["why"]
        for n in acc.writes or acc.reads:
            state.stale[n] = why
        line.update(outcome="drift", reason=f"the harness's ClickHouse table couldn't follow this change: {why}")
        follows = "refused"  # what it wrote has diverged all the same
    else:
        if line["outcome"] == "match":
            for n in acc.creates | acc.drops:
                state.stale.pop(n, None)
        touched = sorted(n for n in acc.reads | acc.writes if n in state.stale)
        if touched and line["outcome"] in ("differs", "refused", "documented", "order"):
            follows = line["outcome"]
            line.update(outcome="drift", reason=f"the harness's ClickHouse table couldn't follow an earlier change "
                                                f"to {touched[0]}: {line['reason']}"[:400])
    if line["outcome"] in ("differs", "documented"):
        touched = state.graph.touched(acc)
        if touched:
            line["candidate"] = {"root": next(iter(touched.values())), "via": sorted(touched)}
    timed_out = bool((line.get("b") or {}).get("timeout"))
    state.graph.after(acc, {"file": line["file"], "line": line["line"]}, "timeout" if timed_out else follows)
    if acc.search_path:
        state.path = acc.search_path
    state.temps |= {n.split(".", 1)[1] for n in acc.creates if n.startswith("pg_temp.")}


def run(subject: str, files: list, ledger: Path, timeout_ms: int = 30000, inventory: dict | None = None,
        isolate: bool = True) -> None:
    subj = db.SUBJECTS[subject]
    inv = _inventory() if inventory is None else inventory
    rules = documented.load(subject)
    out_dir = Path(ledger) / subject
    out_dir.mkdir(parents=True, exist_ok=True)
    from compat import alone, provenance
    alone.clear(ledger, subject)
    shared = None
    shared_state = _Db()
    with open(out_dir / "outcomes.jsonl", "w") as out:
        for n, f in enumerate(files):
            if f.shared_db:
                if shared is None:
                    shared = _Sides(subject, "regress", timeout_ms)
                    shared.fresh()
                else:
                    shared.close()  # a new session per file, as pg_regress runs them
                sides = shared
            else:
                sides = _Sides(subject, f"f{n}", timeout_ms)
                sides.fresh()
            sides.tainted = False
            if f.shared_db:
                state = shared_state
                state.new_session()
            else:
                state = _Db()
            try:
                for stmt in f.statements:
                    acc = access(stmt.sql, state.path, state.temps)
                    line = _one(subject, subj, sides, stmt, rules, inv)
                    line["refs"] = sorted(tag(stmt.sql, inv))
                    _record(line, acc, state)
                    # After a crash, side b reconnects on the next statement: the
                    # server keeps its data, so the file goes on.
                    out.write(json.dumps(line) + "\n")
            finally:
                if not f.shared_db:
                    sides.drop()
        if shared is not None:
            shared.drop()
    provenance.record(ledger, subject, "replay")
    if isolate:
        alone.check(subject, files, ledger, timeout_ms)


def _one(subject, subj, sides, stmt, rules, inv=None) -> dict:
    inv = inv or {}
    sql = stmt.sql
    query = is_query(sql)
    rewritten = False
    if subj.engine_check in ("duckdb", "probe-only") and query and _tableless(sql):
        # DuckDB only runs queries that read a relation; give a table-less
        # SELECT a one-row one, on every side, so the subject's engine runs it.
        sql = f"SELECT compat_q.* FROM ({stmt.sql}) AS compat_q CROSS JOIN (VALUES (1)) AS compat_one(compat_x)"
        rewritten = True
    line = {"file": stmt.file, "line": stmt.line, "sql": stmt.sql, "replay": stmt.replay, "rewritten": rewritten,
            "outcome": None, "reason": "", "a": None, "b": None, "akey": None}
    if rewritten:
        line["sent"] = sql
    engine = None
    results = {}
    reference_down = False
    for side in ("a", "a2", "b"):
        conn = sides.get(side)
        try:
            results[side] = execute(conn, stmt, side, sql=sql, mirror=sides.mirror if side == "b" else None,
                                    timeout_s=subj.client_timeout_s if side == "b" else 0)
            if results[side].get("timeout"):
                # The dropped session's state is gone: later differences are knock-ons.
                sides.tainted = True
                sides.conns.pop(side, None)
                continue
            if side == "b" and subj.engine_check:
                engine = _engine_after(conn, sql, query, results["b"], subj.engine_check)
        except psycopg.OperationalError as e:
            sides.conns.pop(side, None)
            if side != "b" or reference_down:
                # PostgreSQL's own server stopped (a bug in that PostgreSQL
                # version). Every side still runs the statement, so each loses
                # its session the same way, and the statement proves nothing.
                reference_down = True
                results[side] = None
                continue
            line.update(outcome="crash", reason=(str(e).splitlines() or [""])[0][:300],
                        a=_shorten(results.get("a")), akey=answer_key(results.get("a"), ordered(stmt.sql)))
            return line
        if RESETS.match(stmt.sql):
            try:
                _settings(conn, subject, side, sides.timeout_ms)
            except psycopg.Error:
                pass  # inside an aborted transaction the RESET didn't apply either
    if reference_down:
        line.update(outcome="noise", reason="PostgreSQL's own server stopped on this statement",
                    b=_shorten(results.get("b")))
        return line
    a, a2, b = results["a"], results["a2"], results["b"]
    is_ordered = ordered(stmt.sql)
    line["a"], line["b"] = _shorten(a), _shorten(b)
    line["akey"] = answer_key(a, is_ordered)
    line["engine"] = engine
    if not _same(a, a2, is_ordered):
        line.update(outcome="noise", reason="PostgreSQL gave two different answers")
        return line
    if ROLE_REFUSAL.search(b.get("error") or ""):
        line.update(outcome="postgres_executed", reason="DuckDB refused this role (duckdb.postgres_role); not run by DuckDB")
        return line
    outcome, reason = compare(a, b, is_ordered, sql)
    if outcome in ("match", "names"):
        if subj.engine_check in ENGINE_NODE and engine != subj.engine_check:
            # Only a statement the product's engine ran can prove a feature.
            line.update(outcome="postgres_executed",
                        reason=f"EXPLAIN shows no {ENGINE_NAME[subj.engine_check]} scan" if engine == "postgres"
                        else "engine unknown")
            return line
        line.update(outcome=outcome, reason=reason)
        return line
    if drift(a, b, sides.tainted):
        line.update(outcome="drift", reason=f"state diverged earlier: {reason}")
        return line
    if outcome in ("differs", "order") and EXPLAIN.match(stmt.sql) and _same_shape(a, b):
        line.update(outcome="noise", reason="the plans differ; a plan is not an answer")
        return line
    if outcome in ("differs", "order") and server_local_only(a, b, is_ordered):
        line.update(outcome="noise", reason="differs only in server-local identifiers (OIDs, xids, toast names)")
        return line
    if outcome in ("differs", "order") and (NONDETERMINISTIC & set(tag(stmt.sql, inv)) or STATISTICS.search(stmt.sql)):
        line.update(outcome="noise", reason="uses a function whose answer changes from call to call")
        return line
    if outcome == "differs" and (a.get("truncated") or b.get("truncated")):
        line.update(outcome="order", reason=f"result longer than {MAX_ROWS} rows; compared only in part")
        return line
    if outcome == "differs" and plan_dependent(stmt.sql) and _same_shape(a, b):
        line.update(outcome="order", reason="the answer depends on the plan (unordered aggregate or LIMIT)")
        return line
    if subj.engine_check in ENGINE_NODE and engine == "postgres" and query:
        # The product's engine declined and PostgreSQL ran it on both sides,
        # yet the answers differ: the sides' states diverged.
        line.update(outcome="drift", reason=f"run by PostgreSQL on both sides: {reason}")
        return line
    if not query and outcome in ("differs", "refused"):
        sides.tainted = True  # a refused state change: later knock-ons are drift
    if subj.engine_check == "clickhouse" and outcome in ("differs", "refused") and not mirroring.claimed(stmt.sql):
        # A schema change or utility statement: PostgreSQL's own code ran it,
        # and its different answer for a foreign table is PostgreSQL's. What
        # it left behind has diverged all the same (_record reads "unclaimed").
        line["unclaimed"] = outcome
        line.update(outcome="postgres_executed",
                    reason=f"not a statement the product's reference covers; PostgreSQL's own answer: {reason}"[:400])
        return line
    if outcome in ("differs", "refused"):
        rule = documented.match(rules, stmt.sql, a, b)
        if rule:
            line["rule"] = rule
            outcome, reason = "documented", f"{rule}: {reason}"
    line.update(outcome=outcome, reason=reason)
    return line


def _same_shape(a, b) -> bool:
    """Both answered, with the same columns: only which rows, or their order, differs."""
    return a.get("sqlstate") is None and b.get("sqlstate") is None and a.get("cols") == b.get("cols")


def _engine_after(conn, sql, query, result, check="duckdb"):
    """Which engine ran the statement on side b, asked after it ran so the
    probe can never change the corpus's transaction: the product's engine,
    'postgres', or None when it can't be asked (a failed statement, or inside
    a transaction). For pg_clickhouse a write counts when its target is a
    foreign table, a query's ledger line says how much was pushed down, and
    the probe also runs inside a transaction, behind a savepoint."""
    product = check if check in ENGINE_NODE else "duckdb"
    if not query and product != "clickhouse":
        return "postgres"
    if result.get("sqlstate") is not None:
        return None
    status = conn.info.transaction_status
    if product != "clickhouse":
        return _engine(conn, sql, product) if status == psycopg.pq.TransactionStatus.IDLE else None
    if status not in (psycopg.pq.TransactionStatus.IDLE, psycopg.pq.TransactionStatus.INTRANS):
        return None
    # Applications run nearly every statement inside a transaction. A
    # savepoint keeps a failed probe from aborting the corpus's transaction.
    guarded = status == psycopg.pq.TransactionStatus.INTRANS
    if guarded:
        conn.execute("SAVEPOINT compat_probe")
    try:
        if not query:
            foreign = mirroring.writes_foreign(conn, sql)
            return None if foreign is None else ("clickhouse" if foreign else "postgres")
        plan = _plan(conn, sql, "VERBOSE, COSTS OFF")
        if plan is None:
            return None
        if ENGINE_NODE[product] not in plan:
            return "postgres"
        result.update(pushdown(plan))
        return product
    finally:
        if guarded and not (conn.closed or conn.broken):
            conn.execute("ROLLBACK TO SAVEPOINT compat_probe")
            conn.execute("RELEASE SAVEPOINT compat_probe")


def main(argv) -> int:
    from compat.corpus import load
    subject = argv[0]
    ledger = Path(argv[1] if len(argv) > 1 else "/ledger")
    files = load(Path("/pg"), Path("/corpus"))
    run(subject, files, ledger, isolate=False)  # pass 2 runs in parallel shards: oracle isolate
    counts = {}
    for l in (ledger / subject / "outcomes.jsonl").read_text().splitlines():
        o = json.loads(l)["outcome"]
        counts[o] = counts.get(o, 0) + 1
    print(json.dumps({"subject": subject, "outcomes": counts}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
