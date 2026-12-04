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


def _conn(host, dbname, port=5432, user="postgres", password="postgres"):
    import psycopg

    return psycopg.connect(
        f"host={host} port={port} dbname={dbname} user={user} password={password}",
        autocommit=True,
    )


def _oid_type(oid) -> str:
    return {1700: "numeric", 1114: "timestamp", 1184: "timestamptz", 23: "int", 20: "bigint"}.get(
        oid, "text"
    )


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

    def _host(self, subj):
        return subj.connect.get("service", subj.id)

    def _port(self, subj):
        return int(subj.connect.get("port", 5432))

    def _profile_name(self) -> str:
        # dbt resolves the profile named in the project's dbt_project.yml.
        import yaml

        with open(os.path.join(self.project_dir, "dbt_project.yml")) as fh:
            return yaml.safe_load(fh).get("profile", "default")

    def _write_profile(self, host, dbname, port):
        os.makedirs(self.profiles_dir, exist_ok=True)
        with open(os.path.join(self.profiles_dir, "profiles.yml"), "w") as fh:
            fh.write(
                f"{self._profile_name()}:\n"
                "  target: subject\n"
                "  outputs:\n"
                "    subject:\n"
                "      type: postgres\n"
                f"      host: {host}\n"
                f"      port: {port}\n"
                "      user: postgres\n"
                "      password: postgres\n"
                f"      dbname: {dbname}\n"
                "      schema: public\n"
                f"      threads: {self.threads}\n"
            )

    def fresh(self, subject) -> None:
        self._db = "j_" + uuid.uuid4().hex[:8]
        with _conn(self._host(subject), "postgres", self._port(subject)) as c:
            c.execute(f'CREATE DATABASE "{self._db}"')
        self._write_profile(self._host(subject), self._db, self._port(subject))

    def exec_step(self, subject, step, index):
        from journeys.run import StepExec

        cmd = dbt_cmd(step.cmd, self.profiles_dir, self.project_dir)
        proc = subprocess.run(cmd, capture_output=True, text=True)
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

    def _table(self, host, dbname, port, name) -> Table:
        with _conn(host, dbname, port) as c, c.cursor() as cur:
            cur.execute(f'SELECT * FROM "{name}"')
            columns = [d.name for d in cur.description]
            types = {d.name: _oid_type(d.type_code) for d in cur.description}
            rows = [{col: str(v) for col, v in zip(columns, r)} for r in cur.fetchall()]
        return Table(columns=columns, types=types, rows=rows)

    def fetch_table(self, subject, name: str) -> Table:
        return self._table(self._host(subject), self._db, self._port(subject), name)

    def reference_table(self, reference, journey, name: str) -> Table:
        # When the subject is the reference, the answer key is the db just built.
        db = self._db if self._host(reference) == self._host(self.subject) else self._ref_db
        return self._table(self._host(reference), db, self._port(reference), name)
