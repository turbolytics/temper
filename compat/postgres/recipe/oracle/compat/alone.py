"""Run each difference alone, with PostgreSQL's inputs.

After the in-order replay, every statement that differed runs again on
fresh databases with only the setup it needs: the earlier statements that
created or wrote what it depends on (from the ledger's reads and writes),
its session's SET statements and its open transaction. Replaying that setup
on the product would repeat the product's mistakes, so every table and
sequence the statement reads whose contents then differ is overwritten on
the product with PostgreSQL's. Then:

- PostgreSQL's isolated answer differs from its in-order one, a setup
  statement fails on PostgreSQL, the copy fails, or the product crashes or
  times out: unverified, and the statement keeps counting.
- The product matches PostgreSQL: a knock-on.
- The product still differs: a root difference.
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pglast
import psycopg
from pglast import ast
from psycopg import sql as q

from compat import db, replay
from compat.access import roles as _role_access
from compat.graph import DIVERGING
from compat.tag import _name
from compat.tag import ordered

CHECKED = ("differs", "documented")
BATCH = 500
RESET_TRIES = 3  # transient errors (YugabyteDB's "expired transaction") retried before giving up


INFRASTRUCTURE = ("insufficient disk", "no space left on device")


class _Unverified(Exception):
    """A check that can't say knock-on or root. `code` names the reason."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class InfrastructureError(Exception):
    """The machine running the check failed, not the product: the run stops."""


def infrastructure(text: str | None) -> bool:
    """Whether an error message names a failure of the machine, such as a full disk."""
    low = (text or "").lower()
    return any(m in low for m in INFRASTRUCTURE)


def _ok(line) -> bool:
    return not (line.get("a") or {}).get("sqlstate")


def _index(lines: list) -> dict:
    """name -> the indices of the statements that write or create it."""
    idx = {}
    for i, L in enumerate(lines):
        for n in set(L.get("writes", ())) | set(L.get("creates", ())):
            idx.setdefault(n, []).append(i)
    return idx


def _setup_indices(target: int, lines: list, shared: list, index: dict | None = None) -> list:
    """The earlier statements the target needs: every statement since an
    object's latest creation that wrote it, for every object the target or an
    included statement reads, writes or uses, until nothing new is needed;
    plus the target file's session statements and open transaction."""
    t = lines[target]
    index = _index(lines) if index is None else index

    def in_stream(i):
        if shared[target]:
            return shared[i]
        return not shared[i] and lines[i]["file"] == t["file"]

    def deps(L):
        return set(L.get("reads", ())) | set(L.get("uses", ())) | set(L.get("writes", ()))

    own = [i for i in range(target) if in_stream(i) and lines[i]["file"] == t["file"]]
    keep = _last_settings([i for i in own if lines[i].get("session") and _ok(lines[i])], lines)
    begin = None
    for i in own:
        txn = lines[i].get("txn")
        if txn and txn[0] == "begin":
            begin = i
        elif txn and txn[0] in ("commit", "rollback"):
            begin = None
    if begin is not None:
        keep |= {i for i in own if i >= begin and _ok(lines[i])}
    latest = {}

    def latest_creation(n):
        """The last creation of n before the target, or -1."""
        if n not in latest:
            made = [i for i in index.get(n, ()) if i < target and in_stream(i) and _ok(lines[i])
                    and n in lines[i].get("creates", ())]
            latest[n] = made[-1] if made else -1
        return latest[n]

    def _older_incarnation(i, n):
        """Statement i also depends on an object created again after it: it
        refers to the older one, which the setup never makes."""
        return any(latest_creation(d) > i for d in deps(lines[i]) - {n})

    todo = list(deps(t))
    for i in keep:
        todo.extend(deps(lines[i]))
    seen = set()
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        writers = [i for i in index.get(n, ()) if i < target and in_stream(i) and _ok(lines[i])]
        created = [i for i in writers if n in lines[i].get("creates", ())]
        since = created[-1] if created else -1  # earlier history of a created object is gone
        for i in writers:
            if i >= since and i not in keep and not _older_incarnation(i, n):
                keep.add(i)
                todo.extend(deps(lines[i]))
    return sorted(keep)


