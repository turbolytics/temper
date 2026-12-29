"""Run a journey K times against a subject and record the ledger.

This module is pure orchestration over an injected ``RunnerIO`` seam: the seam
talks to Docker and dbt, this module decides outcomes. A crash is data, never an
exception: a step that drops its backend records ``stopped`` with a crash count,
and anything the seam raises (a server still recovering, a refused connection,
an unreadable table) is recorded as evidence on the run instead of losing the
cell.
"""
import json
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from journeys import normalize
from journeys.compare import Comparison, compare_tables
from journeys.load import applies
from journeys.verdict import NOT_REACHED, PASSED, SKIPPED, STOPPED, journey_outcome, step_outcome


@dataclass
class StepExec:
    """What the seam reports for one executed step."""

    exit_code: int
    crash_count: int = 0
    evidence: Optional[dict] = None
    # Each node the command ran, from its run_results.json, keyed by canonical name
    # (models, seeds, snapshots) or "test:<name>": {"status", "message"}. None when the
    # command wrote no run_results.json.
    nodes: Optional[Dict[str, dict]] = None


@dataclass
class RunResult:
    step_outcomes: List[Optional[str]]
    ending: str
    crash_count: int = 0
    # Per step index, plus "compare" when comparing outputs failed.
    evidence: Dict = field(default_factory=dict)
    # Every model dbt built, compared with the reference build:
    # {"schema.table": {"equal": bool, "difference": str | None, "rule": str | None}}.
    # Recorded only for a run that completed.
    outputs: Dict[str, dict] = field(default_factory=dict)


@dataclass
class CellResult:
    journey: str
    subject: str
    reference: str
    runs: List[RunResult] = field(default_factory=list)
    # How the reference build ended ("completed", "stopped at step 3: ...");
    # None when no reference build ran.
    reference_ending: Optional[str] = None
    # What the subject's server says it is (SELECT version()), recorded with the
    # cell so the report names the exact version tested. None when unknown.
    server_version: Optional[str] = None
    # Which dbt ran the subject ("dbt 2.0.18", "dbt-core 1.12.8"), as its own
    # --version says, so a column that ran a different dbt than its label is visible.
    dbt_version: Optional[str] = None


def _flat_steps(journey):
    return [st for ph in journey.phases for st in ph.steps]


def first_line(e: Exception, secrets: Optional[List[str]] = None, limit: int = 300) -> str:
    """An error's first line, at most ``limit`` characters. Secrets are redacted before the cut: a cut
    through one would leave part of it, which no later redaction finds."""
    return _redact((str(e).splitlines() or [type(e).__name__])[0], secrets)[:limit]


