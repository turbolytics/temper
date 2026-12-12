"""`oracle reference` — build a cell's reference once and save it.

    oracle reference --spec /spec/reference.json --out /results

temper-platform runs one reference build per scenario and target in a run.
The spec names the reference's bindings and its steps, filtered by the
reference's own settings. This builds the reference, then writes
<out>/reference.json.gz: {"ending": ..., "tables": {canonical name: table}}.
Every cell of that scenario and target compares with the saved tables
(`oracle cell --reference-snapshot`), so the reference is built once, not
once per attempt and variant. A reference that stops is saved with its
ending, so the cells can say why there is nothing to compare with.

With --golden <file>, a saved set of tables a person approved as the correct
answers (the same shape as reference.json.gz), the build is also compared with
it, table by table, and <out>/golden.json holds {"outputs": {table: result}}.
"""
import argparse
import gzip
import json
import os

from journeys.cli_cell import journey_from, subject_from
from journeys.cli_run import _default_io, _secrets
from journeys.run import _redact


def main(argv, io=None) -> int:
    ap = argparse.ArgumentParser(prog="oracle reference")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--golden", help="approved tables to compare the build with (a .json.gz)")
    args = ap.parse_args(argv)
    with open(args.spec) as fh:
        spec = json.load(fh)

    if spec["implementation"].get("runner") == "client":  # runner.client
        from journeys.client.run import client_reference

        client_reference(spec, args.out)
        return 0
    journey = journey_from(spec)
    reference = subject_from(spec["bindings"], next(b for b in spec["bindings"] if b["role"] != "dbt")["component"]
                             + ".reference")
    os.makedirs(args.out, exist_ok=True)
    if io is None:
        io = _default_io(args.out, journey, reference, reference)
    try:
        try:
            ending = io.build_reference(journey) or "completed"
        except Exception as e:
            ending = f"stopped: {(str(e).splitlines() or [type(e).__name__])[0][:200]}"
        try:
            tables = io.reference_snapshot()
        except Exception as e:
            tables = {}
            ending = f"{ending}; its tables could not be read: {(str(e).splitlines() or [type(e).__name__])[0][:200]}"
        # An error from a hosted warehouse may carry its host or account identifier.
        saved = _redact({"ending": ending, "tables": tables}, _secrets(reference))
        with gzip.open(os.path.join(args.out, "reference.json.gz"), "wt") as fh:
            json.dump(saved, fh)
        if args.golden:
            from journeys.compare import compare_snapshots

            with gzip.open(args.golden, "rt") as fh:
                golden = json.load(fh)
            with open(os.path.join(args.out, "golden.json"), "w") as fh:
                json.dump({"outputs": compare_snapshots(tables, golden["tables"])}, fh, indent=2, sort_keys=True)
    finally:
        if hasattr(io, "teardown"):
            io.teardown()
    return 0