def _session_key(sql: str):
    """Which session setting a SET, RESET or DISCARD statement sets: its
    variable, "*" for RESET ALL / DISCARD ALL, or None for SET LOCAL (it ends
    with its transaction) and what can't be parsed."""
    try:
        stmt = pglast.parse_sql(sql)[0].stmt
    except Exception:
        return None
    if isinstance(stmt, ast.VariableSetStmt):
        if stmt.is_local:
            return None
        if _name(stmt.kind) == "VAR_RESET_ALL":
            return "*"
        return stmt.name
    if isinstance(stmt, ast.DiscardStmt):
        target = _name(stmt.target)
        return "*" if target == "DISCARD_ALL" else target
    return None


def _last_settings(session: list, lines: list) -> set:
    """Of a file's session statements, only the last setting of each
    variable matters; RESET ALL or DISCARD ALL clears what came before, and
    SET SESSION AUTHORIZATION resets the role."""
    keep, seen = set(), set()
    for i in reversed(session):
        k = _session_key(lines[i]["sql"])
        if k is None or k in seen:
            continue
        keep.add(i)
        if k == "*":
            break
        seen.add(k)
        if k == "session_authorization":
            seen.add("role")
    return keep


def setup_for(target: int, lines: list, stmts: list, shared: list) -> list:
    """The earlier statements the target needs, in their original order."""
    return [stmts[i] for i in _setup_indices(target, lines, shared)]


def _inputs(target_line: dict, setup_lines: list) -> list:
    """What the target reads, plus what any setup object it reads was built
    from (a view's sources, a CREATE TABLE AS's inputs)."""
    built = {}
    for L in setup_lines:
        for n in L.get("creates", ()):
            built[n] = set(L.get("reads", ()))
    out, todo = set(), list(target_line.get("reads", ()))
    while todo:
        n = todo.pop()
        if n not in out:
            out.add(n)
            todo.extend(built.get(n, ()))
    return sorted(n for n in out if not n.startswith(("fn:", "type:")))


def _run(sides, stmt, side, subj, sql=None):
    conn = sides.get(side)
    try:
        r = replay.execute(conn, stmt, side, sql=sql, alone=True, mirror=_mirror(sides) if side == "b" else None,
                           timeout_s=subj.client_timeout_s if side == "b" else 0)
    except psycopg.OperationalError as e:
        sides.conns.pop(side, None)
        if side != "b":
            raise  # PostgreSQL itself failing stops the run
        if infrastructure(str(e)):
            raise InfrastructureError(str(e).splitlines()[0][:200]) from e
        raise _Unverified("product_crashed", f"the product's connection dropped: {str(e).splitlines()[0][:200]}")
    if r.get("timeout"):
        sides.conns.pop(side, None)
        raise _Unverified("product_timeout" if side == "b" else "postgres_timeout", f"timed out on side {side}")
    if infrastructure(r.get("error")):
        raise InfrastructureError(f"side {side}: {r['error'].splitlines()[0][:200]}")
    return r


def _ident(name: str):
    schema, rel = name.split(".", 1)
    return q.Identifier(schema, rel)


FINGERPRINT = "SELECT count(*), md5(coalesce(string_agg(md5(x::text), ',' ORDER BY md5(x::text)), '')) FROM {} x"


def _mirror(sides):
    """The sides' ClickHouse mirror, for a subject whose tables are mirrored."""
    return getattr(sides, "mirror", None)


def _fingerprint(sides, conn, name: str):
    """A table's contents as (row count, digest). For a mirrored subject the
    rows are fetched with the plainest scan there is and digested here: the
    query above casts a whole row, which pg_clickhouse refuses on a foreign
    table, and a check must not depend on what it is checking."""
    if _mirror(sides) is None:
        return conn.execute(q.SQL(FINGERPRINT).format(_ident(name))).fetchone()
    rows = conn.execute(q.SQL("SELECT * FROM {}").format(_ident(name))).fetchall()
    keys = sorted(json.dumps(r, default=str) for r in rows)
    return len(rows), hashlib.md5("\n".join(keys).encode()).hexdigest()


def _as_harness(conn):
    """Switch a session that a setup moved to another role back to the
    harness's user; returns what to restore, or None."""
    su, cu = conn.execute("SELECT session_user, current_user").fetchone()
    if su == cu == db.USER:
        return None
    conn.execute("RESET SESSION AUTHORIZATION")
    return su, cu


def _restore(conn, saved) -> None:
    if not saved:
        return
    su, cu = saved
    if su != db.USER:
        conn.execute(q.SQL("SET SESSION AUTHORIZATION {}").format(q.Identifier(su)))
    if cu != su:
        conn.execute(q.SQL("SET ROLE {}").format(q.Identifier(cu)))


