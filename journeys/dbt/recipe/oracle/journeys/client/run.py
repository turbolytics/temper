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
import re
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

ACTIONS = ("connect", "query", "execute", "cancel", "concurrent", "begin", "rollback")  # begin, rollback: the driver's own API
STEP_TIMEOUT = 1800


class ClientFailed(Exception):
    """The client exited without writing results: a crash, with its stderr."""

    def __init__(self, message: str, stderr: str = ""):
        super().__init__(message)
        self.stderr = stderr


def actions_from(spec: dict) -> list:
    """The protocol's actions, one per step: cmd is ["client", <action>, <id>]. A reference build's actions
    ask for text (as_text): its client reads values as the server sent them, so no driver's conversion is the
    answer key (the client protocol's server-side text)."""
    as_text = spec.get("kind") == "reference"
    out = []
    for s in spec["implementation"]["steps"]:
        cmd = s["cmd"]
        if len(cmd) != 3 or cmd[0] != "client" or cmd[1] not in ACTIONS:
            raise ValueError(f"not a client step: {cmd!r}")
        out.append({"id": cmd[2], "action": cmd[1], "sql": s.get("sql"), "params": s.get("params"),
                    "cancel_after_s": s.get("cancel_after_s"), "n": s.get("n"), "as_text": as_text})
    return out


def step_rules(spec: dict) -> dict:
    """Each step's rules for the runner, which never reach the client: compare (a comparison rule, e.g.
    wall_clock), expect ("error" where the scenario means the statement to fail) and says (error_says: the
    server's words for that error)."""
    return {s["cmd"][2]: {"compare": s.get("compare"), "expect": s.get("expect"), "says": s.get("error_says")}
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
        says, message = str(rules[a["id"]]["says"] or ""), str((got.get("error") or {}).get("message") or "")
        if got.get("status") == "error" and says and says.lower() not in message.lower():
            return f"stopped at step {i}: the error doesn't say {says!r}: {message[:150]}"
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


TRINO_SCHEMA_NAME = re.compile(r"j_[0-9a-f]{8}")
SNOWFLAKE_DATABASE_NAME = re.compile(r"J_[0-9A-F]{8}")


def open_session(subject: Subject) -> Tuple[Dict[str, str], dict]:
    """A database (Snowflake) or schema (Trino) of the run's own: the client's connection environment, and
    the state close_session needs to drop it."""
    if subject.adapter == "dbt-trino":
        cp = runner_io._trino_cp(subject)
        schema = "j_" + uuid.uuid4().hex[:8]
        conn = runner_io._trino_conn(cp)
        try:
            conn.cursor().execute(f'CREATE SCHEMA {cp["catalog"]}."{schema}"')
        finally:
            conn.close()
        return ({"TRINO_HOST": cp["host"], "TRINO_PORT": str(cp["port"]), "TRINO_USER": cp["user"],
                 "TRINO_CATALOG": cp["catalog"], "TRINO_SCHEMA": schema}, {"schema": schema})
    cp = runner_io._sf_cp(subject)
    db = "J_" + uuid.uuid4().hex[:8].upper()
    with runner_io._sf_conn(cp) as c:
        c.cursor().execute(f'CREATE DATABASE "{db}"')
    return ({"SNOWFLAKE_ACCOUNT": cp["account"], "SNOWFLAKE_PASSWORD": cp["password"],
             "SNOWFLAKE_USER": cp["user"], "SNOWFLAKE_ROLE": cp["role"],
             "SNOWFLAKE_WAREHOUSE": cp["warehouse"], "SNOWFLAKE_DATABASE": db}, {"database": db})


def close_session(subject: Subject, state: dict) -> None:
    """Drop what open_session made. Never raises, and drops only a name open_session could have made: the
    state may have passed through a file."""
    schema, db = (state or {}).get("schema"), (state or {}).get("database")
    try:
        if subject.adapter == "dbt-trino" and isinstance(schema, str) and TRINO_SCHEMA_NAME.fullmatch(schema):
            _drop_trino(runner_io._trino_cp(subject), schema)
        elif subject.adapter != "dbt-trino" and isinstance(db, str) and SNOWFLAKE_DATABASE_NAME.fullmatch(db):
            _drop(runner_io._sf_cp(subject), db)
    except Exception as e:  # noqa: BLE001 - a leftover is named, never allowed to replace the run's outcome
        print(f"could not close the session: {type(e).__name__}", file=sys.stderr)


@contextmanager
def session_env(subject: Subject) -> Iterator[Dict[str, str]]:
    """The client's connection environment for one run, in a database (Snowflake) or schema (Trino) of
    its own, dropped on exit whatever happens."""
    env, state = open_session(subject)
    try:
        yield env
    finally:
        close_session(subject, state)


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
                               _redact(stderr or "", secrets)[-2000:])
        with open(results_path) as fh:
            return _redact(json.load(fh), secrets)


def warehouse_subject(bindings: list) -> Subject:
    """The warehouse a client cell runs against: the binding that isn't the driver."""
    driver = next(b for b in bindings if b.get("role") == "driver" or "bin" in (b.get("connect") or {}))
    warehouse = next(b for b in bindings if b is not driver)
    c = warehouse["connect"]
    connect = dict(c.get("connect", {}))
    if warehouse.get("host_env"):
        connect.setdefault("host_env", warehouse["host_env"])
    if warehouse.get("secret_env"):
        connect.setdefault("secret_env", warehouse["secret_env"][0])
    return Subject(id=warehouse["component"], adapter=c.get("adapter", ""), label=warehouse["component"],
                   connect=connect, fresh=dict(c.get("fresh", {})), teardown=c.get("teardown"))


