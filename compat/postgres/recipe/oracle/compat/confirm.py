"""Confirm each bucket: its isolated check, once per round, on fresh servers.

    oracle confirm SUBJECT --round [N] [LEDGER] [REPORTS]
    oracle confirm SUBJECT --missing ROUNDS [LEDGER] [REPORTS]
    oracle confirm SUBJECT --tally REPORTS [LEDGER]
    oracle confirm SUBJECT --bucket ID [LEDGER] [REPORTS]
    oracle confirm SUBJECT --complete [LEDGER] [REPORTS]

A round reruns every bucket in REPORTS/buckets.json once, the way the
isolated check runs a statement: a fresh database, its setup, PostgreSQL's
rows copied in, then the statement on PostgreSQL twice and on the product.
It writes LEDGER/SUBJECT/confirm/round-<n>.jsonl, one line per bucket, and a
stopped round resumes. With N, it runs round N: it resumes an incomplete
round N, refuses a complete one, and holds round-N.lock while it runs, so
rounds can run in parallel. --missing prints the round numbers up to ROUNDS
that aren't complete. `make confirm-compat-postgres` gives each round fresh
servers. --tally counts the rounds into REPORTS/confirm.json. --bucket
reproduces one bucket and prints it: exit 1 when it reproduces, 0 when not.
"""
import functools
import hashlib
import json
import os
import sys
from pathlib import Path

from compat import alone, buckets, replay
from compat.tag import ordered

DROPPED = "the product's connection dropped"


def pick(bucket: dict, lines: list) -> int:
    """The statement to rerun: the bucket's representative, the example the
    report shows."""
    return bucket["representative"]["n"]


def confirmable(bs: list) -> list:
    """The buckets confirmation reruns. An unverified bucket can't reproduce
    alone: PostgreSQL's own isolated answer already changed."""
    return [b for b in bs if not b.get("unverified")]


def reproduces(line: dict, bucket: dict, alone_out: dict) -> tuple:
    """(True, "") when the run failed as the bucket did, else (False, why)."""
    err = alone_out.get("error")
    a, a2, b = alone_out.get("a"), alone_out.get("a2"), alone_out.get("b")
    if bucket["type"] == "crash":
        # Only the statement itself stopping the server counts: the run must
        # have reached it (PostgreSQL answered it on sides a and a2), and the
        # connection must not have dropped while copying PostgreSQL's rows in.
        if not err or not err.startswith(DROPPED) or "while copying" in err:
            return False, err or "the product's server didn't stop"
        if a is None or a2 is None:
            return False, "the product's server stopped, but the run didn't reach the statement"
    elif err:
        return False, err
    is_ordered = ordered(line["sql"])
    if not replay._same(replay._masked(a), replay._masked(a2), is_ordered):
        return False, "PostgreSQL disagreed with itself"
    if replay.answer_key(a, is_ordered) != line.get("akey"):
        return False, "PostgreSQL's answer changed"
    if bucket["type"] == "crash":
        return True, ""
    outcome, reason = replay.compare(a, b, is_ordered, line["sql"])
    # The bucket's signature came from the ledger's shortened answers (a row
    # count, the first rows): sign the rerun the same way.
    now = {"outcome": outcome, "reason": reason, "a": replay._shorten(a), "b": replay._shorten(b)}
    k = buckets.kind(now)
    if k is None:
        return False, "the product matched PostgreSQL"
    sig = buckets.signature(now, k)
    if k != bucket["type"] or sig != bucket["signature"]:
        return False, f"the product failed differently: {sig}"
    return True, ""


def _load(subject: str, ledger: Path, reports: Path, files):
    lines = [json.loads(x) for x in (Path(ledger) / subject / "outcomes.jsonl").read_text().splitlines()]
    bs = json.loads((Path(reports) / "buckets.json").read_text())["buckets"]
    for b in bs:
        if "positions" not in b or "n" not in b["representative"]:
            raise SystemExit("buckets.json has no ledger positions: rerun oracle report to write a new one")
        rep, n = b["representative"], b["representative"]["n"]
        if n >= len(lines) or any(lines[n].get(f) != rep.get(f) for f in ("file", "line", "sql")):
            raise SystemExit(f"buckets.json is older than the ledger: bucket {b['id']}")
    if files is None:
        from compat.corpus import load
        files = load(Path("/pg"), Path("/corpus"))
    stmts, shared = [], []
    for f in files:
        for s in f.statements:
            stmts.append(s)
            shared.append(f.shared_db)
    if len(stmts) != len(lines):
        raise SystemExit(f"ledger has {len(lines)} lines for {len(stmts)} statements")
    return lines, bs, stmts, shared


def _stored_rows(before, after) -> tuple:
    """(reproduced, why) for a write proven by its stored rows: the table
    matches PostgreSQL's after the setup alone and differs after the write."""
    if before is None or after is None:
        return False, "couldn't compare the stored rows"
    if before:
        return False, "the table already differed before the write"
    if not after:
        return False, "the product stored the same rows"
    return True, ""


