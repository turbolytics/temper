"""Mirror the corpus's tables into ClickHouse, for a product that only runs
queries on foreign tables (pg_clickhouse).

On side b, a CREATE TABLE for a permanent, ordinary table becomes a
ClickHouse table behind a foreign table with the same name and columns. Every
later statement then replays unchanged. A table stays ordinary, and so is run
by PostgreSQL, when it is temporary, unlogged, partitioned, inherited, typed,
copied from another table or a query, or has a column whose type has no
ClickHouse type in pg_clickhouse's own type table (TYPES below).

Three more statements need help, because PostgreSQL treats a foreign table
differently from a table:

  DROP TABLE         PostgreSQL wants DROP FOREIGN TABLE for a foreign table.
  ALTER TABLE        the ClickHouse table has to follow a column change.
  ROLLBACK           PostgreSQL undoes a column change; ClickHouse has to too.

Nothing here changes a query or a write: those reach the product as written.
"""
import re
import urllib.error
import urllib.parse
import urllib.request

import psycopg
import pglast
from pglast import ast
from pglast.enums import ConstrType, ObjectType
from pglast.stream import RawStream

SERVER = "compat_ch"           # the foreign server recipe/pg_clickhouse/init.sql creates
CH_URL = "http://pg_clickhouse_ch:8123/"
CH_USER, CH_PASSWORD = "default", "compat"
# pg_clickhouse's docs require these two settings for UPDATE (doc/pg_clickhouse.md,
# "UPDATE and DELETE").
ENGINE = ("ENGINE = MergeTree ORDER BY tuple() "
          "SETTINGS enable_block_number_column = 1, enable_block_offset_column = 1")

# PostgreSQL type (as format_type prints it, without its modifier) -> the
# ClickHouse type pg_clickhouse's type table maps to it (doc/pg_clickhouse.md
# at v0.11.1, "Data Types"). A PostgreSQL type the table doesn't give one
# ClickHouse type for is left out, and a table with such a column stays
# ordinary: numeric without a precision, timestamp without time zone,
# interval (eleven ClickHouse types), inet (IPv4 or IPv6).
TYPES = {
    "boolean": "Bool",
    "smallint": "Int16",
    "integer": "Int32",
    "bigint": "Int64",
    "real": "Float32",
    "double precision": "Float64",
    "text": "String",
    "character varying": "String",   # "Any column also reads into text, varchar, or another string type"
    "character": "String",
    "bytea": "String",               # "Declare a String ... column BYTEA to read its bytes"
    "date": "Date32",
    "uuid": "UUID",
    "jsonb": "JSON",
    "json": "JSON",                  # JSON's additional read target
    "point": "Point",
    "polygon": "Ring",
    "path": "LineString",
}
# ClickHouse refuses these inside Nullable(), so such a column is never Nullable.
NEVER_NULLABLE = ("Ring", "LineString", "Array(")
_MOD = re.compile(r"^(?P<base>[a-z ]+?)(\((?P<mod>[\d,]+)\))?(?P<rest> with time zone| without time zone)?(?P<arr>(\[\])*)$")


def ch_scalar(pg_type: str) -> str | None:
    """The ClickHouse type for one PostgreSQL scalar type, or None."""
    m = _MOD.match(pg_type)
    if not m or m.group("arr"):
        return None
    base, mod, rest = m.group("base"), m.group("mod"), m.group("rest") or ""
    if base == "numeric":
        if not mod:
            return None
        p, _, s = mod.partition(",")
        return f"Decimal({p}, {s or 0})" if int(p) <= 76 else None
    if base == "timestamp" and rest == " with time zone":
        return f"DateTime64({mod or 6}, 'UTC')"
    if base == "time" and rest == " without time zone":
        return f"Time64({mod or 6})"
    if rest:
        return None
    if base in ("character varying", "character"):
        return TYPES[base]
    return None if mod else TYPES.get(base)


def ch_column(pg_type: str, notnull: bool) -> str | None:
    """A column's ClickHouse type, Nullable unless declared NOT NULL, or None
    when pg_clickhouse's type table has no ClickHouse type for it."""
    if pg_type.endswith("[]"):
        if pg_type.endswith("[][]"):
            return None
        inner = ch_scalar(pg_type[:-2])
        if inner is None or inner.startswith(NEVER_NULLABLE):
            return None
        return f"Array(Nullable({inner}))"
    t = ch_scalar(pg_type)
    if t is None:
        return None
    return t if notnull or t.startswith(NEVER_NULLABLE) else f"Nullable({t})"


