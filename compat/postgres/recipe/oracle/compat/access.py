"""What a statement reads and writes, from its parse tree.

The knock-on graph (graph.py) and the isolated check (alone.py) need, for
every statement, the tables, views and sequences it reads and writes, what it
creates and drops, and the functions and types it uses. Names are
schema-qualified: an unqualified name resolves to a temporary table of that
name when the session has one, else to the first schema of the search path.
Anything the tree can't show, such as what a user function or a DO block
does, is left out and marks the statement as not fully known.
"""
from dataclasses import dataclass, field
from pathlib import Path

import pglast
from pglast import ast
from pglast.visitors import Visitor

from compat.tag import _name

# Internal type names the parser produces for SQL spellings (int, varchar…).
INTERNAL_TYPES = {"int2", "int4", "int8", "float4", "float8", "bool", "varchar", "bpchar", "numeric",
                  "timestamp", "timestamptz", "time", "timetz", "interval", "date", "text", "bit", "varbit"}
SEQUENCE_WRITES = {"nextval", "setval"}
SEQUENCE_READS = {"currval"}
SYSTEM_SCHEMAS = {"public", "pg_catalog", "pg_temp", "information_schema"}
RELATION_KINDS = {"OBJECT_TABLE", "OBJECT_VIEW", "OBJECT_MATVIEW", "OBJECT_SEQUENCE", "OBJECT_INDEX",
                  "OBJECT_FOREIGN_TABLE"}
_BUILTINS = None


def _builtins() -> set:
    global _BUILTINS
    if _BUILTINS is None:
        try:
            from compat.inventory import keys, load
            inv = keys(load(Path("/lattices")))
            _BUILTINS = set(inv.get("sql.function", ())) | set(inv.get("sql.type", ())) | INTERNAL_TYPES
        except Exception:
            _BUILTINS = set(INTERNAL_TYPES)
    return _BUILTINS


@dataclass
class Access:
    reads: set = field(default_factory=set)
    writes: set = field(default_factory=set)
    creates: set = field(default_factory=set)
    drops: set = field(default_factory=set)
    truncates: set = field(default_factory=set)
    uses: set = field(default_factory=set)
    view_sources: dict = field(default_factory=dict)
    # Plain views only (never a materialized one): a write through one writes these.
    views: dict = field(default_factory=dict)
    search_path: list | None = None
    txn: tuple | None = None
    session: bool = False
    known: bool = True


def _strs(names) -> list:
    return [n.sval for n in (names or ()) if isinstance(n, ast.String)]


class _Walk(Visitor):
    def __init__(self, acc: Access, path: list, temps: set, builtins: set):
        super().__init__()
        self.acc, self.path, self.temps, self.builtins = acc, path, temps, builtins
        self.skip = set()   # ids of target RangeVars, already placed
        self.ctes = set()

    def rel(self, schema, name, temp=False) -> str:
        if not schema and (temp or name in self.temps):
            schema = "pg_temp"
        schema = schema or self.path[0]
        if schema not in SYSTEM_SCHEMAS:
            self.acc.uses.add(f"schema:{schema}")  # the schema must exist first
        return f"{schema}.{name}"

    def rv(self, node: ast.RangeVar) -> str:
        self.skip.add(id(node))
        return self.rel(node.schemaname, node.relname, node.relpersistence == "t")

    def dotted(self, parts: list, kind: str = "") -> str:
        name = self.rel(parts[-2] if len(parts) > 1 else None, parts[-1])
        return f"{kind}:{name}" if kind else name

    def _write(self, ancestors, node):
        # A write anywhere in the tree, such as inside WITH, writes its target.
        self.acc.writes.add(self.rv(node.relation))

    visit_InsertStmt = visit_UpdateStmt = visit_DeleteStmt = visit_MergeStmt = _write

    def visit_RangeVar(self, ancestors, node):
        if id(node) in self.skip:
            return
        if not node.schemaname and node.relname in self.ctes:
            return
        self.acc.reads.add(self.rel(node.schemaname, node.relname))

    def visit_CurrentOfExpr(self, ancestors, node):
        self.acc.uses.add(f"cursor:{node.cursor_name}")

    def visit_FuncCall(self, ancestors, node):
        parts = _strs(node.funcname)
        name = parts[-1]
        if name in SEQUENCE_WRITES | SEQUENCE_READS and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.TypeCast):
                arg = arg.arg
            if isinstance(arg, ast.A_Const) and isinstance(arg.val, ast.String):
                seq = self.dotted(arg.val.sval.split("."))
                (self.acc.writes if name in SEQUENCE_WRITES else self.acc.reads).add(seq)
            return
        if (len(parts) > 1 and parts[0] == "pg_catalog") or (len(parts) == 1 and name in self.builtins):
            return
        self.acc.uses.add(self.dotted(parts, "fn"))
        self.acc.known = False

    def visit_TypeName(self, ancestors, node):
        parts = _strs(node.names)
        if not parts or parts[0] == "pg_catalog" or (len(parts) == 1 and parts[0] in self.builtins):
            return
        self.acc.uses.add(self.dotted(parts, "type"))