def _copy(sides, inputs: list) -> list:
    """Give the product PostgreSQL's contents for every input that differs,
    as the harness's user: the setup may have switched to a role that can't."""
    a, b = sides.get("a"), sides.get("b")
    saved = {}
    for side, conn in (("a", a), ("b", b)):
        try:
            saved[side] = _as_harness(conn)
        except psycopg.Error as e:
            raise _Unverified("copy_failed", f"couldn't switch side {side} back to the harness's user: {str(e).splitlines()[0][:200]}")
    try:
        return _copy_inputs(sides, a, b, inputs)
    finally:
        for side, conn in (("a", a), ("b", b)):
            try:
                _restore(conn, saved.get(side))
            except psycopg.Error:
                pass  # the target then runs as the harness; PostgreSQL's answer check catches a change


def _copy_inputs(sides, a, b, inputs: list) -> list:
    copied = []
    for name in inputs:
        try:
            kind = a.execute("SELECT relkind FROM pg_class WHERE oid = to_regclass(%s)", (name,)).fetchone()
        except psycopg.Error as e:
            if infrastructure(str(e)):
                raise InfrastructureError(str(e).splitlines()[0][:200]) from e
            raise _Unverified("copy_failed", f"couldn't look up {name} on PostgreSQL: {e}")
        if not kind:
            continue
        try:
            if kind[0] == "S":
                want = a.execute(q.SQL("SELECT last_value, is_called FROM {}").format(_ident(name))).fetchone()
                try:
                    have = b.execute(q.SQL("SELECT last_value, is_called FROM {}").format(_ident(name))).fetchone()
                except psycopg.Error:
                    have = None
                if have != want:
                    b.execute("SELECT setval(%s, %s, %s)", (name, want[0], want[1] == "t" or want[1] is True))
                    copied.append(name)
            elif kind[0] in ("r", "p"):
                want = _fingerprint(sides, a, name)
                try:
                    have = _fingerprint(sides, b, name)
                except psycopg.Error:
                    have = None
                if have != want:
                    rows = a.execute(q.SQL("SELECT * FROM {}").format(_ident(name))).fetchall()
                    b.execute(q.SQL("TRUNCATE {}").format(_ident(name)))
                    if rows and _mirror(sides):
                        # One statement per batch: ClickHouse writes a data
                        # part for every INSERT, so a row at a time takes
                        # minutes for a table of ten thousand rows.
                        one = q.SQL("({})").format(q.SQL(", ").join(q.Placeholder() * len(rows[0])))
                        step = max(1, min(1000, 30000 // len(rows[0])))
                        for i in range(0, len(rows), step):
                            chunk = rows[i:i + step]
                            b.execute(q.SQL("INSERT INTO {} VALUES {}").format(
                                _ident(name), q.SQL(", ").join([one] * len(chunk))), [v for r in chunk for v in r])
                    elif rows:
                        ins = q.SQL("INSERT INTO {} VALUES ({})").format(
                            _ident(name), q.SQL(", ").join(q.Placeholder() * len(rows[0])))
                        with b.cursor() as cur:
                            for i in range(0, len(rows), BATCH):
                                cur.executemany(ins, rows[i:i + BATCH])
                    copied.append(name)
        except psycopg.OperationalError as e:
            sides.conns.pop("b", None)
            if infrastructure(str(e)):
                raise InfrastructureError(str(e).splitlines()[0][:200]) from e
            raise _Unverified("product_crashed", f"the product's connection dropped while copying {name}: {e}")
        except psycopg.Error as e:
            if infrastructure(str(e)):
                raise InfrastructureError(str(e).splitlines()[0][:200]) from e
            raise _Unverified("copy_failed", f"couldn't copy PostgreSQL's {name} into the product: {str(e).splitlines()[0][:200]}")
    return copied


def _reset(sides) -> None:
    """Drop the check's databases on every side. A product that died is
    restarted by Docker, so wait for it as the main replay does; a product
    that keeps failing makes this check unverified. PostgreSQL failing raises."""
    sides.close()
    if _mirror(sides):
        _mirror(sides).reset()
    for side in db.SIDES:
        if side != "b":
            db.drop_db(sides.subject, side, sides.name(side))
            continue
        deadline = time.time() + replay.reconnect_wait_s(sides.subject)
        tries = 0
        while True:
            try:
                db.drop_db(sides.subject, side, sides.name(side))
                sides.get(side)  # creates it again; YugabyteDB may still be dropping it
                break
            except psycopg.OperationalError as e:
                if infrastructure(str(e)):
                    raise InfrastructureError(str(e).splitlines()[0][:200]) from e
                if time.time() > deadline:
                    raise _Unverified("transient", f"couldn't reset the product's database: {str(e).splitlines()[0][:200]}")
            except psycopg.Error as e:
                if infrastructure(str(e)):
                    raise InfrastructureError(str(e).splitlines()[0][:200]) from e
                tries += 1
                if tries >= RESET_TRIES:
                    raise _Unverified("transient", f"couldn't reset the product's database: {str(e).splitlines()[0][:200]}")
            time.sleep(1)


def _drop_roles(sides, names) -> None:
    """Roles outlive databases: drop the ones this setup creates, so a role
    left by the main pass or an earlier check doesn't make CREATE ROLE fail."""
    for side in db.SIDES:
        conn = sides.get(side)
        for name in names:
            ident = q.Identifier(name)
            try:
                conn.execute(q.SQL("DROP ROLE IF EXISTS {}").format(ident))
            except psycopg.Error:
                try:
                    conn.execute(q.SQL("DROP OWNED BY {}").format(ident))
                    conn.execute(q.SQL("DROP ROLE IF EXISTS {}").format(ident))
                except psycopg.Error:
                    pass  # it owns objects elsewhere; CREATE ROLE then fails and the check says so


def run_alone(subject: str, setup: list, target, inputs: list, timeout_ms: int = 30000, sql: str | None = None,
              roles: tuple = (), pool=None) -> dict:
    """Run the setup and the target on fresh databases. With a pool, the
    databases come from it and go back to it; without one, the `alone`
    databases are dropped and created again."""
    subj = db.SUBJECTS[subject]
    out = {"a": None, "a2": None, "b": None, "error": None, "code": None, "copied": [], "setup": len(setup)}
    try:
        name = pool.take() if pool else "alone"
    except _Unverified as e:
        out["error"], out["code"] = str(e), e.code
        return out
    sides = replay._Sides(subject, name, timeout_ms)
    try:
        if pool is None:
            _reset(sides)
        elif _mirror(sides):
            _mirror(sides).reset()
        _drop_roles(sides, roles)
        for s in setup:
            for side in ("a", "a2", "b"):
                r = _run(sides, s, side, subj)
                if r.get("sqlstate") and side != "b":
                    # The product may fail a setup statement: that is its own
                    # divergence, which the copy repairs. PostgreSQL may not.
                    raise _Unverified("setup_failed", f"setup failed on PostgreSQL at {s.file}:{s.line}: {r['sqlstate']}")
        out["copied"] = _copy(sides, inputs)
        for side in ("a", "a2", "b"):
            out[side] = _run(sides, target, side, subj, sql=sql)
    except _Unverified as e:
        out["error"], out["code"] = str(e), e.code
    finally:
        if pool is None:
            sides.drop()
        else:
            sides.close()
            if _mirror(sides):
                _mirror(sides).reset()
            pool.done(name)
    return out


def decide(line: dict, alone: dict) -> dict:
    rec = {"setup": alone.get("setup", 0), "copied": alone.get("copied", [])}
    is_ordered = ordered(line["sql"])
    a, a2, b = alone.get("a"), alone.get("a2"), alone.get("b")
    if alone.get("error"):
        rec.update(result="unverified", why=alone["error"], code=alone.get("code"))
    elif not replay._same(replay._masked(a), replay._masked(a2), is_ordered):
        rec.update(result="unverified", why="PostgreSQL disagreed with itself when run alone", code="postgres_changed")
    elif replay.answer_key(a, is_ordered) != line.get("akey"):
        rec.update(result="unverified", why="PostgreSQL's answer changed when run alone, so the setup missed something",
                   code="postgres_changed")
    elif replay._same(replay._masked(a), replay._masked(b), is_ordered):
        rec.update(result="knock_on", why="matches PostgreSQL when run alone with PostgreSQL's inputs")
    else:
        rec.update(result="root", why="still differs when run alone with PostgreSQL's inputs")
    return rec


DIVERGED = DIVERGING | {"drift"}  # a knock-on's own state change diverged too


def _find(ref: dict, before: int, pos: dict):
    """The ledger position a root reference names. Several statements can
    share a file and line, so a reference carries its position "n"; one
    without it names the latest such statement before the knock-on."""
    if ref.get("n") is not None:
        return ref["n"]
    earlier = [k for k in pos.get((ref["file"], ref["line"]), ()) if k < before]
    return max(earlier) if earlier else None


def _ref(j: int, lines: list) -> dict:
    return {"file": lines[j]["file"], "line": lines[j]["line"], "n": j}


ABORTED = "25P02"  # current transaction is aborted


def _aborted_by(j: int, lines: list):
    """For a line Blocked because the product's transaction was aborted: the
    statement in that transaction that errored on the product but not on
    PostgreSQL. None when there is none."""
    f = lines[j]["file"]
    for k in range(j - 1, -1, -1):
        L = lines[k]
        if L["file"] != f:
            break
        a, b = L.get("a") or {}, L.get("b") or {}
        if b.get("sqlstate") and b.get("sqlstate") != ABORTED and not a.get("sqlstate") \
                and L["outcome"] in DIVERGING:
            return k
        txn = L.get("txn")
        if txn and txn[0] == "begin":
            break
    return None


def _first_cause(j: int, lines: list, pos: dict) -> int:
    """Follow a root that is itself a knock-on back to the statement that started it."""
    while lines[j]["outcome"] == "drift":
        if lines[j].get("root"):
            k = _find(lines[j]["root"], j, pos)
        elif (lines[j].get("b") or {}).get("sqlstate") == ABORTED:
            k = _aborted_by(j, lines)
        else:
            k = None
        if k is None or k >= j:
            break
        j = k
    return j


def _cause(i: int, rec: dict, setup: list, pos: dict, lines: list, prove=None):
    """(root position, via) for the statement at i that matched alone: an
    earlier statement it depends on that diverged. None when nothing it
    depends on diverged, so the difference is its own. prove(table) names
    the setup write after which a copied table differs, when no visibly
    diverged write explains the copy."""
    cand = lines[i].get("candidate")
    if cand:
        j = _find(cand["root"], i, pos)
        if j is not None:
            return _first_cause(j, lines, pos), cand["via"]
    copied = set(rec["copied"])
    diverged = [j for j in setup if lines[j]["outcome"] in DIVERGED]
    for j in reversed(diverged):
        hit = sorted(set(lines[j].get("writes", ())) & copied)
        if hit:
            return _first_cause(j, lines, pos), hit
    for table in sorted(copied):
        w = prove(table) if prove else None
        if w is not None:
            return w, [table]
    if diverged:
        j = diverged[-1]
        L = lines[j]
        via = sorted(set(L.get("writes", ())) | set(L.get("creates", ()))) or [L["sql"][:60]]
        return _first_cause(j, lines, pos), via
    return None


def _stores_other_rows(subject: str, setup: list, table: str, timeout_ms: int = 30000):
    """Run setup on PostgreSQL and the product and compare one table: True
    when it differs, False when it matches, None when it can't be told."""
    subj = db.SUBJECTS[subject]
    sides = replay._Sides(subject, "alone", timeout_ms)
    try:
        _reset(sides)
        for st in setup:
            for side in ("a", "b"):
                r = _run(sides, st, side, subj)
                if r.get("sqlstate") and side == "a":
                    return None
        want = _fingerprint(sides, sides.get("a"), table)
        try:
            have = _fingerprint(sides, sides.get("b"), table)
        except psycopg.Error:
            return True  # the product lost or never made the table
        return have != want
    except (_Unverified, psycopg.Error):
        return None
    finally:
        sides.drop()


def _culprit(subject, table, idx, lines, stmts, timeout_ms, memo):
    """The setup write after which the table starts to differ, and stays
    different through the last one; None when no write is proven."""
    writers = [j for j in idx if table in lines[j].get("writes", ())]
    found, before = None, False
    for w in writers:
        key = (w, table)
        if key not in memo:
            memo[key] = _stores_other_rows(subject, [stmts[j] for j in idx if j <= w], table, timeout_ms)
        now = memo[key]
        if now is None:
            return None
        if now and not before:
            found = w
        elif not now:
            found = None
        before = now
    return found if before else None


def _count_write(line: dict, table: str) -> None:
    """A write proven to store other rows is the difference that counts."""
    if line["outcome"] in DIVERGED:
        return
    line["was"] = {"outcome": line["outcome"], "reason": line.get("reason")}
    line["outcome"] = "differs"
    line["reason"] = f"its output matched, but it stored different rows in {table}"
    # The proof is this write's isolated result: a resumed run leaves it be.
    line["isolated"] = {"result": "root", "setup": 0, "copied": [], "stored": table,
                        "why": f"stored different rows in {table} than PostgreSQL, proven by replaying the writes"}


def _blame(line: dict, root: dict, via: list) -> None:
    """Make a confirmed knock-on Blocked, pointing at its root."""
    line["was"] = {"outcome": line["outcome"], "reason": line.get("reason")}
    line["outcome"] = "drift"
    line["root"], line["via"] = root, via
    line["reason"] = f"state diverged earlier: {via[0]} at {root['file']}:{root['line']}"


def _prepare(files: list, lines: list) -> tuple:
    """The corpus statements beside the ledger lines, and whether each one's
    file shares a database. Adds role access to lines recorded before roles
    were tracked."""
    stmts, shared = [], []
    for f in files:
        for s in f.statements:
            stmts.append(s)
            shared.append(f.shared_db)
    if len(stmts) != len(lines):
        raise RuntimeError(f"ledger has {len(lines)} lines for {len(stmts)} statements")
    for L in lines:
        r = _role_access(L.get("sql", ""))
        for key, extra in (("creates", r.creates), ("writes", r.writes), ("uses", r.uses)):
            if extra - set(L.get(key, ())):
                L[key] = sorted(set(L.get(key, ())) | extra)
    return stmts, shared


def _isolate(subject: str, i: int, lines: list, stmts: list, shared: list, index: dict, timeout_ms: int,
             pool=None) -> tuple:
    """Run line i alone; returns (decide's record, the setup's indices)."""
    line = lines[i]
    idx = _setup_indices(i, lines, shared, index)
    setup_lines = [lines[j] for j in idx]
    made = sorted({n[5:] for L in setup_lines for n in L.get("creates", ()) if n.startswith("role:")})
    out = run_alone(subject, [stmts[j] for j in idx], stmts[i], _inputs(line, setup_lines),
                    timeout_ms, sql=line.get("sent"), roles=made, pool=pool)
    return decide(line, out), idx


def pass1(ledger: Path, subject: str) -> Path:
    """Pass 1's ledger: the kept copy when part B already wrote the ledger."""
    d = Path(ledger) / subject
    kept = d / "outcomes.pass1.jsonl"
    return kept if kept.exists() else d / "outcomes.jsonl"


def candidates(lines) -> list:
    """The indices of the lines pass 2 checks."""
    return [i for i, L in enumerate(lines) if L["outcome"] in CHECKED and "isolated" not in L]


def shard_of(i: int, run: int, of: int) -> int:
    """The shard that checks line i in a run. Each run deals the lines one
    shard further on, so the two runs of a line use different stacks."""
    return (i + run - 1) % of


def shard_path(ledger: Path, subject: str, run: int, shard: int) -> Path:
    return Path(ledger) / subject / "isolate" / f"run-{run}.shard-{shard}.jsonl"


def read_shard(path: Path) -> tuple:
    """A shard file's header and its verdicts by line index. A last line cut
    by a stopped run is ignored, so that check runs again."""
    header, done = None, {}
    if not path.exists():
        return header, done
    for raw in path.read_text().splitlines():
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            break  # only the last line can be cut: each line is flushed whole
        if "header" in row:
            header = row["header"]
        else:
            done[row["i"]] = row["rec"]
    return header, done


def isolate_shard(subject: str, files: list, ledger: Path, shard: int, of: int, run: int,
                  limit: int | None = None, pool=None, timeout_ms: int = 30000) -> int:
    """Part A: run this shard's candidates alone and write each raw verdict
    to the shard file. Never writes the ledger. Returns how many of the
    shard's candidates are left."""
    src = pass1(ledger, subject)
    raw = src.read_bytes()
    lines = [json.loads(l) for l in raw.decode().splitlines()]
    stmts, shared = _prepare(files, lines)
    index = _index(lines)
    header = {"subject": subject, "run": run, "shard": shard, "of": of,
              "pass1_sha256": hashlib.sha256(raw).hexdigest()}
    path = shard_path(ledger, subject, run, shard)
    old, done = read_shard(path)
    if old is not None and old != header:
        raise RuntimeError(f"{path} was written for {old}, not {header}: remove it to start this shard again")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Rewrite what was read, which drops a cut last line, then append.
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"header": header}) + "\n"
                   + "".join(json.dumps({"i": i, "rec": r}) + "\n" for i, r in done.items()))
    tmp.replace(path)
    mine = [i for i in candidates(lines) if shard_of(i, run, of) == shard]
    checked = 0
    with path.open("a") as f:
        for i in mine:
            if i in done:
                continue
            if limit is not None and checked >= limit:
                break
            rec, _ = _isolate(subject, i, lines, stmts, shared, index, timeout_ms, pool)
            f.write(json.dumps({"i": i, "rec": rec}) + "\n")
            f.flush()
            done[i] = rec
            checked += 1
    return sum(1 for i in mine if i not in done)


