"""Run one client scenario: the actions go to one client program, its results are compared with the reference.

The protocol is in docs/superpowers/plans/2026-12-12-snowflake-driver-parity.md. The runner writes
actions.json, runs `<client> <actions.json> <results.json>` with the connection in its environment,
and reads results.json. Each run gets its own Snowflake database, or on Trino its own schema in the
lake catalog, dropped whatever happens. The ledger and the reference snapshot have the same format as
a dbt cell's.
"""
import gzip
import json
import os
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from typing import Dict, Iterator, Optional, Tuple

from journeys import runner_io
from journeys.client.compare import compare_action
from journeys.cli_run import _secrets
from journeys.run import CellResult, RunResult, _redact, write_ledger
from journeys.subjects import Subject

ACTIONS = ("connect", "query", "execute", "cancel", "concurrent")
STEP_TIMEOUT = 1800


class ClientFailed(Exception):
    """The client exited without writing results: a crash, with its stderr."""

    def __init__(self, message: str, stderr: str = ""):
        super().__init__(message)
        self.stderr = stderr


def actions_from(spec: dict) -> list:
    """The protocol's actions, one per step: cmd is ["client", <action>, <id>]."""
    out = []
    for s in spec["implementation"]["steps"]:
        cmd = s["cmd"]
        if len(cmd) != 3 or cmd[0] != "client" or cmd[1] not in ACTIONS:
            raise ValueError(f"not a client step: {cmd!r}")
        out.append({"id": cmd[2], "action": cmd[1], "sql": s.get("sql"), "params": s.get("params"),
                    "cancel_after_s": s.get("cancel_after_s"), "n": s.get("n")})
    return out


def step_rules(spec: dict) -> dict:
    """Each step's rules for the runner, which never reach the client: compare (a comparison rule, e.g.
    wall_clock) and expect ("error" where the scenario means the statement to fail)."""
    return {s["cmd"][2]: {"compare": s.get("compare"), "expect": s.get("expect")}
            for s in spec["implementation"]["steps"]}


def _unexpected_error(actions: list, rules: dict, results: dict) -> Optional[str]:
    """The reference's ending when a step it should pass fails: every column would fail it too and read
    "same", so a reference that ran nothing must not read completed."""
    by_id = {r.get("id"): r for r in results.get("results", [])}
    for i, a in enumerate(actions, 1):
        got = by_id.get(a["id"])
        if got is None or (got.get("status") == "error" and rules[a["id"]]["expect"] != "error"):
            message = ((got or {}).get("error") or {}).get("message") or "no result"
            return f"stopped at step {i}: {message[:200]}"
    return None


def _drop(cp: dict, db: str) -> None:
    """Drop the run's database. A failed drop is logged, never allowed to replace the run's outcome."""
    try:
        with runner_io._sf_conn(cp) as c:
            c.cursor().execute(f'DROP DATABASE IF EXISTS "{db}"')
    except Exception as e:  # noqa: BLE001 - the results stand; the leftover database is named for cleanup
        print(f"could not drop {db}: {type(e).__name__}", file=sys.stderr)


def _drop_trino(cp: dict, schema: str) -> None:
    """Drop the run's schema and its tables (the Iceberg JDBC catalog may refuse CASCADE). A failed drop
    is logged, never allowed to replace the run's outcome: the server's container goes with the cell."""
    conn = None
    try:
        conn = runner_io._trino_conn(cp)
        cur = conn.cursor()
        cur.execute(f'SHOW TABLES FROM {cp["catalog"]}."{schema}"')
        for (table,) in cur.fetchall():
            cur.execute(f'DROP TABLE {cp["catalog"]}."{schema}"."{table}"')
        cur.execute(f'DROP SCHEMA {cp["catalog"]}."{schema}"')
    except Exception as e:  # noqa: BLE001 - the results stand
        print(f"could not drop {schema}: {type(e).__name__}", file=sys.stderr)
    finally:
        if conn is not None:
            conn.close()