class _Ctes(Visitor):
    """The names WITH defines, collected before the walk: FROM comes first in
    the tree, so a query's CTE names must be known before its RangeVars."""

    def __init__(self):
        super().__init__()
        self.names = set()

    def visit_CommonTableExpr(self, ancestors, node):
        self.names.add(node.ctename)


class _RoleNames(Visitor):
    """Every role a tree names (RoleSpec), except PUBLIC, CURRENT_USER and the like."""

    def __init__(self):
        super().__init__()
        self.names = set()

    def visit_RoleSpec(self, ancestors, node):
        if _name(node.roletype) == "ROLESPEC_CSTRING" and node.rolename:
            self.names.add(node.rolename)


def _role_names(node) -> set:
    v = _RoleNames()
    v(node)
    return v.names


NO_ROLE = {"none", "default"}
# Objects named by plain strings in GRANT/REVOKE and DROP.
GRANT_OBJECTS = {"OBJECT_SCHEMA": "schema", "OBJECT_FDW": "fdw", "OBJECT_FOREIGN_SERVER": "server"}
DROP_OBJECTS = {"OBJECT_FDW": "fdw", "OBJECT_FOREIGN_SERVER": "server"}


def _roles(stmt, acc) -> None:
    """Roles are server-wide: CREATE ROLE creates one, GRANT and ALTER ROLE
    change one, and switching to, granting from or owning by one uses it."""
    if isinstance(stmt, ast.CreateRoleStmt):
        acc.creates.add(f"role:{stmt.role}")
    elif isinstance(stmt, ast.DropRoleStmt):
        acc.drops |= {f"role:{n}" for n in _role_names(stmt)}
    elif isinstance(stmt, (ast.AlterRoleStmt, ast.AlterRoleSetStmt)):
        acc.writes |= {f"role:{n}" for n in _role_names(stmt)}
    elif isinstance(stmt, ast.GrantRoleStmt):
        acc.writes |= {f"role:{n}" for n in _role_names(ast.GrantRoleStmt(grantee_roles=stmt.grantee_roles))}
        acc.uses |= {f"role:{p.priv_name}" for p in stmt.granted_roles or () if getattr(p, "priv_name", None)}
    elif isinstance(stmt, ast.GrantStmt):
        acc.writes |= {f"role:{n}" for n in _role_names(stmt)}
        prefix = GRANT_OBJECTS.get(_name(stmt.objtype))
        if prefix and _name(stmt.targtype) == "ACL_TARGET_OBJECT":
            acc.uses |= {f"{prefix}:{o.sval}" for o in stmt.objects or () if isinstance(o, ast.String)}
    elif isinstance(stmt, ast.CreateFdwStmt):
        acc.creates.add(f"fdw:{stmt.fdwname}")
    elif isinstance(stmt, ast.CreateForeignServerStmt):
        acc.creates.add(f"server:{stmt.servername}")
        acc.uses.add(f"fdw:{stmt.fdwname}")
    elif isinstance(stmt, ast.DropStmt) and _name(stmt.removeType) in DROP_OBJECTS:
        prefix = DROP_OBJECTS[_name(stmt.removeType)]
        acc.drops |= {f"{prefix}:{o.sval}" for o in stmt.objects or () if isinstance(o, ast.String)}
    elif isinstance(stmt, ast.VariableSetStmt):
        if stmt.name in ("role", "session_authorization") and _name(stmt.kind) == "VAR_SET_VALUE":
            for arg in stmt.args or ():
                if isinstance(arg, ast.A_Const) and isinstance(arg.val, ast.String) \
                        and arg.val.sval.lower() not in NO_ROLE:
                    acc.uses.add(f"role:{arg.val.sval}")
    else:
        acc.uses |= {f"role:{n}" for n in _role_names(stmt)}