EXIT_DONE, EXIT_MORE, EXIT_INFRASTRUCTURE = 0, 3, 4


def run_shard(subject: str, files: list, ledger: Path, shard: int, of: int, run: int,
              limit: int | None = None, pool=None, timeout_ms: int = 30000) -> int:
    """isolate_shard as an exit code: 0 when the shard is done, 3 when it
    stopped at the limit with checks left, 4 when the machine or PostgreSQL
    failed. A failed check writes no verdict, so a rerun checks it again."""
    try:
        left = isolate_shard(subject, files, ledger, shard, of, run, limit, pool, timeout_ms)
    except (InfrastructureError, psycopg.Error) as e:
        print(f"shard {shard}/{of}, run {run}: infrastructure failed: {str(e).splitlines()[0][:300] if str(e) else e!r}",
              file=sys.stderr)
        return EXIT_INFRASTRUCTURE
    return EXIT_MORE if left else EXIT_DONE


def _settle(i: int, rec: dict, lines: list, idx: list, pos: dict, memo: dict, subject: str, stmts: list,
            timeout_ms: int) -> None:
    """Give line i its isolated result. A knock-on needs a cause: an earlier
    statement it depends on that diverged. Without one it is a root."""
    line = lines[i]
    if rec["result"] == "knock_on":
        def prove(table):
            return _culprit(subject, table, idx, lines, stmts, timeout_ms, memo)
        cause = _cause(i, rec, idx, pos, lines, prove)
        if cause:
            j, via = cause
            if lines[j]["outcome"] not in DIVERGED:
                _count_write(lines[j], via[0])
            _blame(line, _ref(j, lines), via)
        else:
            rec.update(result="root", why="matches when run alone, but nothing it depends on "
                                          "diverged, so the difference is its own")
    line["isolated"] = rec