def _once(subject, lines, stmts, shared, index, bucket, run, timeout_ms=30000, stored=alone._stores_other_rows):
    n = pick(bucket, lines)
    line = lines[n]
    k = buckets.kind(line)
    if k != bucket["type"] or buckets.signature(line, k) != bucket["signature"]:
        raise SystemExit(f"buckets.json is older than the ledger: bucket {bucket['id']}")
    idx = alone._setup_indices(n, lines, shared, index)
    setup_lines = [lines[j] for j in idx]
    table = (line.get("isolated") or {}).get("stored")
    if table:
        # Proven by replaying the writes, so confirmed the same way.
        setup = [stmts[j] for j in idx]
        before = stored(subject, setup, table, timeout_ms)
        after = stored(subject, setup + [stmts[n]], table, timeout_ms)
        ok, why = _stored_rows(before, after)
        return n, idx, {"stored": {"before": before, "after": after}}, ok, why
    made = sorted({x[5:] for L in setup_lines for x in L.get("creates", ()) if x.startswith("role:")})
    out = run(subject, [stmts[j] for j in idx], stmts[n], alone._inputs(line, setup_lines),
              timeout_ms, sql=line.get("sent"), roles=made)
    ok, why = reproduces(line, bucket, out)
    return n, idx, out, ok, why


def _where(line: dict) -> str:
    """file:line, or the file alone for a statement with no line (COPY data)."""
    return line["file"] if line.get("line") is None else f"{line['file']}:{line['line']}"


def _rounds(subject: str, ledger: Path) -> dict:
    """round number -> {bucket id: its line}. A line cut off mid-write is skipped."""
    d = Path(ledger) / subject / "confirm"
    out = {}
    for p in sorted(d.glob("round-*.jsonl")) if d.exists() else ():
        rows = {}
        for x in p.read_text().splitlines():
            try:
                row = json.loads(x)
            except json.JSONDecodeError:
                continue
            rows[row["id"]] = row
        out[int(p.stem.split("-")[1])] = rows
    return out


FINGERPRINT = "report.sha256"  # the buckets.json and ledger the rounds belong to


def _fingerprint(subject: str, ledger: Path, reports: Path) -> str:
    h = hashlib.sha256((Path(reports) / "buckets.json").read_bytes())
    h.update((Path(ledger) / subject / "outcomes.jsonl").read_bytes())
    return h.hexdigest()


def _check_fingerprint(subject: str, ledger: Path, reports: Path) -> None:
    """Refuse rounds recorded for another report: they would count toward this one."""
    d = Path(ledger) / subject / "confirm"
    fp = _fingerprint(subject, ledger, reports)
    f = d / FINGERPRINT
    if any(d.glob("round-*.jsonl")) if d.exists() else False:
        if not f.exists() or f.read_text().strip() != fp:
            raise SystemExit(f"{d} holds rounds for an older report: move that folder aside, then rerun")
    else:
        d.mkdir(parents=True, exist_ok=True)
        f.write_text(fp + "\n")


def complete_rounds(subject: str, ledger: Path, reports: Path) -> int:
    """How many rounds cover every bucket in buckets.json."""
    ids = {b["id"] for b in confirmable(json.loads((Path(reports) / "buckets.json").read_text())["buckets"])}
    return sum(1 for rows in _rounds(subject, ledger).values() if ids <= set(rows))


def run_round(subject: str, ledger: Path, reports: Path, run=alone.run_alone, files=None,
              stored=alone._stores_other_rows, number: int | None = None, pool=None) -> int:
    """Run the next round, or finish a stopped one. With a number, run that
    round under its lock file. Returns the round's number."""
    lines, bs, stmts, shared = _load(subject, ledger, reports, files)
    _check_fingerprint(subject, ledger, reports)
    bs = confirmable(bs)
    ids = {b["id"] for b in bs}
    rounds = _rounds(subject, ledger)
    if pool is not None:
        run = functools.partial(run, pool=pool)
    if number is None:
        n = max(rounds, default=0)
        if n == 0 or ids <= set(rounds[n]):
            n, done = n + 1, set()
        else:
            done = set(rounds[n])
    else:
        n, done = number, set(rounds.get(number, {}))
        if ids <= done:
            raise SystemExit(f"round {n} is complete")
    path = Path(ledger) / subject / "confirm" / f"round-{n}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(".lock")
    if number is not None:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:
            raise SystemExit(f"round {n} is running: {lock} exists. Remove it if no round {n} is running.")
    try:
        index = alone._index(lines)
        with path.open("a") as f:
            for b in bs:
                if b["id"] in done:
                    continue
                pos, _, _, ok, why = _once(subject, lines, stmts, shared, index, b, run, stored=stored)
                f.write(json.dumps({"id": b["id"], "n": pos, "statement": _where(lines[pos]),
                                    "reproduced": ok, "why": why}) + "\n")
                f.flush()
    finally:
        if number is not None:
            lock.unlink(missing_ok=True)
    return n


