"""The real RunnerIO seam: dbt and table fetch, run inside a container on the
Compose network.

``count_crashes`` and ``dbt_cmd`` are pure and unit-tested. ``LocalRunnerIO``
is the live seam that ``run.run_cell`` drives from inside the runner container;
it reaches each subject by its Compose service name. It is exercised by the
plan's live smoke, not by unit tests.
"""
import os
import re
import subprocess
import uuid
from typing import List

from journeys.compare import Table

# Lines that mean a backend died or a connection was dropped under the user.
CRASH_MARKERS = [
    re.compile(r"server closed the connection unexpectedly"),
    re.compile(r"terminated by signal 11"),
    re.compile(r"Segmentation fault"),
    re.compile(r"SIGSEGV"),
    re.compile(r"terminating connection due to"),
]


def count_crashes(log_text: str) -> int:
    """How many dropped-backend / segfault signals the log carries."""
    return sum(
        1 for line in log_text.splitlines() if any(m.search(line) for m in CRASH_MARKERS)
    )


def run_with_timeout(cmd: List[str], timeout: float):
    """(exit code, output, timed out). A step that hangs is killed, never waited on
    forever, and its partial output is kept as evidence."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out or "", False
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
        return -9, out or "", True


def dbt_cmd(cmd: List[str], profiles_dir: str, project_dir: str) -> List[str]:
    """A journey step's dbt command with the profiles and project dirs pinned."""
    return list(cmd) + ["--profiles-dir", profiles_dir, "--project-dir", project_dir]


def _conn(host, dbname, port, user, password):
    import psycopg

    pw = f" password={password}" if password else ""
    return psycopg.connect(
        f"host={host} port={port} dbname={dbname} user={user}{pw}", autocommit=True
    )


def _cp(subj):
    """A subject's connection parameters, with PostgreSQL defaults."""
    c = subj.connect
    return {
        "host": c.get("service", subj.id),
        "port": int(c.get("port", 5432)),
        "user": c.get("user", "postgres"),
        "password": c.get("password", "postgres"),
        "maintdb": c.get("dbname", "postgres"),  # the db to connect to for CREATE DATABASE
    }


_OID_TYPES = {
    16: "boolean", 20: "bigint", 21: "smallint", 23: "int", 25: "text", 700: "real",
    701: "double precision", 1043: "text", 1082: "date", 1114: "timestamp",
    1184: "timestamptz", 1700: "numeric",
}


def _oid_type(oid) -> str:
    return _OID_TYPES.get(oid, f"oid:{oid}")


_BUILT_KINDS = ("model.", "seed.", "snapshot.")


def built_relations(run_results: dict, manifest: dict = None) -> set:
    """schema.table for every model, seed and snapshot one dbt command built.

    Uses each result's relation_name; dbt 1.12 leaves it null for seeds, so the
    manifest's schema and alias fill it in.
    """
    nodes = (manifest or {}).get("nodes", {})
    out = set()
    for r in run_results.get("results", []):
        uid = r.get("unique_id", "")
        if not uid.startswith(_BUILT_KINDS) or r.get("status") != "success":
            continue
        parts = [p.strip('"') for p in (r.get("relation_name") or "").split(".")]
        if len(parts) >= 2:
            out.add(".".join(parts[-2:]))
        elif uid in nodes:
            node = nodes[uid]
            out.add(f"{node['schema']}.{node.get('alias') or node['name']}")
    return out


def canonical_key(rel: str, target_schema: str) -> str:
    """Name a built model independent of its run's schema.

    A fresh run on a single-database service (MotherDuck) gets its own schema,
    j_ab12, so j_ab12.customers and j_ab12_elementary.t become public.customers
    and public_elementary.t, the names a fresh PostgreSQL database gives them.
    """
    schema, _, table = rel.partition(".")
    if schema == target_schema:
        schema = "public"
    elif schema.startswith(target_schema + "_"):
        schema = "public" + schema[len(target_schema):]
    return f"{schema}.{table}"


def profile_yaml(name: str, adapter: str, threads: int, **f) -> str:
    """profiles.yml for one target. Credentials never appear here: MotherDuck
    reads its token from the MOTHERDUCK_TOKEN environment variable."""
    import yaml

    if adapter == "dbt-duckdb":
        out = {"type": "duckdb", "path": f["path"], "schema": f["schema"], "threads": threads}
    else:
        out = {"type": "postgres", "host": f["host"], "port": f["port"], "user": f["user"],
               "password": f["password"], "dbname": f["dbname"], "schema": f["schema"], "threads": threads}
    return yaml.safe_dump({name: {"target": "subject", "outputs": {"subject": out}}}, sort_keys=False)