def _quote(name: str) -> str:
    return "`" + name.replace("\\", "\\\\").replace("`", "\\`") + "`"


def ch_create(database: str, table: str, columns: list) -> str:
    """columns: [(name, clickhouse type)]"""
    cols = ", ".join(f"{_quote(n)} {t}" for n, t in columns)
    return f"CREATE TABLE {_quote(database)}.{_quote(table)} ({cols}) {ENGINE}"


def parse_one(sql: str):
    """The statement's parse tree, or None when it isn't exactly one statement."""
    try:
        stmts = pglast.parse_sql(sql)
    except Exception:
        return None
    return stmts[0].stmt if len(stmts) == 1 else None


KEPT = (ConstrType.CONSTR_NOTNULL, ConstrType.CONSTR_NULL, ConstrType.CONSTR_DEFAULT,
        ConstrType.CONSTR_GENERATED, ConstrType.CONSTR_IDENTITY, ConstrType.CONSTR_CHECK)


def why_ordinary(node) -> str | None:
    """Why a CREATE TABLE can't be mirrored, from its text alone; None when it can."""
    if not isinstance(node, ast.CreateStmt):
        return "not a plain CREATE TABLE"
    if node.relation.relpersistence != "p":
        return "temporary or unlogged"
    if node.partspec or node.partbound:
        return "partitioned"
    if node.inhRelations:
        return "inherits from another table"
    if node.ofTypename:
        return "a typed table"
    if not node.tableElts:
        return "no columns"
    for e in node.tableElts:
        if isinstance(e, ast.TableLikeClause):
            return "copied from another table (LIKE)"
        if not isinstance(e, (ast.ColumnDef, ast.Constraint)):
            return "an element the harness doesn't mirror"
    return None


def foreign_ddl(node, database: str, table: str) -> str:
    """The CREATE FOREIGN TABLE for a CREATE TABLE: the same name and columns,
    with NOT NULL, DEFAULT, generated values and CHECK kept. Primary-key,
    unique, foreign-key and exclusion constraints go, because PostgreSQL
    refuses them on a foreign table; a primary-key column stays NOT NULL.
    Changes node."""
    pk = set()
    for e in node.tableElts:
        if isinstance(e, ast.Constraint) and e.contype == ConstrType.CONSTR_PRIMARY:
            pk |= {k.sval for k in e.keys or ()}
    elts = []
    for e in node.tableElts:
        if isinstance(e, ast.Constraint):
            if e.contype == ConstrType.CONSTR_CHECK:
                elts.append(e)
            continue
        cons = list(e.constraints or ())
        is_pk = e.colname in pk or any(c.contype == ConstrType.CONSTR_PRIMARY for c in cons)
        kept = [c for c in cons if c.contype in KEPT]
        if is_pk and not any(c.contype == ConstrType.CONSTR_NOTNULL for c in kept):
            kept.append(ast.Constraint(contype=ConstrType.CONSTR_NOTNULL))
        e.constraints = tuple(kept) or None
        e.storage_name = e.compression = None
        elts.append(e)
    node.tableElts = tuple(elts)
    node.options = node.tablespacename = node.accessMethod = None
    node.constraints = None
    opts = (ast.DefElem(defname="database", arg=ast.String(sval=database)),
            ast.DefElem(defname="table_name", arg=ast.String(sval=table)))
    return RawStream()(ast.CreateForeignTableStmt(base=node, servername=SERVER, options=opts))


def _relname(rv) -> str:
    """A RangeVar as the SQL text that names it."""
    parts = [p for p in (rv.catalogname, rv.schemaname, rv.relname) if p]
    return ".".join('"' + p.replace('"', '""') + '"' for p in parts)


def _objname(parts) -> str:
    return ".".join('"' + p.sval.replace('"', '""') + '"' for p in parts)


COLUMNS = """
SELECT (SELECT option_value FROM pg_options_to_table(ft.ftoptions) WHERE option_name = 'table_name'),
       a.attnum, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull
FROM pg_foreign_table ft
JOIN pg_foreign_server s ON s.oid = ft.ftserver AND s.srvname = %s
JOIN pg_attribute a ON a.attrelid = ft.ftrelid AND a.attnum > 0 AND NOT a.attisdropped
WHERE (SELECT option_value FROM pg_options_to_table(ft.ftoptions) WHERE option_name = 'database') = %s
ORDER BY 1, 2
"""
ROLLBACKS = ("TRANS_STMT_ROLLBACK", "TRANS_STMT_ROLLBACK_TO", "TRANS_STMT_ROLLBACK_PREPARED")
IDLE = psycopg.pq.TransactionStatus.IDLE
INTRANS = psycopg.pq.TransactionStatus.INTRANS


