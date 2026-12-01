"""Application traffic: what real applications send PostgreSQL, captured from
a server running with log_statement = all and log_line_prefix = ''.

    oracle weights                       writes /corpus/weights.json from /corpus/apps/*.sql
    oracle weights file APP VERSION LOG  writes corpus/apps/APP.sql and APP.refs.json from a capture
    oracle weights check APP             compares the capture's wire recording with its server log

Each application's statements are a corpus file (corpus/apps/<app>.sql), and
together they weight the inventory. Each application counts once: a
member's count in an app is divided by that app's most-used member's count,
the results are summed across apps, and divided by the largest sum. A
member no application uses gets FLOOR.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

FLOOR = 0.01
_ENTRY = re.compile(r"^(LOG|DETAIL|ERROR|STATEMENT|WARNING|NOTICE|HINT|CONTEXT|FATAL|PANIC|DEBUG\d?|INFO):  ")
_STMT = re.compile(r"^LOG:  (?:statement|execute [^:]*): (.*)$", re.S)
_PARAMS = re.compile(r"^DETAIL:  parameters: (.*)$", re.S | re.I)  # "Parameters:" from PostgreSQL 16
_PARAM = re.compile(r"\$(\d+) = (NULL|'(?:[^']|'')*')")


def _entries(log: str):
    """Log entries, with tab-indented continuation lines joined."""
    cur = None
    for line in log.splitlines():
        if _ENTRY.match(line):
            if cur is not None:
                yield cur
            cur = line
        elif cur is not None and line.startswith("\t"):
            cur += "\n" + line[1:]
        elif cur is not None:
            yield cur
            cur = None
    if cur is not None:
        yield cur


def _inline(sql: str, params: str) -> str:
    values = {int(n): v for n, v in _PARAM.findall(params)}
    return re.sub(r"\$(\d+)\b", lambda m: values.get(int(m.group(1)), m.group(0)), sql)


def from_log(log: str) -> list:
    """Statements, in order, with bind parameters inlined as the log quotes them."""
    out = []
    pending_param = False
    for e in _entries(log):
        m = _STMT.match(e)
        if m:
            out.append(m.group(1).strip())
            pending_param = e.startswith("LOG:  execute")
            continue
        p = _PARAMS.match(e)
        if p and pending_param and out:
            out[-1] = _inline(out[-1], p.group(1))
        pending_param = False
    return out


def distinct(statements: list) -> list:
    """The first statement of each shape (pglast fingerprint), in order.
    Statements pglast can't parse are dropped."""
    import pglast
    seen, out = set(), []
    for sql in statements:
        try:
            fp = pglast.parser.fingerprint(sql)
        except Exception:
            continue
        if fp not in seen:
            seen.add(fp)
            out.append(sql)
    return out


def ref_counts(statements: list, inventory: dict) -> dict:
    """How often the statements use each inventory member."""
    from compat.tag import tag
    counts = Counter()
    for sql in statements:
        try:
            counts.update(tag(sql, inventory))
        except Exception:
            continue  # a captured statement pglast can't parse adds nothing
    return dict(sorted(counts.items()))


def weights(app_files: dict, inventory: dict) -> dict:
    """ref -> weight in (0, 1], for every inventory member."""
    return weights_from_counts([ref_counts(s, inventory) for s in app_files.values()], inventory)


def weights_from_counts(per_app: list, inventory: dict) -> dict:
    """Each app counts once: its counts are divided by its own largest count,
    then summed across apps, so a large test suite can't swamp the others."""
    counts = Counter()
    for c in per_app:
        most = max(c.values(), default=0)
        if most:
            counts.update({ref: n / most for ref, n in c.items()})
    top = max(counts.values(), default=0)
    out = {}
    for lattice, keys in inventory.items():
        for k in keys:
            ref = f"{lattice}/{k}"
            out[ref] = max(counts[ref] / top, FLOOR) if top and counts[ref] else FLOOR
    return out


_ANSWERED = {"Q", "P", "B", "E", "D", "C", "S"}  # client messages the server answers in order


def executed(records: list) -> int:
    """How many queries the server ran: simple Query messages, plus the
    Execute messages it processed. A pipelining driver (pgjdbc) sends Parse,
    Bind, Execute and Sync together; when one fails, the server discards the
    rest until Sync, so those Executes never run and are never logged. Each
    connection's answers pair with its requests in order, whatever the
    interleaving between the two directions."""
    total = 0
    for c in sorted({r["c"] for r in records}):
        sent = [r["t"] for r in records if r["c"] == c and r["d"] == "F" and r["t"] in _ANSWERED]
        answers = [r["t"] for r in records if r["c"] == c and r["d"] == "B"]
        if "Z" not in answers:
            continue
        answers = answers[answers.index("Z") + 1:]  # past the startup's ReadyForQuery
        i, failed = 0, False
        for a in answers:
            if i >= len(sent):
                break
            head = sent[i]
            if head == "Q":  # a simple query is logged when it arrives, and ends at ReadyForQuery
                if a == "Z":
                    total += 1
                    i += 1
            elif failed:  # discarding until Sync
                if a == "Z":
                    while i < len(sent) and sent[i] != "S":
                        i += 1
                    i += 1
                    failed = False
            elif a == "E":  # ErrorResponse: the head failed, the rest until Sync is discarded
                total += head == "E"
                failed = True
            elif (head, a) in {("P", "1"), ("B", "2"), ("C", "3"), ("D", "T"), ("D", "n"), ("S", "Z")}:
                i += 1
            elif head == "E" and a in ("C", "I", "s"):
                total += 1
                i += 1
    return total