def _empty_cell(spec: dict, subject: Subject, reference: Optional[dict]) -> CellResult:
    return CellResult(journey=spec["scenario"], subject=subject.id, reference=subject.id + ".reference",
                      reference_ending=(reference or {}).get("ending"))


def crashed_cell(spec: dict, subject: Subject, reference: Optional[dict], message: str, evidence: dict) -> CellResult:
    """A cell whose client never delivered results: its ending names why."""
    cell = _empty_cell(spec, subject, reference)
    cell.runs.append(RunResult(step_outcomes=[], ending=f"crashed: {message}", crash_count=1, evidence=evidence))
    return cell


def client_cell(spec: dict, out: str, reference: Optional[dict]) -> CellResult:
    """One run of the scenario through the cell's driver, compared with the reference's results."""
    actions = actions_from(spec)
    client, subject = client_for(spec["bindings"])
    try:
        results = run_actions(client, actions, subject, out)
    except ClientFailed as e:
        return crashed_cell(spec, subject, reference, str(e), {"client": {"stderr": e.stderr}})
    except Exception as e:  # noqa: BLE001 - setup, a misshapen results file: a crash, redacted, not a traceback
        message = _redact(f"{type(e).__name__}: {e}", _secrets(subject))[:500]
        return crashed_cell(spec, subject, reference, message, {"runner": {"error": message}})
    return results_cell(spec, actions, results, reference, subject)


def _crash_ending(actions: list, results: dict, crash: Optional[str]) -> Optional[str]:
    """For a client that crashed partway (crash: why, e.g. "client exited 139"): the ending at the first
    action it wrote no result for. None when it didn't crash."""
    if not crash:
        return None
    have = {r.get("id") for r in results.get("results", [])}
    step = next((i for i, a in enumerate(actions, 1) if a["id"] not in have), len(actions))
    return f"stopped at step {step}: {crash}"


def results_cell(spec: dict, actions: list, results: dict, reference: Optional[dict],
                 subject: Optional[Subject] = None, crash: Optional[str] = None) -> CellResult:
    """The cell from a client's results, each action compared with the reference's. crash: the client
    crashed partway, so the run ends at the first action it wrote no result for, as a crash."""
    subject = subject or warehouse_subject(spec["bindings"])
    ref_tables = (reference or {}).get("tables") or {}
    cell = _empty_cell(spec, subject, reference)
    rules = step_rules(spec)
    cell.dbt_version = results.get("driver")
    by_id = {r.get("id"): r for r in results.get("results", [])}
    outcomes, outputs, ending = [], {}, "completed"
    for i, a in enumerate(actions, 1):
        got = by_id.get(a["id"])
        ref = ref_tables.get(a["id"])
        if got is None:  # the client never ran it: a difference, whatever the reference did there
            outcomes.append("failed")
            outputs[a["id"]] = {"equal": False, "difference": "no result", "rule": rules[a["id"]]["compare"]}
            if ending == "completed" and (ref or {}).get("status") in ("ok", "cancelled"):
                ending = f"stopped at step {i}: no result"
            continue
        outcomes.append("passed" if got.get("status") in ("ok", "cancelled") else "failed")
        if ref is None:
            outputs[a["id"]] = {"equal": False, "difference": "not run on the reference",
                                "rule": rules[a["id"]]["compare"]}
            continue
        outputs[a["id"]] = compare_action(ref, got, rule=rules[a["id"]]["compare"], sql=a.get("sql"),
                                          says=rules[a["id"]]["says"])
        if ending == "completed" and ref.get("status") in ("ok", "cancelled") and got.get("status") == "error":
            ending = f"stopped at step {i}: {((got.get('error') or {}).get('message') or '')[:200]}"
    evidence = {"results": {r["id"]: {k: r.get(k) for k in ("elapsed_ms", "types", "error")}
                            for r in results.get("results", []) if "id" in r}}
    crashed = _crash_ending(actions, results, crash)
    cell.runs.append(RunResult(step_outcomes=outcomes, ending=crashed or ending, evidence=evidence, outputs=outputs,
                               crash_count=1 if crashed else 0))
    return cell


def main_cell(spec: dict, out: str, reference: Optional[dict]) -> int:
    """oracle cell for a client scenario: run it and write the ledger."""
    os.makedirs(out, exist_ok=True)
    cell = client_cell(spec, out, reference)
    _, subject = client_for(spec["bindings"])
    write_ledger(cell, os.path.join(out, "ledger.jsonl"), redact=_secrets(subject) or None)
    return 0


def reference_from_results(spec: dict, actions: list, results: dict, crash: Optional[str] = None) -> dict:
    """The reference snapshot from the reference driver's results. crash: as for results_cell."""
    return {"ending": _crash_ending(actions, results, crash) or _unexpected_error(actions, step_rules(spec), results)
            or "completed",
            "tables": {r["id"]: r for r in results.get("results", []) if "id" in r}}


def client_reference(spec: dict, out: str) -> dict:
    """oracle reference for a client scenario: run the reference driver once and save its results."""
    os.makedirs(out, exist_ok=True)
    client, subject = client_for(spec["bindings"])
    actions = actions_from(spec)
    try:
        results = run_actions(client, actions, subject, out)
        saved = reference_from_results(spec, actions, results)
    except ClientFailed as e:
        saved = {"ending": f"stopped: {e}", "tables": {}}
    except Exception as e:  # noqa: BLE001 - redacted before the cut, which could leave part of a secret
        saved = {"ending": _redact(f"stopped: {type(e).__name__}: {e}", _secrets(subject))[:500], "tables": {}}
    saved = _redact(saved, _secrets(subject))
    with gzip.open(os.path.join(out, "reference.json.gz"), "wt") as fh:
        json.dump(saved, fh)
    return saved