@contextmanager
def session_env(subject: Subject) -> Iterator[Dict[str, str]]:
    """The client's connection environment for one run, in a database (Snowflake) or schema (Trino) of
    its own, dropped on exit whatever happens."""
    if subject.adapter == "dbt-trino":
        cp = runner_io._trino_cp(subject)
        schema = "j_" + uuid.uuid4().hex[:8]
        conn = runner_io._trino_conn(cp)
        try:
            conn.cursor().execute(f'CREATE SCHEMA {cp["catalog"]}."{schema}"')
        finally:
            conn.close()
        try:
            yield {"TRINO_HOST": cp["host"], "TRINO_PORT": str(cp["port"]), "TRINO_USER": cp["user"],
                   "TRINO_CATALOG": cp["catalog"], "TRINO_SCHEMA": schema}
        finally:
            _drop_trino(cp, schema)
        return
    cp = runner_io._sf_cp(subject)
    db = "J_" + uuid.uuid4().hex[:8].upper()
    with runner_io._sf_conn(cp) as c:
        c.cursor().execute(f'CREATE DATABASE "{db}"')
    try:
        yield {"SNOWFLAKE_ACCOUNT": cp["account"], "SNOWFLAKE_PASSWORD": cp["password"],
               "SNOWFLAKE_USER": cp["user"], "SNOWFLAKE_ROLE": cp["role"],
               "SNOWFLAKE_WAREHOUSE": cp["warehouse"], "SNOWFLAKE_DATABASE": db}
    finally:
        _drop(cp, db)


def client_for(bindings: list) -> Tuple[str, Subject]:
    """The client program for the driver binding's version, and the warehouse it runs against."""
    driver = next(b for b in bindings if "bin" in (b.get("connect") or {}))
    warehouse = next(b for b in bindings if b is not driver)
    bins, version = driver["connect"]["bin"], driver["version"] or ""
    parts = version.split(".")
    key = next((k for k in (version, ".".join(parts[:2]), parts[0]) if k in bins), None)
    if key is None:
        raise ValueError(f"{driver['component']} {version} has no client in the runner "
                         f"(known: {', '.join(sorted(bins))})")
    c = warehouse["connect"]
    connect = dict(c.get("connect", {}))
    if warehouse.get("host_env"):
        connect.setdefault("host_env", warehouse["host_env"])
    if warehouse.get("secret_env"):
        connect.setdefault("secret_env", warehouse["secret_env"][0])
    subject = Subject(id=warehouse["component"], adapter=c.get("adapter", ""), label=warehouse["component"],
                      connect=connect, fresh=dict(c.get("fresh", {})), teardown=c.get("teardown"))
    return bins[key], subject


def run_actions(client: str, actions: list, subject: Subject, out: str, timeout: int = STEP_TIMEOUT) -> dict:
    """Run the client in a fresh database or schema; return its redacted results or raise ClientFailed."""
    secrets = _secrets(subject)
    with session_env(subject) as session, tempfile.TemporaryDirectory() as work:
        db = session.get("SNOWFLAKE_DATABASE") or session["TRINO_SCHEMA"]
        actions_path, results_path = os.path.join(work, "actions.json"), os.path.join(work, "results.json")
        with open(actions_path, "w") as fh:
            json.dump({"actions": actions}, fh)
        env = {**os.environ, **session}
        try:
            p = subprocess.run([client, actions_path, results_path], cwd=work, env=env, capture_output=True,
                               text=True, timeout=timeout)
            code, stdout, stderr = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired as e:
            code, stdout, stderr = None, e.stdout or "", f"killed after {timeout}s"
        os.makedirs(os.path.join(out, "logs"), exist_ok=True)
        with open(os.path.join(out, "logs", f"{os.path.basename(client)}.{db.lower()}.log"), "w") as fh:
            fh.write(_redact(f"{stdout or ''}\n{stderr or ''}", secrets))
        if code != 0 or not os.path.exists(results_path):
            raise ClientFailed(f"client exited {code} without results" if code else "client wrote no results",
                               _redact((stderr or "")[-2000:], secrets))
        with open(results_path) as fh:
            return _redact(json.load(fh), secrets)