def transparency(records: list, log: str) -> tuple:
    """The queries the server ran, from the wire recording, and the statements
    it logged. They match when the recording proxy changed nothing."""
    # The postgres image's entrypoint runs a query on its init server, before
    # the server restarts for real. No client sends it, so it doesn't count.
    ready = log.rfind("database system is ready to accept connections")
    return executed(records), len(from_log(log[ready:] if ready >= 0 else log))


def check(app: str, capture: Path) -> int:
    from compat import wire
    _, records = wire.read(capture / f"{app}.wire.jsonl.gz")
    sent, logged = transparency(records, (capture / f"{app}.log").read_text(errors="replace"))
    print(f"{app}: the server ran {sent} queries by the wire recording, and logged {logged} statements")
    return 0 if sent == logged else 1


_HEADER = re.compile(r"^-- Captured from (\S+) \S+ (\S+) against")
_COUNT = re.compile(r"^-- (\d+) statements captured")


def apps_file(corpus: Path) -> dict:
    """corpus/apps.json: each captured application's name, version, size and
    share of the logged statements, most statements first, with the sentences
    the method page shows. The site renders it and computes nothing."""
    from compat import apps
    rows = []
    for path in sorted((Path(corpus) / "apps").glob("*.sql")):
        head = path.read_text(errors="replace").splitlines()[:2]
        m, n = _HEADER.match(head[0]), _COUNT.match(head[1]) if len(head) > 1 else None
        if not m or not n:
            raise SystemExit(f"{path}: no capture header")
        app = m.group(1)
        if app not in apps.NAMES:
            raise SystemExit(f"{path}: {app} has no display name: add it to compat/apps.py")
        rows.append({"id": app, "name": apps.NAMES[app], "version": m.group(2), "what": apps.WHAT[app],
                     "statements": int(n.group(1))})
    total = sum(r["statements"] for r in rows)
    rows.sort(key=lambda r: -r["statements"])
    for r in rows:
        r["share"] = f"{100 * r['statements'] / total:.1f}%" if total else "0.0%"
    return {"apps": rows, "names": apps.phrase([r["name"] for r in rows]),
            "weights_note": f"Each of the {len(rows)} test applications counts once in the feature weights, "
                            "however many statements it sent."}


def capture_file(app: str, version: str, log_path: Path, corpus: Path) -> None:
    """Write corpus/apps/<app>.sql (each statement shape once, in order) and
    corpus/apps/<app>.refs.json (member counts over the full traffic)."""
    from compat.inventory import keys, load
    stmts = from_log(Path(log_path).read_text(errors="replace"))
    recording = Path(log_path).parent / f"{app}.wire.jsonl.gz"
    if recording.exists():  # the recorder started before the version was known
        from compat import wire
        wire.stamp(recording, version=version)
    inv = keys(load(Path("/lattices")))
    out = corpus / "apps"
    out.mkdir(parents=True, exist_ok=True)
    body = [f"-- Captured from {app} {version} against PostgreSQL 17.12 with log_statement = all.",
            f"-- {len(stmts)} statements captured; each statement shape appears once, in first-seen order.", ""]
    body += [s.rstrip().rstrip(";") + ";" for s in distinct(stmts)]
    (out / f"{app}.sql").write_text("\n".join(body) + "\n")
    (out / f"{app}.refs.json").write_text(json.dumps(ref_counts(stmts, inv), indent=0) + "\n")
    print(f"{app}: {len(stmts)} statements, {len(body) - 3} distinct")


def main(argv) -> int:
    from compat.inventory import keys, load
    corpus = Path("/corpus")
    if argv and argv[0] == "file":   # oracle weights file APP VERSION LOG
        capture_file(argv[1], argv[2], Path(argv[3]), corpus)
        return 0
    if argv and argv[0] == "check":  # oracle weights check APP
        return check(argv[1], corpus / ".capture")
    inv = keys(load(Path("/lattices")))
    per_app = [json.loads(p.read_text()) for p in sorted((corpus / "apps").glob("*.refs.json"))]
    w = weights_from_counts(per_app, inv)
    files = per_app
    (corpus / "weights.json").write_text(json.dumps(dict(sorted(w.items())), indent=0) + "\n")
    (corpus / "apps.json").write_text(json.dumps(apps_file(corpus), indent=1) + "\n")
    used = len({ref for c in per_app for ref in c})
    print(f"weights: {used} of {len(w)} members used by {len(files)} applications")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