def _agree(raws: list) -> dict:
    """One isolated record from each run's raw record: the verdict when the
    runs agree, unverified when they don't. Every raw record is kept."""
    first = raws[0]
    rec = dict(first)
    if any(r["result"] != first["result"] for r in raws[1:]):
        rec = {"setup": first.get("setup", 0), "copied": first.get("copied", []), "result": "unverified",
               "why": "the runs decided differently: " + ", ".join(r["result"] for r in raws),
               "code": "runs_disagree"}
    rec["runs"] = raws
    return rec


def _verdicts(subject: str, ledger: Path, runs: int, sha: str) -> dict:
    """{(run, line index): raw record} from every shard file, refusing shard
    files written for another pass 1 or two shard counts in one run."""
    out = {}
    for run in range(1, runs + 1):
        counts = {}
        for path in sorted((Path(ledger) / subject / "isolate").glob(f"run-{run}.shard-*.jsonl")):
            header, done = read_shard(path)
            if header is None or header.get("pass1_sha256") != sha:
                raise SystemExit(f"{path} was written for another pass 1: rerun part A for run {run}")
            counts.setdefault(header["of"], []).append(path.name)
            for i, rec in done.items():
                out[(run, i)] = rec
        if len(counts) > 1:
            raise SystemExit(f"run {run} has shard files for two shard counts ({sorted(counts)}): "
                             f"remove the run's shard files and rerun part A")
    return out