class Refused(Exception):
    """ClickHouse can't hold what the statement asks for."""


def http(query: str) -> str:
    """Run one statement on the ClickHouse server; raise Refused on its error."""
    url = CH_URL + "?" + urllib.parse.urlencode({"user": CH_USER, "password": CH_PASSWORD})
    req = urllib.request.Request(url, data=query.encode(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise Refused(e.read().decode("utf-8", "replace").splitlines()[0][:300])
    except OSError as e:
        raise Refused(f"ClickHouse unreachable: {e}")


def _error(result) -> bool:
    return result.get("sqlstate") is not None


FOREIGN_ONLY = re.compile(r"not supported on foreign tables", re.I)


def foreign_only(result) -> bool:
    """PostgreSQL refused the statement because its relation is a foreign
    table: wrong_object_type (42809: "is not a table", "cannot create index on
    relation"), or a constraint foreign tables can't have."""
    return result.get("sqlstate") == "42809" or (
        result.get("sqlstate") == "0A000" and bool(FOREIGN_ONLY.search(result.get("error") or "")))


def skipped(result) -> dict:
    """The statement as a no-op: what a foreign table can't have is left out."""
    return {"cols": None, "rows": None, "digest": None, "sqlstate": None, "error": None,
            "mirror": {"as": "skipped", "why": (result.get("error") or "")[:200]}}


class Mirror:
    """The ClickHouse database behind one side-b PostgreSQL database."""

    def __init__(self, database: str, ch=http):
        self.database, self.ch = database, ch
        self.n = 0
        self.tables = {}   # ClickHouse table -> {attnum: (column name, ClickHouse type)}
        self.ready = False

    # -- the ClickHouse database ------------------------------------------

    def reset(self) -> None:
        """Drop the ClickHouse database: the PostgreSQL one is being dropped."""
        try:
            self.ch(f"DROP DATABASE IF EXISTS {_quote(self.database)} SYNC")
        except Refused:
            pass
        self.tables, self.ready = {}, False

    def _ensure(self) -> None:
        if not self.ready:
            self.ch(f"CREATE DATABASE IF NOT EXISTS {_quote(self.database)}")
            self.ready = True

    # -- statements --------------------------------------------------------

    def run(self, conn, sql: str, execute):
        """Run sql on side b when it needs the mirror's help, and return its
        result; None when the statement runs as written. execute(sql) runs a
        statement the usual way and returns its result."""
        node = parse_one(sql)
        if node is None or conn.info.transaction_status not in (IDLE, INTRANS):
            return None
        if isinstance(node, ast.CreateStmt):
            return self._create(conn, node, sql, execute)
        if isinstance(node, ast.DropStmt) and node.removeType == ObjectType.OBJECT_TABLE:
            return self._drop(conn, node, execute)
        if isinstance(node, ast.TransactionStmt) and node.kind.name in ROLLBACKS:
            r = execute(sql)
            if not _error(r) and self.tables:
                self._follow_quietly(conn)
            return r
        if self.tables and isinstance(node, (ast.AlterTableStmt, ast.RenameStmt)):
            return self._alter(conn, sql, execute)
        if self.tables and not isinstance(node, CLAIMED + NEVER_SKIPPED):
            return self._tolerate(conn, sql, execute)
        return None

    def _tolerate(self, conn, sql, execute):
        """Run a schema or utility statement, and skip it when PostgreSQL
        refuses it only because its table is a foreign table (an index, a
        constraint, a comment, a lock). The mirror already drops those from
        CREATE TABLE. Inside a transaction a savepoint keeps the refusal from
        aborting it, as an application's migration would otherwise lose every
        table it had created."""
        inside = conn.info.transaction_status == INTRANS
        if inside:
            conn.execute("SAVEPOINT compat_skip")
        r = execute(sql)
        if inside and (not _error(r) or foreign_only(r)):
            if _error(r):
                conn.execute("ROLLBACK TO SAVEPOINT compat_skip")
            conn.execute("RELEASE SAVEPOINT compat_skip")
        return skipped(r) if foreign_only(r) else r

    def _create(self, conn, node, sql, execute):
        why = why_ordinary(node)
        if why:
            return self._ordinary(execute, sql, why)
        name = _relname(node.relation)
        self.n += 1
        table = f"t{self.n}"
        try:
            ddl = foreign_ddl(node, self.database, table)
        except Exception as e:  # a tree the printer can't print
            return self._ordinary(execute, sql, f"couldn't write the foreign table: {e}"[:200])
        outer = conn.info.transaction_status == IDLE
        conn.execute("BEGIN" if outer else "SAVEPOINT compat_mirror")

        def undo():
            if outer:
                conn.execute("ROLLBACK")
            else:
                conn.execute("ROLLBACK TO SAVEPOINT compat_mirror")
                conn.execute("RELEASE SAVEPOINT compat_mirror")

        r = execute(ddl)
        if _error(r):
            # PostgreSQL refused the foreign table. The original statement
            # says whether it refuses the table too.
            undo()
            return self._ordinary(execute, sql, f"PostgreSQL refused the foreign table: {r['error']}"[:200])
        try:
            cols = self._columns(conn).get(table)
            if cols is None:
                # IF NOT EXISTS and the name is taken: nothing was created.
                conn.execute("COMMIT" if outer else "RELEASE SAVEPOINT compat_mirror")
                return r
            bad = [f"{n} {t}" for n, t, ch in cols.values() if ch is None]
            if bad:
                raise Refused(f"no ClickHouse type for column {bad[0]}")
            self._ensure()
            self.ch(ch_create(self.database, table, [(n, ch) for n, _, ch in cols.values()]))
        except Refused as e:
            undo()
            return self._ordinary(execute, sql, str(e))
        conn.execute("COMMIT" if outer else "RELEASE SAVEPOINT compat_mirror")
        self.tables[table] = {num: (n, ch) for num, (n, _, ch) in cols.items()}
        r["mirror"] = {"table": name, "as": "clickhouse", "clickhouse_table": f"{self.database}.{table}"}
        return r

    @staticmethod
    def _ordinary(execute, sql, why):
        r = execute(sql)
        if not _error(r):
            r["mirror"] = {"as": "postgres", "why": why}
        return r

    def _columns(self, conn) -> dict:
        """ClickHouse table -> {attnum: (name, PostgreSQL type, ClickHouse type or None)},
        for every mirrored foreign table in this database, as this session sees it."""
        out = {}
        with conn.cursor(binary=False) as cur:
            cur.execute(COLUMNS, (SERVER, self.database), prepare=False)
            for table, num, name, typ, notnull in cur.fetchall():
                notnull = notnull in (True, "t", "true")
                out.setdefault(str(table), {})[int(num)] = (str(name), str(typ), ch_column(str(typ), notnull))
        return out

    def _drop(self, conn, node, execute):
        foreign, other = [], []
        with conn.cursor(binary=False) as cur:
            for parts in node.objects:
                cur.execute("SELECT relkind FROM pg_class WHERE oid = to_regclass(%s)", (_objname(parts),), prepare=False)
                row = cur.fetchone()
                (foreign if row and str(row[0]) == "f" else other).append(parts)
        if not foreign:
            return None

        def drop(kind, objects):
            return RawStream()(ast.DropStmt(objects=tuple(objects), removeType=kind, behavior=node.behavior,
                                            missing_ok=node.missing_ok, concurrent=node.concurrent))
        if not other:
            return execute(drop(ObjectType.OBJECT_FOREIGN_TABLE, foreign))
        # Both kinds in one statement: two statements, as one transaction.
        outer = conn.info.transaction_status == IDLE
        if outer:
            conn.execute("BEGIN")
        r = execute(drop(ObjectType.OBJECT_FOREIGN_TABLE, foreign))
        if not _error(r):
            r = execute(drop(ObjectType.OBJECT_TABLE, other))
        if outer:
            conn.execute("ROLLBACK" if _error(r) else "COMMIT")
        return r

    def _alter(self, conn, sql, execute):
        outer = conn.info.transaction_status == IDLE
        if outer:
            conn.execute("BEGIN")
        if not outer:
            conn.execute("SAVEPOINT compat_skip")
        r = execute(sql)
        if _error(r):
            if outer:
                conn.execute("ROLLBACK")
            elif foreign_only(r):
                conn.execute("ROLLBACK TO SAVEPOINT compat_skip")
                conn.execute("RELEASE SAVEPOINT compat_skip")
            return skipped(r) if foreign_only(r) else r
        if not outer:
            conn.execute("RELEASE SAVEPOINT compat_skip")
        try:
            self._follow(conn)
        except Refused as e:
            # ClickHouse can't hold the new column or type. The statement is
            # refused: undone, or its transaction left aborted, as PostgreSQL
            # leaves a transaction whose statement failed.
            if outer:
                conn.execute("ROLLBACK")
            else:
                try:
                    conn.execute("SELECT compat_mirror_refused()")
                except psycopg.Error:
                    pass
            return dict(r, cols=None, rows=None, sqlstate="0A000",
                        error=f"harness: the ClickHouse table can't follow this change: {e}"[:300],
                        mirror={"as": "refused", "why": str(e)[:200]})
        if outer:
            conn.execute("COMMIT")
        return r

    def _follow_quietly(self, conn) -> None:
        try:
            self._follow(conn)
        except (Refused, psycopg.Error):
            pass  # a difference that follows is found by the isolated check

    def _follow(self, conn) -> None:
        """Make each ClickHouse table's columns those of its foreign table."""
        now = self._columns(conn)
        for table, cols in now.items():
            have = self.tables.get(table)
            if have is None:
                continue
            t = f"{_quote(self.database)}.{_quote(table)}"
            for num in sorted(set(have) - set(cols)):
                self.ch(f"ALTER TABLE {t} DROP COLUMN {_quote(have[num][0])}")
                del have[num]
            for num, (name, typ, ch) in sorted(cols.items()):
                if ch is None:
                    raise Refused(f"no ClickHouse type for column {name} {typ}")
                old = have.get(num)
                if old is None:
                    self.ch(f"ALTER TABLE {t} ADD COLUMN {_quote(name)} {ch}")
                else:
                    if old[0] != name:
                        self.ch(f"ALTER TABLE {t} RENAME COLUMN {_quote(old[0])} TO {_quote(name)}")
                        have[num] = (name, old[1])
                    if old[1] != ch:
                        self.ch(f"ALTER TABLE {t} MODIFY COLUMN {_quote(name)} {ch}")
                have[num] = (name, ch)


def writes_foreign(conn, sql: str) -> bool | None:
    """True when the statement writes a foreign table (INSERT, UPDATE, DELETE,
    MERGE, COPY FROM, TRUNCATE), False when it doesn't, None when it can't be told."""
    node = parse_one(sql)
    if isinstance(node, (ast.InsertStmt, ast.UpdateStmt, ast.DeleteStmt, ast.MergeStmt)):
        targets = [node.relation]
    elif isinstance(node, ast.CopyStmt) and node.is_from and node.relation is not None:
        targets = [node.relation]
    elif isinstance(node, ast.TruncateStmt):
        targets = list(node.relations or ())
    else:
        return False
    try:
        with conn.cursor(binary=False) as cur:
            for rv in targets:
                cur.execute("SELECT relkind FROM pg_class WHERE oid = to_regclass(%s)", (_relname(rv),), prepare=False)
                row = cur.fetchone()
                if row and str(row[0]) == "f":
                    return True
    except psycopg.OperationalError:
        if conn.closed or conn.broken:
            raise
        return None
    except psycopg.Error:
        return None
    return False


# The statements pg_clickhouse's reference documents (doc/pg_clickhouse.md,
# "DML SQL Reference"): queries, EXPLAIN, prepared statements and the writes
# to a foreign table. Every other statement is PostgreSQL's own code.
CLAIMED = (ast.SelectStmt, ast.InsertStmt, ast.UpdateStmt, ast.DeleteStmt, ast.CopyStmt, ast.TruncateStmt,
           ast.ExplainStmt, ast.PrepareStmt, ast.ExecuteStmt, ast.DeallocateStmt)


# Statements the mirror never skips: they end or shape the transaction, or
# create the table itself.
NEVER_SKIPPED = (ast.TransactionStmt, ast.CreateStmt, ast.DropStmt, ast.VariableSetStmt, ast.VariableShowStmt)


def claimed(sql: str) -> bool:
    """False for a statement the product's reference doesn't cover, such as a
    schema change. A statement that can't be parsed counts as claimed."""
    node = parse_one(sql)
    return node is None or isinstance(node, CLAIMED)