def _one_run(journey, subject, reference, io) -> RunResult:
    steps = _flat_steps(journey)
    secrets = getattr(io, "secrets", None)
    try:
        try:
            io.fresh(subject)
        except Exception as e:
            return RunResult(
                step_outcomes=[STOPPED] + [NOT_REACHED] * (len(steps) - 1),
                ending="stopped at step 1",
                evidence={0: {"error": f"could not start a fresh run: {first_line(e, secrets)}"}},
            )
        outcomes: List[Optional[str]] = []
        evidence: Dict = {}
        crash_count = 0
        stopped = False
        node_errors: Dict[str, str] = {}  # the latest status of each node, when it is an error
        parts: Dict[str, dict] = {}       # "part:<name>" results of part steps
        test_status: Dict[str, str] = {}  # the latest status of each test node
        for idx, st in enumerate(steps):
            if stopped:
                outcomes.append(None)
                continue
            if not applies(st, subject):
                outcomes.append(SKIPPED)
                continue
            if st.part and st.needs and not parts.get("part:" + st.needs, {}).get("equal"):
                parts["part:" + st.part] = {"equal": False, "difference": f"not run: {st.needs} didn't hold",
                                            "rule": None}
                outcomes.append(PASSED)
                continue
            try:
                ex = io.exec_step(subject, st, idx)
            except Exception as e:
                ex = StepExec(exit_code=-1, evidence={"error": first_line(e, secrets)})
            crash_count += ex.crash_count
            if ex.evidence:
                evidence[idx] = ex.evidence
            for key, node in ({} if st.part else (ex.nodes or {})).items():  # a part step is its own result
                if key.startswith("test:"):
                    test_status[key] = node.get("status")
                if node.get("status") == "error":
                    node_errors[key] = _error_line(node.get("message"))
                elif node.get("status") == "skipped" and not key.startswith("test:"):
                    node_errors[key] = None  # dbt skipped it: an input failed
                else:
                    node_errors.pop(key, None)
            if st.part:
                errors = [_error_line(n.get("message")) for n in (ex.nodes or {}).values() if n.get("status") == "error"]
                tail = list((ex.evidence or {}).get("tail") or [])
                parts["part:" + st.part] = _part_result(ex.exit_code, st.expect, errors[0] if errors else None,
                                                        st.expect_error, tail)
                outcomes.append(PASSED)
                continue
            if ex.exit_code != 0 and st.keep_going and ex.nodes is not None:
                ex = StepExec(exit_code=0, crash_count=ex.crash_count, evidence=ex.evidence, nodes=ex.nodes)
            comparison = None
            if ex.exit_code == 0 and st.answer_key:
                for name in st.answer_key:
                    try:
                        comparison = compare_tables(
                            io.fetch_table(subject, name),
                            io.reference_table(reference, journey, name),
                            normalize.RULE_NAMES,
                        )
                    except Exception as e:
                        comparison = Comparison(equal=False, difference=f"could not read: {first_line(e, secrets)}")
                    if not comparison.equal:
                        break
            outcome = step_outcome(ex.exit_code, comparison)
            outcomes.append(outcome)
            if outcome == STOPPED:
                stopped = True
        jr = journey_outcome(outcomes)
        outputs = {}
        if jr.ending.startswith("completed") and hasattr(io, "compare_outputs"):
            try:
                outputs = io.compare_outputs(subject)
            except Exception as e:
                evidence["compare"] = {"error": f"could not compare outputs: {first_line(e, secrets)}"}
        if jr.ending.startswith("completed"):
            from journeys.expected import status_result

            for key, want in (getattr(io, "expected_statuses", None) or {}).items():
                outputs[key] = status_result(want, test_status.get(key))
            expected_rows = getattr(io, "expected_statuses", None) is not None
            for key, message in node_errors.items():
                if expected_rows and key not in outputs:
                    continue  # only a table the expected rows list is a part
                if not key.startswith("test:"):
                    why = f"dbt error: {message}" if message is not None else \
                        "dbt skipped it: something it depends on failed"
                    outputs[key] = {"equal": False, "difference": why, "rule": None}
            outputs.update(parts)
        return RunResult(
            step_outcomes=jr.steps, ending=jr.ending, crash_count=crash_count, evidence=evidence,
            outputs=outputs,
        )
    finally:
        if hasattr(io, "end_run"):
            try:
                io.end_run(subject)
            except Exception:
                pass  # cleanup must never cost the run's result


_GENERIC = ("Database Error", "Runtime Error", "Compilation Error", "Parsing Error")


def _generic(line: str) -> bool:
    return any(line == g or line.startswith(g + " in ") for g in _GENERIC)


def _error_line(message) -> str:
    """The line of a dbt error that says what went wrong. dbt's first lines only name the
    kind of error ("Runtime Error", "Database Error in model x"), nested, so those are
    skipped when a line follows them."""
    lines = [ln.strip() for ln in str(message or "").splitlines() if ln.strip()]
    while len(lines) > 1 and _generic(lines[0]):
        lines = lines[1:]
    return (lines or [""])[0][:300]