_DUCK_TYPES = [
    ("TIMESTAMP WITH TIME ZONE", "timestamptz"), ("TIMESTAMPTZ", "timestamptz"),
    ("TIMESTAMP", "timestamp"), ("DECIMAL", "numeric"), ("NUMERIC", "numeric"),
    ("DOUBLE", "double precision"), ("FLOAT", "real"), ("REAL", "real"),
    ("HUGEINT", "bigint"), ("BIGINT", "bigint"), ("SMALLINT", "smallint"), ("TINYINT", "smallint"),
    ("INTEGER", "int"), ("VARCHAR", "text"), ("DATE", "date"), ("BOOLEAN", "boolean"),
]


def duck_type(t) -> str:
    """A DuckDB column type, as the comparison names it."""
    u = str(t).upper()
    for prefix, name in _DUCK_TYPES:
        if u.startswith(prefix):
            return name
    return u.lower()


class LocalRunnerIO:
    """Runs dbt as a subprocess and fetches tables, from inside the runner container.

    One instance per (subject, reference) cell. PostgreSQL-wire subjects are
    reached by Compose service name and get a fresh database per run. DuckDB
    subjects get a fresh file (local) or a fresh schema in one database
    (MotherDuck, which reads MOTHERDUCK_TOKEN from the environment).
    """

    def __init__(self, subject, reference, project_dir, profiles_dir, log_dir, threads=4,
                 work_dir=None, secrets=None, step_timeout=1800):
        import tempfile

        self.secrets = list(secrets or [])
        self.step_timeout = step_timeout
        self.subject = subject
        self.reference = reference
        self.project_dir = project_dir
        self.profiles_dir = profiles_dir
        self.log_dir = log_dir
        self.threads = threads
        self.work_dir = work_dir or os.path.join(tempfile.gettempdir(), "journeys")
        self._db = None       # the current run's id: a database, a file or a schema
        self._ref_db = None   # the reference build's id
        self._built = {}      # canonical name -> actual schema.table, this run
        self._ref_built = {}  # canonical name -> actual schema.table, reference build

    # -- where a run lives -------------------------------------------------
    def _loc(self, subj, run) -> dict:
        if subj.adapter == "dbt-duckdb":
            if subj.connect.get("via") == "motherduck":
                return {"kind": "duck", "path": f"md:{subj.connect['database']}", "schema": run, "md": True}
            # One directory per run with a fixed file name: DuckDB names the catalog after
            # the file, and a catalog named like the schema makes "run.table" ambiguous.
            return {"kind": "duck", "path": os.path.join(self.work_dir, run, "dbt.duckdb"), "schema": run, "md": False}
        cp = _cp(subj)
        return {"kind": "pg", "cp": cp, "dbname": run, "schema": "public"}

    def _profile_name(self) -> str:
        # dbt resolves the profile named in the project's dbt_project.yml.
        import yaml

        with open(os.path.join(self.project_dir, "dbt_project.yml")) as fh:
            return yaml.safe_load(fh).get("profile", "default")

    def _start(self, subj, run) -> None:
        """Create the run's isolated place and point dbt at it."""
        loc = self._loc(subj, run)
        if loc["kind"] == "pg":
            cp = loc["cp"]
            with _conn(cp["host"], cp["maintdb"], cp["port"], cp["user"], cp["password"]) as c:
                c.execute(f'CREATE DATABASE "{run}"')
            text = profile_yaml(self._profile_name(), subj.adapter, self.threads, host=cp["host"],
                                port=cp["port"], user=cp["user"], password=cp["password"],
                                dbname=run, schema="public")
        else:
            if not loc["md"]:
                os.makedirs(os.path.dirname(loc["path"]), exist_ok=True)
            text = profile_yaml(self._profile_name(), subj.adapter, self.threads,
                                path=loc["path"], schema=loc["schema"])
        os.makedirs(self.profiles_dir, exist_ok=True)
        with open(os.path.join(self.profiles_dir, "profiles.yml"), "w") as fh:
            fh.write(text)

    def fresh(self, subject) -> None:
        self._db = "j_" + uuid.uuid4().hex[:8]
        self._start(subject, self._db)
        self._built = {}

    def _record_built(self, into: dict, target_schema: str) -> None:
        import json

        target = os.path.join(self.project_dir, "target")
        try:
            with open(os.path.join(target, "run_results.json")) as fh:
                results = json.load(fh)
        except (OSError, ValueError):
            return
        try:
            with open(os.path.join(target, "manifest.json")) as fh:
                manifest = json.load(fh)
        except (OSError, ValueError):
            manifest = None
        for rel in built_relations(results, manifest):
            into[canonical_key(rel, target_schema)] = rel

    def build_reference(self, journey) -> None:
        """Run the journey once on the reference and keep what it built.

        Every run's outputs are compared with this one build. On the reference
        itself, that comparison is the negative control.
        """
        self._ref_db = "ref_" + uuid.uuid4().hex[:8]
        self._start(self.reference, self._ref_db)
        self._db = self._ref_db
        self._ref_built = {}
        schema = self._loc(self.reference, self._ref_db)["schema"]
        steps = [st for ph in journey.phases for st in ph.steps]
        for i, st in enumerate(steps):
            ok = self.exec_step(self.reference, st, f"ref{i}").exit_code == 0
            self._record_built(self._ref_built, schema)
            if not ok:
                return f"stopped at step {i + 1}"
        return "completed"

    def exec_step(self, subject, step, index):
        from journeys.run import StepExec

        cmd = dbt_cmd(step.cmd, self.profiles_dir, self.project_dir)
        # Not every command writes run_results.json (debug, deps); never read a stale one.
        try:
            os.remove(os.path.join(self.project_dir, "target", "run_results.json"))
        except OSError:
            pass
        code, out, timed_out = run_with_timeout(cmd, self.step_timeout)
        if self._db != self._ref_db:
            self._record_built(self._built, self._loc(subject, self._db)["schema"])
        from journeys.run import redact_text

        out = redact_text(out, self.secrets)  # a log never carries a credential
        os.makedirs(self.log_dir, exist_ok=True)
        log = os.path.join(self.log_dir, f"{subject.id}.{self._db}.{index}.log")
        with open(log, "w") as fh:
            fh.write(out)
        evidence = {"log": os.path.basename(log)}
        if timed_out:
            evidence["timeout"] = f"killed after {self.step_timeout}s"
        crashes = count_crashes(out)
        if crashes:
            evidence["crash"] = True
        return StepExec(exit_code=code, crash_count=crashes, evidence=evidence)

    # -- reading tables ----------------------------------------------------
    def _duck(self, loc):
        import duckdb

        return duckdb.connect(loc["path"], read_only=not loc["md"]) if not loc["md"] else duckdb.connect(loc["path"])

    def _table(self, subj, run, rel, cons=None) -> Table:
        loc = self._loc(subj, run)
        quoted = ".".join(f'"{p}"' for p in rel.split("."))
        if loc["kind"] == "pg":
            cp = loc["cp"]
            with _conn(cp["host"], run, cp["port"], cp["user"], cp["password"]) as c, c.cursor() as cur:
                cur.execute(f"SELECT * FROM {quoted}")
                columns = [d.name for d in cur.description]
                types = {d.name: _oid_type(d.type_code) for d in cur.description}
                rows = [{col: str(v) for col, v in zip(columns, r)} for r in cur.fetchall()]
            return Table(columns=columns, types=types, rows=rows)
        con = cons.setdefault(loc["path"], self._duck(loc)) if cons is not None else self._duck(loc)
        cur = con.execute(f"SELECT * FROM {quoted}")
        columns = [d[0] for d in cur.description]
        types = {d[0]: duck_type(d[1]) for d in cur.description}
        rows = [{col: str(v) for col, v in zip(columns, r)} for r in cur.fetchall()]
        return Table(columns=columns, types=types, rows=rows)

    def fetch_table(self, subject, name: str) -> Table:
        return self._table(subject, self._db, name)

    def reference_table(self, reference, journey, name: str) -> Table:
        return self._table(reference, self._ref_db, name)

    def compare_outputs(self, subject) -> dict:
        """Compare every table this run built with the reference build's, under the declared rules."""
        from journeys import normalize
        from journeys.compare import compare_tables

        out, cons = {}, {}
        try:
            for key in sorted(set(self._built) | set(self._ref_built)):
                if key not in self._built:
                    out[key] = {"equal": False, "difference": "not built on this database", "rule": None}
                    continue
                if key not in self._ref_built:
                    out[key] = {"equal": False, "difference": "not built on the reference", "rule": None}
                    continue
                try:
                    c = compare_tables(self._table(subject, self._db, self._built[key], cons),
                                       self._table(self.reference, self._ref_db, self._ref_built[key], cons),
                                       normalize.RULE_NAMES)
                    out[key] = {"equal": c.equal, "difference": c.difference, "rule": c.rule_applied}
                except Exception as e:  # a table we cannot read is not equal
                    out[key] = {"equal": False, "difference": f"could not read: {str(e).splitlines()[0][:200]}", "rule": None}
        finally:
            for con in cons.values():
                con.close()
        return out

    def end_run(self, subject) -> None:
        """Remove what a run left on a shared service: its schemas in MotherDuck."""
        loc = self._loc(subject, self._db)
        if loc["kind"] != "duck" or not loc["md"]:
            return
        con = self._duck(loc)
        try:
            for (schema,) in con.execute(
                "select schema_name from information_schema.schemata where catalog_name = current_database() "
                "and (schema_name = ? or starts_with(schema_name, ?))", [self._db, self._db + "_"]).fetchall():
                con.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        finally:
            con.close()
