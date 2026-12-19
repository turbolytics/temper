"""oracle judge --spec <spec.json> --out <dir> [--reference-snapshot <gz> | --reference-ending <text>] [--reference]:
a phased client cell's last phase (journeys/client/phases.py)."""
import argparse
import gzip
import json


def main(argv) -> int:
    ap = argparse.ArgumentParser(prog="oracle judge")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--reference-snapshot", help="a reference.json.gz written by a reference build")
    ap.add_argument("--reference-ending", help="why there is no reference (with no snapshot)")
    ap.add_argument("--reference", action="store_true", help="this run is the reference build: save its results")
    args = ap.parse_args(argv)
    with open(args.spec) as fh:
        spec = json.load(fh)
    if spec["implementation"].get("runner") != "client":
        raise SystemExit("oracle judge runs client cells only")
    reference = None
    if args.reference_snapshot:
        with gzip.open(args.reference_snapshot, "rt") as fh:
            reference = json.load(fh)
    elif args.reference_ending:
        reference = {"ending": args.reference_ending, "tables": {}}
    from journeys.client.phases import judge
    return judge(spec, args.out, reference, args.reference)
