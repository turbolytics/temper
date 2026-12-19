"""oracle prepare --spec <spec.json> --out <dir>: a phased client cell's first phase (journeys/client/phases.py)."""
import argparse
import json


def main(argv) -> int:
    ap = argparse.ArgumentParser(prog="oracle prepare")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    with open(args.spec) as fh:
        spec = json.load(fh)
    if spec["implementation"].get("runner") != "client":
        raise SystemExit("oracle prepare runs client cells only")
    from journeys.client.phases import prepare
    return prepare(spec, args.out)