def client_cell(spec: dict, out: str, reference: Optional[dict]) -> CellResult:
    """One run of the scenario through the cell's driver, compared with the reference's results."""
    actions = actions_from(spec)
    client, subject = client_for(spec["bindings"])
    ref_tables = (reference or {}).get("tables") or {}
    cell = CellResult(journey=spec["scenario"], subject=subject.id, reference=subject.id + ".reference",
                      reference_ending=(reference or {}).get("ending"))
    rules = step_rules(spec)
    try:
        results = run_actions(client, actions, subject, out)
    except ClientFailed as e:
        cell.runs.append(RunResult(step_outcomes=[], ending=f"crashed: {e}", crash_count=1,
                                   evidence={"client": {"stderr": e.stderr}}))
        return cell
    except Exception as e:  # noqa: BLE001 - setup, a misshapen results file: a crash, redacted, not a traceback
        message = _redact(f"{type(e).__name__}: {e}"[:500], _secrets(subject))
        cell.runs.append(RunResult(step_outcomes=[], ending=f"crashed: {message}", crash_count=1,
                                   evidence={"runner": {"error": message}}))
        return cell
    cell.dbt_version = results.get("driver")
    by_id = {r.get("id"): r for r in results.get("results", [])}
    outcomes, outputs, ending = [], {}, "completed"
    for i, a in enumerate(actions, 1):
        got = by_id.get(a["id"]) or {"id": a["id"], "status": "error", "error": {"code": "", "message": "no result"}}
        outcomes.append("passed" if got.get("status") in ("ok", "cancelled") else "failed")
        ref = ref_tables.get(a["id"])
        if ref is None:
            outputs[a["id"]] = {"equal": False, "difference": "not run on the reference",
                                "rule": rules[a["id"]]["compare"]}
            continue
        outputs[a["id"]] = compare_action(ref, got, rule=rules[a["id"]]["compare"], sql=a.get("sql"))
        if ending == "completed" and ref.get("status") in ("ok", "cancelled") and got.get("status") == "error":
            ending = f"stopped at step {i}: {((got.get('error') or {}).get('message') or '')[:200]}"
    evidence = {"results": {r["id"]: {k: r.get(k) for k in ("elapsed_ms", "types", "error")}
                            for r in results.get("results", []) if "id" in r}}
    cell.runs.append(RunResult(step_outcomes=outcomes, ending=ending, evidence=evidence, outputs=outputs))
    return cell


def main_cell(spec: dict, out: str, reference: Optional[dict]) -> int:
    """oracle cell for a client scenario: run it and write the ledger."""
    os.makedirs(out, exist_ok=True)
    cell = client_cell(spec, out, reference)
    _, subject = client_for(spec["bindings"])
    write_ledger(cell, os.path.join(out, "ledger.jsonl"), redact=_secrets(subject) or None)
    return 0


def client_reference(spec: dict, out: str) -> dict:
    """oracle reference for a client scenario: run the reference driver once and save its results."""
    os.makedirs(out, exist_ok=True)
    client, subject = client_for(spec["bindings"])
    actions = actions_from(spec)
    try:
        results = run_actions(client, actions, subject, out)
        saved = {"ending": _unexpected_error(actions, step_rules(spec), results) or "completed",
                 "tables": {r["id"]: r for r in results.get("results", []) if "id" in r}}
    except ClientFailed as e:
        saved = {"ending": f"stopped: {e}", "tables": {}}
    except Exception as e:  # noqa: BLE001 - redacted below, like every saved field
        saved = {"ending": f"stopped: {type(e).__name__}: {e}"[:500], "tables": {}}
    saved = _redact(saved, _secrets(subject))
    with gzip.open(os.path.join(out, "reference.json.gz"), "wt") as fh:
        json.dump(saved, fh)
    return saved
