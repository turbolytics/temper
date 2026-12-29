"""`oracle run` — run one journey K times against one subject, write the ledger.

    oracle run --journey <id> --subject <id> --reference postgres.local \
      --k 5 --root <project-dir> --out <results-dir>

Writes <out>/ledger/<journey>.<subject>/runs.jsonl.
"""
import argparse
import os

from journeys.load import load_journey
from journeys.reports import load_report  # noqa: F401  (kept for CLI symmetry)
from journeys.run import first_line, run_cell, write_ledger
from journeys.subjects import load_subject

DEFAULT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def project_dir_for(journey) -> str:
    """Where the runner image checked this journey's project out.

    Each journey names its own source repo; the runner clones each to
    /projects/<repo-name>. Derived from the journey, never hardcoded, so a new
    journey against a different project needs no oracle change.
    """
    if journey.project:
        return "/projects/" + journey.project
    name = journey.source.rstrip("/").rsplit("/", 1)[-1]
    if name.endswith(".git"):
        name = name[:-4]
    return "/projects/" + name


def _secrets(*subjects):
    """Every credential a run could echo: secret values, and the values of the
    environment variables a subject reads its token, its host and its path from.
    A path can carry a token. A user, role, warehouse or database name is no
    credential: it is a word like admin, and redacting it would garble other text."""
    out = []
    for subj in subjects:
        out.append(subj.connect.get("secret_value"))
        out.append(os.environ.get(subj.connect.get("secret_env", ""), ""))
        out.append(os.environ.get(subj.connect.get("host_env", ""), ""))  # a host kept out of the repo
        out.append(os.environ.get(subj.connect.get("path_env", ""), ""))
    return [x for x in out if x]


def _default_io(out: str, journey, subject, reference):
    from journeys.runner_io import LocalRunnerIO

    return LocalRunnerIO(
        subject=subject,
        reference=reference,
        project_dir=project_dir_for(journey),
        profiles_dir="/runner",
        log_dir=os.path.join(out, "logs"),
        threads=int(os.environ.get("DBT_THREADS", "4")),
        secrets=_secrets(subject, reference),
        step_timeout=int(os.environ.get("JOURNEYS_STEP_TIMEOUT", "1800")),
    )


def main(argv, io=None) -> int:
    ap = argparse.ArgumentParser(prog="oracle run")
    ap.add_argument("--journey", required=True)
    ap.add_argument("--subject", required=True)
    ap.add_argument("--reference", default="postgres.local")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    journey = load_journey(os.path.join(args.root, "journeys", args.journey + ".yml"))
    subject = load_subject(os.path.join(args.root, "subjects", args.subject + ".yml"))
    reference = load_subject(os.path.join(args.root, "subjects", args.reference + ".yml"))

    ledger_dir = os.path.join(args.out, "ledger", f"{journey.id}.{subject.id}")
    os.makedirs(ledger_dir, exist_ok=True)
    ledger = os.path.join(ledger_dir, "runs.jsonl")
    if os.path.exists(ledger):
        os.remove(ledger)  # an earlier run's results never survive a rerun
    redact = _secrets(subject, reference) or None

    if io is None:
        io = _default_io(args.out, journey, subject, reference)

    # Build the journey once on the reference first. Every run's outputs are
    # compared with it; on the reference itself that comparison is the negative
    # control (a model that differs between two reference builds is not
    # comparable). Its outcome is recorded: a failed reference build must not
    # pass silently as "nothing to compare".
    reference_ending = None
    if journey.answer_key == "expected":  # journeys.expected_answer_key: no reference build
        from journeys.expected import use_expected

        reference_ending = use_expected(io, project_dir_for(journey))
    elif hasattr(io, "build_reference"):
        try:
            reference_ending = io.build_reference(journey) or "completed"
        except Exception as e:
            reference_ending = f"stopped: {first_line(e, _secrets(subject, reference), 200)}"

    try:
        run_cell(journey, subject, reference, args.k, io, reference_ending=reference_ending,
                 on_run=lambda cell: write_ledger(cell, ledger, redact=redact))  # server_version comes from io
    finally:
        if hasattr(io, "teardown"):
            io.teardown()  # even when the cell fails: a shared answer key keeps no ref_ schema
    return 0