def _part_result(exit_code: int, expect: str, error: Optional[str] = None, expect_error: Optional[str] = None,
                 tail: Optional[List[str]] = None) -> dict:
    """A part step's result: it holds when the command's exit matches what was expected and, for a
    part that names the error it expects, when the failure's output matches that pattern."""
    succeeded = exit_code == 0
    if not succeeded and expect == "fails" and expect_error:
        lines = list(tail or []) + ([error] if error else [])
        match = next((ln for ln in lines if re.search(expect_error, ln)), None)
        if match is None:
            last = next((ln for ln in reversed(lines) if not _generic(ln)), "no output")
            return {"equal": False, "rule": None,
                    "difference": f"expected it to fail with an error matching {expect_error}, and it failed with: {last}"}
        return {"equal": True, "difference": None, "rule": None, "error": match[:300]}
    if succeeded == (expect == "succeeds"):
        return {"equal": True, "difference": None, "rule": None}
    if expect == "fails":
        return {"equal": False, "difference": "expected the command to fail, and it succeeded", "rule": None}
    why = "expected the command to succeed, and it failed" + (f": {error}" if error else "")
    return {"equal": False, "difference": why, "rule": None}


def run_cell(journey, subject, reference, k: int, io,
             on_run: Optional[Callable[["CellResult"], None]] = None,
             reference_ending: Optional[str] = None,
             server_version: Optional[str] = None) -> CellResult:
    """Run K times. ``on_run`` gets the cell after each run, so a ledger can be
    written as the cell goes and an interrupted cell keeps the runs it finished."""
    cell = CellResult(journey=journey.id, subject=subject.id, reference=reference.id,
                      reference_ending=reference_ending, server_version=server_version)
    for _ in range(k):
        cell.runs.append(_one_run(journey, subject, reference, io))
        if cell.server_version is None:  # the runner learns it during a run
            cell.server_version = getattr(io, "server_version", None)
        if cell.dbt_version is None:
            cell.dbt_version = getattr(io, "dbt_version", None)
        if on_run:
            on_run(cell)
    return cell


def _redact(obj, secrets):
    if not secrets:
        return obj
    if isinstance(obj, str):
        for s in secrets:
            if s:  # in any case: a driver may print a host or account identifier in another case
                obj = re.sub(re.escape(s), "***REDACTED***", obj, flags=re.IGNORECASE)
        return obj
    if isinstance(obj, dict):
        return {k: _redact(v, secrets) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact(v, secrets) for v in obj]
    return obj


def redact_text(text: str, secrets: Optional[List[str]]) -> str:
    """A log's text with every secret value replaced."""
    return _redact(text, [s for s in (secrets or []) if s])


def write_ledger(cell: CellResult, path: str, redact: Optional[List[str]] = None) -> None:
    lines = []
    for run in cell.runs:
        row = {
            "journey": cell.journey,
            "subject": cell.subject,
            "reference": cell.reference,
            "reference_ending": cell.reference_ending,
            "server_version": cell.server_version,
            "dbt_version": cell.dbt_version,
            "step_outcomes": run.step_outcomes,
            "ending": run.ending,
            "crash_count": run.crash_count,
            "evidence": run.evidence,
            "outputs": run.outputs,
        }
        lines.append(json.dumps(_redact(row, redact or [])))
    with open(path, "w") as fh:
        fh.write("\n".join(lines) + ("\n" if lines else ""))


def _evidence_key(k: str):
    return int(k) if k.isdigit() else k


def read_ledger(path: str) -> CellResult:
    runs = []
    journey = subject = reference = reference_ending = server_version = dbt_version = None
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            journey, subject, reference = row["journey"], row["subject"], row["reference"]
            reference_ending = row.get("reference_ending")
            server_version = row.get("server_version") or server_version
            dbt_version = row.get("dbt_version") or dbt_version
            runs.append(
                RunResult(
                    step_outcomes=row["step_outcomes"],
                    ending=row["ending"],
                    crash_count=row["crash_count"],
                    evidence={_evidence_key(k): v for k, v in row.get("evidence", {}).items()},
                    outputs=row.get("outputs", {}),
                )
            )
    return CellResult(journey=journey, subject=subject, reference=reference, runs=runs,
                      reference_ending=reference_ending, server_version=server_version, dbt_version=dbt_version)
