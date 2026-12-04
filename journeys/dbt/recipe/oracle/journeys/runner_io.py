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


class LocalRunnerIO:
    """Runs dbt as a subprocess and fetches tables over the Compose network.

    One instance per (subject, reference) cell. Each subject is reached by its
    Compose service name; the runner container is on the same network.
    """

    def __init__(self, subject, reference, project_dir, profiles_dir, log_dir, threads=4):
        self.subject = subject
        self.reference = reference
        self.project_dir = project_dir
        self.profiles_dir = profiles_dir
        self.log_dir = log_dir
        self.threads = threads
        self._db = None
        self._ref_db = None
        self._built = set()      # schema.table the current run built
        self._ref_built = set()  # schema.table the reference build built

    def _profile_name(self) -> str:
        # dbt resolves the profile named in the project's dbt_project.yml.
        import yaml

        with open(os.path.join(self.project_dir, "dbt_project.yml")) as fh:
            return yaml.safe_load(fh).get("profile", "default")

    def _write_profile(self, cp, dbname):
        os.makedirs(self.profiles_dir, exist_ok=True)
        with open(os.path.join(self.profiles_dir, "profiles.yml"), "w") as fh:
            fh.write(
                f"{self._profile_name()}:\n"
                "  target: subject\n"
                "  outputs:\n"
                "    subject:\n"
                "      type: postgres\n"
                f"      host: {cp['host']}\n"
                f"      port: {cp['port']}\n"
                f"      user: {cp['user']}\n"
                f"      password: \"{cp['password']}\"\n"
                f"      dbname: {dbname}\n"
                "      schema: public\n"
                f"      threads: {self.threads}\n"
            )

    def fresh(self, subject) -> None:
        self._db = "j_" + uuid.uuid4().hex[:8]
        cp = _cp(subject)
        with _conn(cp["host"], cp["maintdb"], cp["port"], cp["user"], cp["password"]) as c:
            c.execute(f'CREATE DATABASE "{self._db}"')
        self._write_profile(cp, self._db)
        self._built = set()

    def _record_built(self, into: set) -> None:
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
        into |= built_relations(results, manifest)

    def build_reference(self, journey) -> None:
        """Run the journey once on the reference and keep its database.

        Every subject whose answer key is the reference compares against this
        one build, so the answer key is stable across the subject's K runs.
        Only needed when the subject is not itself the reference.
        """
        cp = _cp(self.reference)
        self._ref_db = "ref_" + uuid.uuid4().hex[:8]
        with _conn(cp["host"], cp["maintdb"], cp["port"], cp["user"], cp["password"]) as c:
            c.execute(f'CREATE DATABASE "{self._ref_db}"')
        self._db = self._ref_db
        self._write_profile(cp, self._ref_db)
        self._ref_built = set()
        steps = [st for ph in journey.phases for st in ph.steps]
        for i, st in enumerate(steps):
            ok = self.exec_step(self.reference, st, f"ref{i}").exit_code == 0
            self._record_built(self._ref_built)
            if not ok:
                break

    def exec_step(self, subject, step, index):
        from journeys.run import StepExec

        cmd = dbt_cmd(step.cmd, self.profiles_dir, self.project_dir)
        # Not every command writes run_results.json (debug, deps); never read a stale one.
        try:
            os.remove(os.path.join(self.project_dir, "target", "run_results.json"))
        except OSError:
            pass
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if self._db != self._ref_db:
            self._record_built(self._built)
        out = (proc.stdout or "") + (proc.stderr or "")
        os.makedirs(self.log_dir, exist_ok=True)
        log = os.path.join(self.log_dir, f"{subject.id}.{self._db}.{index}.log")
        with open(log, "w") as fh:
            fh.write(out)
        evidence = {"log": os.path.basename(log)}
        crashes = count_crashes(out)
        if crashes:
            evidence["crash"] = True
        return StepExec(exit_code=proc.returncode, crash_count=crashes, evidence=evidence)

    def _table(self, subj, dbname, name) -> Table:
        cp = _cp(subj)
        rel = ".".join(f'"{p}"' for p in name.split("."))  # "schema"."table" or "table"
        with _conn(cp["host"], dbname, cp["port"], cp["user"], cp["password"]) as c, c.cursor() as cur:
            cur.execute(f"SELECT * FROM {rel}")
            columns = [d.name for d in cur.description]
            types = {d.name: _oid_type(d.type_code) for d in cur.description}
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

        out = {}
        for rel in sorted(self._built | self._ref_built):
            if rel not in self._built:
                out[rel] = {"equal": False, "difference": "not built on this database", "rule": None}
                continue
            if rel not in self._ref_built:
                out[rel] = {"equal": False, "difference": "not built on the reference", "rule": None}
                continue
            try:
                c = compare_tables(self._table(subject, self._db, rel),
                                   self._table(self.reference, self._ref_db, rel), normalize.RULE_NAMES)
                out[rel] = {"equal": c.equal, "difference": c.difference, "rule": c.rule_applied}
            except Exception as e:  # a table we cannot read is not equal
                out[rel] = {"equal": False, "difference": f"could not read: {str(e).splitlines()[0][:200]}", "rule": None}
        return out