def merge(subject: str, files: list, ledger: Path, runs: int, timeout_ms: int = 30000) -> dict:
    """Part B: walk pass 1's ledger in order, settle each candidate from the
    runs' raw verdicts, and write the ledger once. Returns counts by result."""
    from compat import provenance
    d = Path(ledger) / subject
    src = pass1(ledger, subject)
    raw = src.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    replayed = provenance.last(ledger, subject, "replay")
    if replayed and replayed["sha256"] != sha:
        raise SystemExit(f"{src} changed after the replay stage wrote it at {replayed['at']}: rerun the replay")
    lines = [json.loads(l) for l in raw.decode().splitlines()]
    stmts, shared = _prepare(files, lines)
    found = _verdicts(subject, ledger, runs, sha)
    cands = candidates(lines)
    for run in range(1, runs + 1):
        for i in cands:
            if (run, i) not in found:
                L = lines[i]
                raise SystemExit(f"run {run} has no verdict for line {i} ({L['file']}:{L['line']}): "
                                 f"finish run {run}'s shards first")
    kept = d / "outcomes.pass1.jsonl"
    if not kept.exists():
        tmp = kept.with_suffix(".tmp")
        tmp.write_bytes(raw)
        tmp.replace(kept)
    index = _index(lines)
    pos = {}
    for k, L in enumerate(lines):
        pos.setdefault((L["file"], L["line"]), []).append(k)
    memo = {}
    counts = {}
    for i in cands:
        rec = _agree([found[(run, i)] for run in range(1, runs + 1)])
        _settle(i, rec, lines, _setup_indices(i, lines, shared, index), pos, memo, subject, stmts, timeout_ms)
        counts[rec["result"]] = counts.get(rec["result"], 0) + 1
    out = d / "outcomes.jsonl"
    tmp = out.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(l) + "\n" for l in lines))
    tmp.replace(out)
    provenance.record(ledger, subject, "isolate")
    return counts


