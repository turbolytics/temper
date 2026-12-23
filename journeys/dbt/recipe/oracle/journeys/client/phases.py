"""oracle prepare and oracle judge: a client cell in phases, the toolchain in its own image between them.

The executor runs three containers in order on the cell's network (docs/specs/2026-12-19-phased-cells-
design.md in temper-platform): prepare (here) readies the server and writes io/in.json; the driver's own
image runs `<entrypoint> /work/in.json /work/out/out.json`; judge (here) compares what it wrote. Files, in
the evidence folder (`out`):

  io/in.json            prepare: the actions and the connection, never a secret value (read-only to the toolchain)
  prepare.json          prepare: what it made ({"schema"} or {"database"}) or why it couldn't ({"error"})
  run.json              executor: how the toolchain ended (exit_code, seconds, timed_out, missing, oversized, not_regular)
  private/toolchain-out.json  executor: the toolchain's out.json, copied out only if a regular file under the cap (never uploaded: judge redacts what it keeps)
  private/run.raw.log   executor: the toolchain's output, never uploaded
  run.log               judge: the same output, redacted
  server-queries.log    judge, Trino only: what the server received, from its query history (client/server_log.py)
  ledger.jsonl or reference.json.gz   judge: as `oracle cell` or `oracle reference` writes them

Judge trusts nothing from the toolchain but toolchain-out.json's contents, shape-checked, and names no file
after anything in it.
"""
import gzip
import json
import os
from typing import Optional

from journeys import runner_io
from journeys.cli_run import _secrets
from journeys.client import server_log
from journeys.client.run import (actions_from, close_session, crashed_cell, open_session, reference_from_results,
                                 results_cell, warehouse_subject)
from journeys.run import _redact, write_ledger

MAX_RESULTS = 10_000
MAX_OUT_BYTES = 8 * 1024 * 1024  # JSON grows ~20x as Python objects: judge runs in 512m


def _write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump(obj, fh)


def _read_json(path: str):
    with open(path) as fh:
        return json.load(fh)


def prepare(spec: dict, out: str) -> int:
    """Ready the server for this run and write io/in.json. A server that can't be readied is the cell's
    crash, not the machinery's: its error goes to prepare.json, for judge."""
    subject = warehouse_subject(spec["bindings"])
    secrets = _secrets(subject)
    actions = actions_from(spec)  # before anything is created: a spec it can't read leaves nothing behind
    try:
        env, state = open_session(subject)
    except Exception as e:  # noqa: BLE001 - recorded for judge, redacted
        _write_json(os.path.join(out, "prepare.json"),
                    {"error": _redact(f"{type(e).__name__}: {e}"[:500], secrets)})
        return 0
    # A secret's value reaches the toolchain by name from the worker, never through a file it can read.
    env = {k: v for k, v in env.items() if v not in secrets}
    _write_json(os.path.join(out, "prepare.json"), {**state, "error": None})  # first: judge drops what it names
    _write_json(os.path.join(out, "io", "in.json"), {"actions": actions, "env": env})
    return 0


def _why_no_results(run: dict) -> Optional[str]:
    if run.get("never_ran"):
        return f"the client never ran: {str(run.get('error') or '')[:300]}"
    if run.get("timed_out"):
        return f"killed after {int(run.get('seconds') or 0)}s"
    if run.get("not_regular"):
        return "out.json is not a regular file"
    if run.get("oversized"):
        return "out.json is over the size limit"
    if run.get("missing"):
        return "client wrote no results"
    if run.get("exit_code") not in (0, None):
        return f"client exited {run['exit_code']} without results"
    return None


def _results(path: str) -> dict:
    """toolchain-out.json, shape-checked: {"driver": str, "results": [ {...}, ... ]}, at most MAX_RESULTS."""
    if os.path.getsize(path) > MAX_OUT_BYTES:
        raise ValueError("results over the size limit")
    doc = _read_json(path)
    if not isinstance(doc, dict) or not isinstance(doc.get("results"), list):
        raise ValueError("results are not a list")
    if len(doc["results"]) > MAX_RESULTS:
        raise ValueError(f"more than {MAX_RESULTS} results")
    if not all(isinstance(r, dict) for r in doc["results"]):
        raise ValueError("a result is not an object")
    if not isinstance(doc.get("driver", ""), str):
        doc["driver"] = str(doc["driver"])
    return doc


def _partial_results(out: str, actions: list, secrets) -> Optional[dict]:
    """A crashed client's results when it wrote some but not all: the steps before the crash still compare.
    None when it wrote none, all of them (the crash came after: a crash as before), or a file we can't read."""
    path = os.path.join(out, "private", "toolchain-out.json")
    if not os.path.exists(path):
        return None
    try:
        results = _redact(_results(path), secrets)
    except Exception:  # noqa: BLE001 - unreadable: the crash stands as it is
        return None
    have = {r.get("id") for r in results["results"]}
    return results if have and any(a["id"] not in have for a in actions) else None


def judge(spec: dict, out: str, reference: Optional[dict], is_reference: bool) -> int:
    """Compare the toolchain's results with the reference (a cell) or save them as the reference, then drop
    what prepare made, whatever happened."""
    subject = warehouse_subject(spec["bindings"])
    secrets = _secrets(subject)
    state = _read_json(os.path.join(out, "prepare.json"))  # the executor's own file: missing is our failure
    try:
        raw = os.path.join(out, "private", "run.raw.log")
        log = ""
        if os.path.exists(raw):
            with open(raw, errors="replace") as fh:
                log = fh.read(256 * 1024)  # the executor caps it too
        with open(os.path.join(out, "run.log"), "w") as fh:
            fh.write(_redact(log, secrets))
        failure = state.get("error")
        if failure is None:
            run_path = os.path.join(out, "run.json")
            failure = _why_no_results(_read_json(run_path)) if os.path.exists(run_path) else "the client never ran"
        actions = actions_from(spec)
        judged, crash, partial = None, None, None
        if failure is not None and failure.startswith(("client exited", "killed after")):
            partial = _partial_results(out, actions, secrets)  # it wrote each result as it finished
            if partial is not None:  # it did write results, just not all of them: a crash or a hang at the next step
                failure, crash = None, failure.replace(" without results", "")
        if failure is None:
            try:  # the toolchain's file, read and compared: anything it makes us trip on is the cell's crash
                results = partial or _redact(_results(os.path.join(out, "private", "toolchain-out.json")), secrets)
                judged = (reference_from_results(spec, actions, results, crash) if is_reference
                          else results_cell(spec, actions, results, reference, subject, crash))
            except Exception as e:  # noqa: BLE001
                failure = _redact(f"malformed results: {type(e).__name__}: {e}"[:300], secrets)
        if is_reference:
            saved = {"ending": f"stopped: {failure}", "tables": {}} if failure else judged
            with gzip.open(os.path.join(out, "reference.json.gz"), "wt") as fh:
                json.dump(_redact(saved, secrets), fh)
            return 0
        cell = (crashed_cell(spec, subject, reference, failure, {"client": {"log": _redact(log[-2000:], secrets)}})
                if failure else judged)
        ledger = os.path.join(out, "ledger.jsonl")
        if os.path.exists(ledger):
            os.remove(ledger)
        write_ledger(cell, ledger, redact=secrets or None)
        return 0
    finally:
        if not state.get("error"):
            if subject.adapter == "dbt-trino":  # what the server received, while the cell's tables still exist
                try:
                    server_log.save(runner_io._trino_cp(subject), out, secrets)
                except Exception:  # noqa: BLE001 - evidence: never the cell's outcome, never in the drop's way
                    pass
            close_session(subject, state)
