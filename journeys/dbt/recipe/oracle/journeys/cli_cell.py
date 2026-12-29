"""`oracle cell` — run one execution from a platform cell spec.

    oracle cell --spec /spec/cell.json --out /results

The platform (temper-platform) resolves a cell before it runs: each component
with its exact version and definition, the variant's settings, and the
approved steps already filtered by those settings. This command reads only
that spec, never the repository's journeys or subjects, builds the reference
once, runs the journey once (the platform schedules the K attempts), and
writes one ledger row to <out>/ledger.jsonl and the step logs to <out>/logs/.

With --reference-snapshot, the cell compares with a reference saved by
`oracle reference` and builds none. With --reference-ending alone, there is no
reference (its build failed): the cell runs, records why, and compares nothing.

`oracle run` and the published reports are unchanged.
"""
import argparse
import gzip
import json
import os

from journeys.cli_run import _default_io, _secrets, project_dir_for
from journeys.expected import use_expected
from journeys.load import Journey, Phase, _step
from journeys.run import first_line, run_cell, write_ledger
from journeys.subjects import Subject


IMAGE_DBT = "/opt/dbt/bin/dbt"  # where a dbt image keeps its dbt (recipe/dbt/install.sh)


def subject_from(bindings, subject_id: str) -> Subject:
    """A runner Subject from a cell's bindings: the warehouse's definition, and the dbt to run: the one in the
    image the dbt binding pins, or the runner image's binary closest to the bound version."""
    dbt = next(b for b in bindings if b["role"] == "dbt")
    warehouse = next(b for b in bindings if b["role"] != "dbt")
    if dbt.get("image"):
        dbt_bin = IMAGE_DBT  # its track pins an image, which holds one dbt: the version it names
    else:
        version = dbt["version"] or "1"
        bins = dbt["connect"].get("bin", {"1": "dbt"})
        # The closest match: the exact version, then major.minor (2.1 for the 2.1 beta), then the major.
        parts = version.split(".")
        key = next((k for k in (version, ".".join(parts[:2]), parts[0]) if k in bins), None)
        if key is None:
            raise ValueError(f"dbt {version} has no binary in the runner (known: {', '.join(sorted(bins))})")
        dbt_bin = bins[key]
    c = warehouse["connect"]
    connect = dict(c.get("connect", {}))
    # A hosted warehouse's host and password are named beside its definition; the
    # runner reads both from the environment by these names, never from the spec.
    if warehouse.get("host_env"):
        connect.setdefault("host_env", warehouse["host_env"])
    if warehouse.get("secret_env"):
        connect.setdefault("secret_env", warehouse["secret_env"][0])
    return Subject(id=subject_id, adapter=c["adapter"], label=warehouse["component"], connect=connect,
                   fresh=dict(c.get("fresh", {})), teardown=c.get("teardown"), dbt_bin=dbt_bin)


def journey_from(spec) -> Journey:
    """The journey a spec's implementation describes; consecutive steps with the
    same phase form one phase. Every step must carry its attribution."""
    impl = spec["implementation"]
    phases = []
    for raw in impl["steps"]:
        if not phases or phases[-1].id != raw["phase"]:
            phases.append(Phase(id=raw["phase"]))
        phases[-1].steps.append(_step(raw["phase"], {k: v for k, v in raw.items() if k not in ("phase", "when")}))
    return Journey(id=spec["scenario"], name=spec["scenario"], source=impl["source"], commit=impl["source_commit"],
                   phases=phases, project=impl.get("project") or None,
                   answer_key=impl.get("answer_key") or "reference")


def main(argv, io=None) -> int:
    ap = argparse.ArgumentParser(prog="oracle cell")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--reference-snapshot", help="a reference.json.gz written by oracle reference")
    ap.add_argument("--reference-ending", help="why there is no reference (with no snapshot)")
    args = ap.parse_args(argv)
    with open(args.spec) as fh:
        spec = json.load(fh)
    if spec["implementation"].get("runner") == "app":  # runner.app: commands in a Node project, against Supabase
        from journeys.app import run as app_run

        return app_run.main_cell(spec, args.out, None)
    if spec["implementation"].get("runner") == "client":  # runner.client: a scenario through a driver's client
        from journeys.client.run import main_cell

        reference = None
        if args.reference_snapshot:
            with gzip.open(args.reference_snapshot, "rt") as fh:
                reference = json.load(fh)
        elif args.reference_ending:
            reference = {"ending": args.reference_ending, "tables": {}}
        return main_cell(spec, args.out, reference)

    journey = journey_from(spec)
    warehouse = next(b for b in spec["bindings"] if b["role"] != "dbt")["component"]
    subject = subject_from(spec["bindings"], warehouse)
    ref_bindings = spec.get("reference_bindings") or spec["bindings"]
    reference = subject_from(ref_bindings, next(b for b in ref_bindings if b["role"] != "dbt")["component"]
                             + ".reference")

    os.makedirs(args.out, exist_ok=True)
    ledger = os.path.join(args.out, "ledger.jsonl")
    if os.path.exists(ledger):
        os.remove(ledger)
    redact = _secrets(subject, reference) or None
    if io is None:
        io = _default_io(args.out, journey, subject, reference)

    reference_ending = None
    if journey.answer_key == "expected":  # journeys.expected_answer_key: no reference build
        reference_ending = use_expected(io, project_dir_for(journey))
    elif args.reference_snapshot:
        with gzip.open(args.reference_snapshot, "rt") as fh:
            saved = json.load(fh)
        io.load_reference_snapshot(saved["tables"])
        reference_ending = saved["ending"]
    elif args.reference_ending:
        io.load_reference_snapshot({})
        reference_ending = args.reference_ending
    elif hasattr(io, "build_reference"):
        try:
            reference_ending = io.build_reference(journey) or "completed"
        except Exception as e:
            reference_ending = f"stopped: {first_line(e, redact, 200)}"
    try:
        run_cell(journey, subject, reference, 1, io, reference_ending=reference_ending,
                 on_run=lambda cell: write_ledger(cell, ledger, redact=redact))
    finally:
        if hasattr(io, "teardown"):
            io.teardown()
    return 0