def clear(ledger: Path, subject: str) -> None:
    """Remove the last pass 2's files. A new pass 1 calls it, so part A never
    reads a pass 1 that no longer exists."""
    import shutil
    d = Path(ledger) / subject
    (d / "outcomes.pass1.jsonl").unlink(missing_ok=True)
    shutil.rmtree(d / "isolate", ignore_errors=True)


def check(subject: str, files: list, ledger: Path, timeout_ms: int = 30000, runs: int = 1) -> None:
    """Pass 2 in one process: part A as one shard for each run, then part B."""
    for run in range(1, runs + 1):
        isolate_shard(subject, files, ledger, 0, 1, run, timeout_ms=timeout_ms)
    merge(subject, files, ledger, runs, timeout_ms)


def _shard_main(args, files) -> int:
    k, n = (int(x) for x in args.shard.split("/"))
    if not 0 <= k < n:
        raise SystemExit(f"--shard {args.shard}: K must be at least 0 and less than N")
    from compat.pool import Pool, wanted
    if not wanted(args.subject):
        return run_shard(args.subject, files, args.ledger, k, n, args.run, args.limit)
    try:
        pool = Pool(args.subject)
    except psycopg.Error as e:
        print(f"shard {k}/{n}: couldn't start the database pool: {e}", file=sys.stderr)
        return EXIT_INFRASTRUCTURE
    with pool:
        return run_shard(args.subject, files, args.ledger, k, n, args.run, args.limit, pool)


