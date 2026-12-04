"""The real RunnerIO seam: Docker, dbt, and table fetch.

``count_crashes`` and ``dbt_cmd`` are pure and unit-tested. ``DockerRunnerIO``
is the live seam that ``run.run_cell`` drives; it is exercised by the live smoke
in the plan's Task 6 and the end-to-end run in Task 9, not by unit tests.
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
    return list(cmd) + [
        "--profiles-dir",
        profiles_dir,
        "--project-dir",
        project_dir,
    ]


class DockerRunnerIO:
    """Drives dbt in a pinned runner container against a subject service.

    One Compose project name per subject per session, so runs never collide with
    another session's containers; teardown removes what it started.
    """

    def __init__(self, compose_file: str, project_dir: str, profiles_dir: str, log_dir: str):
        self.compose_file = compose_file
        self.project_dir = project_dir
        self.profiles_dir = profiles_dir
        self.log_dir = log_dir
        self.project_name = f"journeys-{uuid.uuid4().hex[:8]}"
        self._db = None

    def _compose(self, *args: str) -> List[str]:
        return ["docker", "compose", "-p", self.project_name, "-f", self.compose_file, *args]

    def fresh(self, subject) -> None:
        # A new database per run: no shared state between repeats.
        self._db = "j_" + uuid.uuid4().hex[:8]
        service = subject.connect.get("service", subject.id)
        subprocess.run(
            self._compose("exec", "-T", service, "createdb", self._db),
            check=False,
        )

    def exec_step(self, subject, step, index):
        from journeys.run import StepExec

        service = subject.connect.get("service", subject.id)
        cmd = dbt_cmd(step.cmd, self.profiles_dir, self.project_dir)
        env = {**os.environ, "DBT_TARGET_DB": self._db, "DBT_TARGET_HOST": service}
        proc = subprocess.run(
            self._compose("run", "--rm", "-T", "runner", *cmd),
            capture_output=True,
            text=True,
            env=env,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        log_path = os.path.join(self.log_dir, f"{subject.id}.{index}.log")
        os.makedirs(self.log_dir, exist_ok=True)
        with open(log_path, "w") as fh:
            fh.write(out)
        evidence = {"log": os.path.basename(log_path)}
        crashes = count_crashes(out)
        if crashes:
            evidence["crash"] = True
        return StepExec(exit_code=proc.returncode, crash_count=crashes, evidence=evidence)

    def fetch_table(self, subject, name: str) -> Table:
        service = subject.connect.get("service", subject.id)
        return self._query_table(service, name)

    def reference_table(self, reference, journey, name: str) -> Table:
        service = reference.connect.get("service", reference.id)
        return self._query_table(service, name)

    def _query_table(self, service: str, name: str) -> Table:
        import psycopg

        dsn = f"host={service} dbname={self._db} user=postgres"
        with psycopg.connect(dsn) as conn, conn.cursor() as cur:
            cur.execute(f'SELECT * FROM "{name}"')
            columns = [d.name for d in cur.description]
            types = {d.name: _oid_type(d.type_code) for d in cur.description}
            rows = [{c: str(v) for c, v in zip(columns, row)} for row in cur.fetchall()]
        return Table(columns=columns, types=types, rows=rows)

    def teardown(self) -> None:
        subprocess.run(self._compose("down", "-v"), check=False)


def _oid_type(oid) -> str:
    # Minimal: the comparison only needs numeric vs timestamp vs other.
    return {1700: "numeric", 1114: "timestamp", 1184: "timestamptz", 23: "int", 20: "bigint"}.get(
        oid, "text"
    )