def missing(subject: str, ledger: Path, reports: Path, rounds: int) -> list:
    """The round numbers from 1 to `rounds` that don't cover every bucket."""
    ids = {b["id"] for b in confirmable(json.loads((Path(reports) / "buckets.json").read_text())["buckets"])}
    have = _rounds(subject, ledger)
    return [n for n in range(1, rounds + 1) if not ids <= set(have.get(n, {}))]


def tally(subject: str, ledger: Path) -> dict:
    """Each bucket: rounds it reproduced in, rounds run, and each miss."""
    out = {}
    for r, rows in sorted(_rounds(subject, ledger).items()):
        for bid, row in rows.items():
            t = out.setdefault(bid, {"confirmed": 0, "runs": 0, "statement": row["statement"], "misses": []})
            t["runs"] += 1
            t["statement"] = row["statement"]
            if row["reproduced"]:
                t["confirmed"] += 1
            else:
                t["misses"].append({"round": r, "why": row["why"]})
    return dict(sorted(out.items()))


def reproduce(subject: str, bid: str, ledger: Path, reports: Path, run=alone.run_alone, files=None,
              stored=alone._stores_other_rows) -> bool:
    """Rerun one bucket and print its setup, statement and both answers."""
    lines, bs, stmts, shared = _load(subject, ledger, reports, files)
    b = next((x for x in bs if x["id"] == bid), None)
    if b is None:
        raise SystemExit(f"no bucket {bid} in buckets.json")
    n, idx, out, ok, why = _once(subject, lines, stmts, shared, alone._index(lines), b, run, stored=stored)
    print(f"-- setup ({len(idx)} statements)")
    for j in idx:
        print(stmts[j].sql.rstrip().rstrip(";") + ";")
    print(f"-- statement ({_where(lines[n])})")
    print(lines[n]["sql"].rstrip().rstrip(";") + ";")
    if "stored" in out:
        print(f"-- stored rows: before {out['stored']['before']}, after {out['stored']['after']}")
    else:
        print(f"-- PostgreSQL: {buckets.answer(out.get('a') or {})}")
        print(f"-- {subject}: {buckets.answer(out.get('b') or {}) if not out.get('error') else out['error']}")
    print("-- reproduces" if ok else f"-- doesn't reproduce: {why}")
    return ok


def main(argv) -> int:
    if len(argv) < 2 or argv[1] not in ("--round", "--tally", "--bucket", "--complete", "--missing"):
        print(__doc__, file=sys.stderr)
        return 2
    subject, mode, rest = argv[0], argv[1], argv[2:]
    if mode == "--round":
        number = int(rest.pop(0)) if rest and rest[0].isdigit() else None
        ledger = Path(rest[0] if rest else "/ledger")
        reports = Path(rest[1] if len(rest) > 1 else f"/results/reports/{subject}")
        if os.environ.get("POOL") == "0":
            n = run_round(subject, ledger, reports, number=number)
        else:
            from compat.pool import Pool
            with Pool(subject) as pool:
                n = run_round(subject, ledger, reports, number=number, pool=pool)
        print(json.dumps({"subject": subject, "round": n}))
        return 0
    if mode == "--missing":
        if not rest or not rest[0].isdigit():
            print(__doc__, file=sys.stderr)
            return 2
        rounds = int(rest[0])
        ledger = Path(rest[1] if len(rest) > 1 else "/ledger")
        reports = Path(rest[2] if len(rest) > 2 else f"/results/reports/{subject}")
        print(" ".join(str(n) for n in missing(subject, ledger, reports, rounds)))
        return 0
    if mode == "--complete":
        ledger = Path(rest[0] if rest else "/ledger")
        reports = Path(rest[1] if len(rest) > 1 else f"/results/reports/{subject}")
        print(complete_rounds(subject, ledger, reports))
        return 0
    if mode == "--tally":
        reports = Path(rest[0])
        ledger = Path(rest[1] if len(rest) > 1 else "/ledger")
        t = tally(subject, ledger)
        (reports / "confirm.json").write_text(json.dumps(t, indent=1) + "\n")
        print(json.dumps({"subject": subject, "buckets": len(t),
                          "confirmed": sum(1 for x in t.values() if x["confirmed"] == x["runs"] > 0)}))
        return 0
    bid = rest[0]
    ledger = Path(rest[1] if len(rest) > 1 else "/ledger")
    reports = Path(rest[2] if len(rest) > 2 else f"/results/reports/{subject}")
    return 1 if reproduce(subject, bid, ledger, reports) else 0