def main(argv) -> int:
    """oracle isolate SUBJECT [LEDGER]: run the isolated checks on a ledger
    the replay already wrote, resuming where a stopped run left off.
    oracle isolate SUBJECT --shard K/N --run R [--limit L]: part A for one shard."""
    import argparse
    from compat.corpus import load
    ap = argparse.ArgumentParser(prog="oracle isolate")
    ap.add_argument("subject")
    ap.add_argument("ledger", nargs="?", type=Path, default=Path("/ledger"))
    ap.add_argument("--shard", help="K/N: this shard's number K, counted from 0, of N")
    ap.add_argument("--run", type=int, default=1)
    ap.add_argument("--limit", type=int, default=None, help="stop after this many checks")
    ap.add_argument("--merge", action="store_true", help="part B: settle the shards' verdicts into the ledger")
    ap.add_argument("--runs", type=int, default=1, help="how many runs part B requires")
    args = ap.parse_args(argv)
    if args.shard and args.merge:
        raise SystemExit("--shard and --merge are separate steps: run the shards, then merge")
    if args.shard:
        return _shard_main(args, load(Path("/pg"), Path("/corpus")))
    subject, ledger = args.subject, args.ledger
    if args.merge:
        merge(subject, load(Path("/pg"), Path("/corpus")), ledger, args.runs)
    else:
        check(subject, load(Path("/pg"), Path("/corpus")), ledger, runs=args.runs)
    counts = {}
    for l in (ledger / subject / "outcomes.jsonl").read_text().splitlines():
        r = json.loads(l).get("isolated", {}).get("result")
        if r:
            counts[r] = counts.get(r, 0) + 1
    print(json.dumps({"subject": subject, "isolated": counts}))
    return 0
