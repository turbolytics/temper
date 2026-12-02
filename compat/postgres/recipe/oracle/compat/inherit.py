"""oracle inherit SUBJECT REPORTS

Which of a product's issue groups it inherits from the PostgreSQL release it's
built on. For each group in REPORTS/buckets.json, the statement confirmation
would rerun runs alone on the product's base subject: PostgreSQL 17 on sides
a and a2, as always, and the stock base release (such as PostgreSQL 15.12) on
side b. Writes REPORTS/inherit.json, one status per group:

    inherited  the base release fails the same way: a change since that
               release, or a bug fixed after it
    own        the base release answers as PostgreSQL 17 does, or fails
               differently: the product's own difference
    unknown    the check couldn't tell; the group stays the product's
"""
import json
import sys
from pathlib import Path

from compat import alone, confirm
from compat.subjects import BASES

# confirm.reproduces' answers that mean the base release didn't fail the
# product's way. Any other miss means the check couldn't tell.
OWN = ("the product matched PostgreSQL", "the product failed differently")


def base_of(subject: str) -> str:
    if subject not in BASES:
        raise SystemExit(f"{subject} has no base PostgreSQL release in compat/subjects.py BASES")
    return BASES[subject]["subject"]


def check(subject: str, base: str, ledger: Path, reports: Path, run=alone.run_alone, files=None) -> dict:
    """Run every group's statement on the base subject and write inherit.json."""
    lines, bs, stmts, shared = confirm._load(subject, ledger, reports, files)
    index = alone._index(lines)

    def on_base(_subject, *args, **kw):
        return run(base, *args, **kw)

    out = {"subject": subject, "base": base, "postgres": _release(base), "buckets": {}}
    for b in bs:
        n, _idx, _run, ok, why = confirm._once(subject, lines, stmts, shared, index, b, on_base)
        status = "inherited" if ok else _miss(b, why)
        out["buckets"][b["id"]] = {"status": status, "why": why, "statement": confirm._where(lines[n])}
    (Path(reports) / "inherit.json").write_text(json.dumps(out, indent=1) + "\n")
    return out


def _miss(bucket: dict, why: str) -> str:
    """own or unknown, for a group the base release didn't fail the same way."""
    if bucket["type"] == "crash":
        # The base's server stopping somewhere else, or before the statement,
        # tells nothing. Any other miss means the base answered the statement
        # without crashing: the crash is the product's own.
        if why.startswith("the product's server stopped") or "while copying" in why:
            return "unknown"
        return "own"
    return "own" if why.startswith(OWN) else "unknown"


def _release(base: str) -> str:
    for meta in BASES.values():
        if meta["subject"] == base:
            return meta["postgres"]
    raise SystemExit(f"{base} is no subject's base")


def main(argv) -> int:
    if len(argv) != 2:
        print(__doc__.splitlines()[0], file=sys.stderr)
        return 2
    subject, reports = argv[0], Path(argv[1])
    out = check(subject, base_of(subject), Path("/ledger"), reports)
    counts = {}
    for v in out["buckets"].values():
        counts[v["status"]] = counts.get(v["status"], 0) + 1
    print(json.dumps({"subject": subject, "base": out["base"], "inherit": counts}))
    return 0