def _statement(stmt, w: _Walk) -> None:
    acc = w.acc
    _roles(stmt, acc)
    ctes = _Ctes()
    ctes(stmt)
    w.ctes |= ctes.names
    if isinstance(stmt, ast.ExplainStmt):
        analyze = any(o.defname == "analyze" for o in (stmt.options or ()))
        inner = Access()
        _statement(stmt.query, _Walk(inner, w.path, w.temps, w.builtins))
        acc.reads |= inner.reads | ((set() if analyze else inner.writes))
        acc.uses |= inner.uses
        acc.known = inner.known
        if analyze:
            acc.writes |= inner.writes
        return
    if isinstance(stmt, (ast.InsertStmt, ast.UpdateStmt, ast.DeleteStmt, ast.MergeStmt)):
        acc.writes.add(w.rv(stmt.relation))
    elif isinstance(stmt, ast.CopyStmt):
        if stmt.relation is not None:
            (acc.writes if stmt.is_from else acc.reads).add(w.rv(stmt.relation))
    elif isinstance(stmt, ast.TruncateStmt):
        for r in stmt.relations:
            name = w.rv(r)
            acc.writes.add(name)
            acc.truncates.add(name)
    elif isinstance(stmt, (ast.AlterTableStmt, ast.IndexStmt, ast.RefreshMatViewStmt, ast.AlterSeqStmt)):
        target = stmt.sequence if isinstance(stmt, ast.AlterSeqStmt) else stmt.relation
        if target is not None:
            acc.writes.add(w.rv(target))
    elif isinstance(stmt, ast.CreateStmt):
        acc.creates.add(w.rv(stmt.relation))
        for parent in stmt.inhRelations or ():
            acc.writes.add(w.rv(parent))
    elif isinstance(stmt, ast.CreateTableAsStmt):
        name = w.rv(stmt.into.rel)
        acc.creates.add(name)
        acc.writes.add(name)
    elif isinstance(stmt, ast.ViewStmt):
        acc.creates.add(w.rv(stmt.view))
    elif isinstance(stmt, ast.CreateSeqStmt):
        acc.creates.add(w.rv(stmt.sequence))
    elif isinstance(stmt, ast.CreateFunctionStmt):
        acc.creates.add(w.dotted(_strs(stmt.funcname), "fn"))
    elif isinstance(stmt, ast.CompositeTypeStmt):
        name = w.rv(stmt.typevar)
        acc.creates.add(f"type:{name}")
    elif isinstance(stmt, ast.CreateEnumStmt):
        acc.creates.add(w.dotted(_strs(stmt.typeName), "type"))
    elif isinstance(stmt, ast.CreateDomainStmt):
        acc.creates.add(w.dotted(_strs(stmt.domainname), "type"))
    elif isinstance(stmt, ast.CreateSchemaStmt):
        acc.creates.add(f"schema:{stmt.schemaname}")
    elif isinstance(stmt, ast.DeclareCursorStmt):
        acc.creates.add(f"cursor:{stmt.portalname}")
    elif isinstance(stmt, (ast.FetchStmt, ast.ClosePortalStmt)):
        if stmt.portalname:
            acc.uses.add(f"cursor:{stmt.portalname}")
        return
    elif isinstance(stmt, ast.DropStmt):
        kind = _name(stmt.removeType)
        if kind == "OBJECT_SCHEMA":
            acc.drops |= {f"schema:{o.sval}" for o in stmt.objects or () if isinstance(o, ast.String)}
        for obj in stmt.objects or ():
            if kind in ("OBJECT_FUNCTION", "OBJECT_PROCEDURE", "OBJECT_ROUTINE") and isinstance(obj, ast.ObjectWithArgs):
                acc.drops.add(w.dotted(_strs(obj.objname), "fn"))
            elif kind in ("OBJECT_TYPE", "OBJECT_DOMAIN") and isinstance(obj, ast.TypeName):
                acc.drops.add(w.dotted(_strs(obj.names), "type"))
            elif kind in RELATION_KINDS and isinstance(obj, tuple) and _strs(obj):
                acc.drops.add(w.dotted(_strs(obj)))
    elif isinstance(stmt, ast.TransactionStmt):
        kind = _name(stmt.kind)
        acc.txn = {"TRANS_STMT_BEGIN": ("begin", None), "TRANS_STMT_START": ("begin", None),
                   "TRANS_STMT_COMMIT": ("commit", None), "TRANS_STMT_ROLLBACK": ("rollback", None),
                   "TRANS_STMT_SAVEPOINT": ("savepoint", stmt.savepoint_name),
                   "TRANS_STMT_RELEASE": ("release", stmt.savepoint_name),
                   "TRANS_STMT_ROLLBACK_TO": ("rollback_to", stmt.savepoint_name)}.get(kind)
        return
    elif isinstance(stmt, ast.VariableSetStmt):
        acc.session = True
        if stmt.name == "search_path":
            if _name(stmt.kind) == "VAR_SET_VALUE":
                acc.search_path = [a.val.sval for a in stmt.args or ()
                                   if isinstance(a, ast.A_Const) and isinstance(a.val, ast.String)
                                   and a.val.sval != "$user"] or ["public"]
            else:
                acc.search_path = ["public"]
        return
    elif isinstance(stmt, ast.DiscardStmt):
        acc.session = True
        return
    elif isinstance(stmt, (ast.DoStmt, ast.CallStmt, ast.ExecuteStmt)):
        acc.known = False
    elif isinstance(stmt, ast.SelectStmt) and stmt.intoClause is not None:
        name = w.rv(stmt.intoClause.rel)
        acc.creates.add(name)
        acc.writes.add(name)
    w(stmt)
    if isinstance(stmt, ast.ViewStmt) or (isinstance(stmt, ast.CreateTableAsStmt)
                                          and _name(stmt.objtype) == "OBJECT_MATVIEW"):
        name = next(iter(acc.creates))
        acc.view_sources[name] = set(acc.reads)
        if isinstance(stmt, ast.ViewStmt):
            acc.views[name] = set(acc.reads)


def access(sql: str, search_path: list, temps: set | None = None, builtins: set | None = None) -> Access:
    acc = Access()
    try:
        raws = pglast.parse_sql(sql)
    except Exception:
        acc.known = False
        return acc
    path = list(search_path) or ["public"]
    for raw in raws:
        _statement(raw.stmt, _Walk(acc, path, set(temps or ()), _builtins() if builtins is None else builtins))
    return acc


def roles(sql: str) -> Access:
    """Only the server-wide objects a statement creates, changes, drops and
    uses (roles, and the schemas, wrappers and servers GRANT names): for
    ledgers recorded before these were tracked."""
    acc = Access()
    try:
        raws = pglast.parse_sql(sql)
    except Exception:
        return acc
    for raw in raws:
        _roles(raw.stmt, acc)
    return acc
