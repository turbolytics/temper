"""REPORT.md for one subject: what's broken first, then the score.

    oracle report SUBJECT OUT_DIR [LEDGER]

The headline score is the weighted share of the tested features that pass:
of the claimed members in the scored lists, those the corpus decided (pass,
fail or documented). A member's weight is how often captured application
traffic uses it (corpus/weights.json); a member no application uses gets
FLOOR. Untested and undecided members are left out of the score and shown
as coverage beside it. What a product claims comes from compat/scope.py.
"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from compat import buckets
from compat.verdict import FAILING, PROVING, decide, load_outcomes

FLOOR = 0.01
SCORED = ("sql.command", "sql.syntax", "sql.function", "sql.operator", "sql.type")
NOT_SCORED = {
    "sql.standard": "no statement maps to an SQL-standard feature id yet",
    "server.setting": "not scored in this version of the method",
    "server.errcode": "not scored in this version of the method",
    "catalog.table": "not scored in this version of the method",
}
TOP = 20


def scored_refs(subject: str, inventory: dict, scope_root: Path | None = None) -> set:
    """The members the headline score can count for this subject: the scored
    lists, less what the product does not claim (subjects/<name>/scope.yml)."""
    from compat.scope import not_claimed
    refs = {f"{lat}/{k}" for lat in SCORED for k in inventory.get(lat, ())}
    return refs - not_claimed(subject, inventory, scope_root)


def _shown(o) -> str:
    """The statement as it ran (a rewritten table-less SELECT shows its rewrite)."""
    return o.get("sent") or o["sql"]


def weight(weights: dict, ref: str) -> float:
    return weights.get(ref, FLOOR)


def _tested(v, all_refs: set) -> set:
    """The members the corpus decided: passed, failed or documented."""
    return all_refs & (v.passed | set(v.failed) | set(v.documented))


def score(v, weights: dict, all_refs: set) -> float:
    """The weighted share of the tested members that pass."""
    tested = _tested(v, all_refs)
    total = sum(weight(weights, r) for r in tested)
    if not total:
        return 0.0
    return sum(weight(weights, r) for r in tested if r in v.passed) / total


def coverage(v, weights: dict, all_refs: set) -> tuple:
    """(tested, claimed, weighted share tested) over the scored members."""
    tested = _tested(v, all_refs)
    total = sum(weight(weights, r) for r in all_refs)
    w = sum(weight(weights, r) for r in tested) / total if total else 0.0
    return len(tested), len(all_refs), w


def _cell(s, n=120):
    s = "" if s is None else str(s)
    s = " ".join(s.split())
    s = s.replace("|", "\\|")
    return s if len(s) <= n else s[: n - 1] + "…"


_answer = buckets.answer


TYPE_ONLY = "different column types, same values"


def _both_answered(o) -> bool:
    return (o["outcome"] == "differs" and not (o.get("a") or {}).get("sqlstate")
            and not (o.get("b") or {}).get("sqlstate"))


def _silent(o) -> bool:
    """A wrong value, not only a different type or column name."""
    return _both_answered(o) and o.get("reason") != TYPE_ONLY


def _cols(r):
    return ", ".join(f"{n} {t}" for n, t in ((r or {}).get("cols") or []))


def isolated_counts(outcomes: list) -> dict:
    """Pass 2's results: knock-ons, roots and unverified, the unverified ones
    by reason code, and how many candidates got the same verdict in every run.
    A knock-on counts by its isolated result, though its outcome became Blocked."""
    results, by_code = Counter(), Counter()
    same = runs = 0
    for o in outcomes:
        iso = o.get("isolated")
        if not iso:
            continue
        results[iso["result"]] += 1
        if iso["result"] == "unverified":
            by_code[iso.get("code") or "unknown"] += 1
        if iso.get("runs"):
            runs += 1
            same += len({r["result"] for r in iso["runs"]}) == 1
    return {"knock_on": results["knock_on"], "root": results["root"], "unverified": results["unverified"],
            "unverified_by": dict(sorted(by_code.items())), "agreement": {"same": same, "candidates": runs}}


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _root_causes(outcomes: list) -> list:
    """The statements that knock-ons point back to, most knock-ons first,
    then the differences the isolated check couldn't verify."""
    L = ["## Root causes", "",
         "Each difference that matched PostgreSQL when run alone, with PostgreSQL's inputs, is a knock-on of an "
         "earlier statement. These are those statements.", ""]
    # Several statements can share a file and line: a root's position "n",
    # when it has one, names the statement exactly.
    by_root, objects, stmt = Counter(), {}, {}
    where = {(o["file"], o["line"]): o for o in outcomes}
    for o in outcomes:
        r = o.get("root")
        if o["outcome"] == "drift" and r:
            n = r.get("n")
            key = (r["file"], r["line"], -1 if n is None else n)
            by_root[key] += 1
            objects.setdefault(key, set()).update(o.get("via") or ())
            stmt[key] = outcomes[n] if n is not None and n < len(outcomes) else where.get((r["file"], r["line"]), {})
    if not by_root:
        L += ["None.", ""]
    else:
        L += ["| Root | Statement | Outcome | Knock-ons | Objects |", "|---|---|---|---|---|"]
        for key, count in sorted(by_root.items(), key=lambda kv: (-kv[1], str(kv[0])))[:TOP]:
            f, n, _ = key
            o = stmt[key]
            L.append(f"| {f}:{n} | `{_cell(_shown(o), 80) if o else ''}` | {o.get('outcome', '')} | {count} | "
                     f"{', '.join(f'`{x}`' for x in sorted(objects[key]))} |")
        L.append("")
    iso = isolated_counts(outcomes)
    L += [f"Checked alone: {_plural(iso['knock_on'], 'knock-on', 'knock-ons')}, "
          f"{_plural(iso['root'], 'root', 'roots')}, {iso['unverified']} unverified.", ""]
    if iso["agreement"]["candidates"]:
        L += [f"{iso['agreement']['same']} of {iso['agreement']['candidates']} got the same verdict in every run.", ""]
    if iso["unverified_by"]:
        L += ["| Why unverified | Count |", "|---|---|"]
        L += [f"| {code} | {n} |" for code, n in iso["unverified_by"].items()]
        L.append("")
    unverified = [o for o in outcomes if (o.get("isolated") or {}).get("result") == "unverified"]
    L += [f"{len(unverified)} differences were checked alone and could not be verified; they still count.", ""]
    if unverified:
        L += ["| Statement | Where | Why |", "|---|---|---|"]
        for o in unverified[:TOP]:
            L.append(f"| `{_cell(_shown(o), 80)}` | {o['file']}:{o['line']} | {_cell(o['isolated']['why'])} |")
        L.append("")
    return L


TYPE_LABEL = {"crash": "Crash", "silent": "Silent wrong answer", "wrong_error": "Wrong error",
              "type": "Different type", "refused": "Refused"}


def _buckets_section(bs: list) -> list:
    L = ["## Buckets", "",
         "Every difference that counts, grouped by cause and ranked by score: severity × impact. Severity: crash 5, "
         "silent wrong answer 4, wrong error 3, different type 2, refused 1. Impact: 10 when it holds a statement one "
         "of the test applications sent, or its feature carries at least 0.1 of their weight, 5 when a test "
         "application uses the feature, 1 otherwise. The test applications are the Django, psycopg and pg_dump "
         "test suites.", ""]
    if not bs:
        return L + ["None.", ""]
    L += ["| Rank | Score | Type | Impact | Feature | Signature | Members (apps) | Representative |",
          "|---|---|---|---|---|---|---|---|"]
    for b in bs[:TOP]:
        t = TYPE_LABEL[b["type"]] + (" (documented)" if b["documented"] else "")
        r = b["representative"]
        L.append(f"| {b['rank']} | {b['score']} | {t} | {b['impact']} | `{_cell(b['feature'], 60)}` | "
                 f"{_cell(b['signature'], 80)} | {b['members']} ({b['app_members']}) | {r['file']}:{r['line']} |")
    L += ["", f"{len(bs)} buckets in all; buckets.json lists every one with its members.", ""]
    return L


def write_buckets(path: Path, subject: str, bs: list, version: str | None) -> None:
    Path(path).write_text(json.dumps({"subject": subject, "method_version": version, "buckets": bs}, indent=1) + "\n")


def method_info(path: Path = Path("/METHOD")) -> dict:
    """METHOD's key: value lines, or {} when it isn't mounted."""
    try:
        text = Path(path).read_text()
    except OSError:
        return {}
    out = {}
    for line in text.splitlines():
        if line and not line.startswith("#") and ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def method_version(path: Path = Path("/METHOD")) -> str | None:
    """The method version from METHOD, or None when it isn't mounted."""
    return method_info(path).get("version")


from compat.apps import NAMES as APP_NAMES  # noqa: E402


def suites_phrase(names: list) -> str:
    """"The Django, psycopg and pg_dump test suites": the test applications, by name."""
    if len(names) == 1:
        return f"The {names[0]} test suite"
    return f"The {', '.join(names[:-1])} and {names[-1]} test suites"


def _apps(outcomes: list) -> list:
    """Each application's statements the subject ran, and the share that match."""
    per_app = defaultdict(lambda: [0, 0])
    for o in outcomes:
        if o["file"].startswith("app:") and o["outcome"] not in ("noise", "postgres_executed"):
            per_app[o["file"][4:]][1] += 1
            if o["outcome"] in PROVING:
                per_app[o["file"][4:]][0] += 1
    return [{"id": f"app:{a}", "name": APP_NAMES.get(a, a), "share": m / n, "statements": n}
            for a, (m, n) in sorted(per_app.items())]


def pins_from_compose(subject: str, path: Path = Path("/compose.yml")) -> list:
    """The product's and PostgreSQL's images, digests included, from compose.yml."""
    from compat.db import SUBJECTS
    from compat.subjects import SUBJECTS as META
    import yaml
    try:
        services = (yaml.safe_load(Path(path).read_text()) or {}).get("services") or {}
    except OSError:
        return []
    s = SUBJECTS[subject]
    out = []
    for name, host in ((META[subject]["product"], s.host_b), ("PostgreSQL", s.host_a)):
        image = (services.get(host) or {}).get("image")
        if image and image not in {p["image"] for p in out}:
            out.append({"name": name, "image": image})
    return out


def _groups(v, all_refs: set) -> list:
    """Each scored feature group's tested features: how many match, how many differ."""
    out = []
    for lat in SCORED:
        refs = {r for r in all_refs if r.startswith(lat + "/")}
        if refs:
            out.append({"key": lat, "members": len(refs), "match": len(refs & v.passed),
                        "differ": len(refs & (set(v.failed) | set(v.documented)))})
    return out


def report_data(subject: str, v, outcomes: list, weights: dict, all_refs: set, method: dict, pins: list,
                inventory_total: int | None = None, provenance: dict | None = None) -> dict:
    """The report's numbers as data, for the report PDFs (report.json)."""
    from compat import scope
    from compat.subjects import SUBJECTS as META
    tested, claimed, weighted = coverage(v, weights, all_refs)
    bs = buckets.build(outcomes, v.passed, set(v.failed), weights)
    num = lambda k: int(method[k]) if method.get(k, "").isdigit() else None
    return {
        "subject": subject,
        "method": {"version": method.get("version"), "date": method.get("date")},
        "postgres_version": META.get(subject, {}).get("postgres"),
        "score": score(v, weights, all_refs),
        "coverage": {"tested": tested, "claimed": claimed, "weighted": weighted},
        "groups": _groups(v, all_refs),
        "inventory_total": inventory_total,
        "counts": dict(sorted(Counter(o["outcome"] for o in outcomes).items())),
        "crashes": [{"file": o["file"], "line": o["line"], "sql": _shown(o), "reason": o.get("reason") or ""}
                    for o in outcomes if o["outcome"] == "crash"],
        "apps": _apps(outcomes),
        "scope": [{"members": ", ".join(e["members"]), "why": e["why"], "cite": e["cite"]}
                  for e in scope.load(subject)],
        "pins": pins,
        "control": {"statements": num("control_statements"), "matched": num("control_matched"),
                    "noise": num("control_noise")},
        "summary": summary(v, outcomes, weights, all_refs, bs),
        "isolated": isolated_counts(outcomes),
        "provenance": provenance,
    }


TOP_FAILING, LARGEST_UNSCORED = 10, 5


def summary(v, outcomes: list, weights: dict, all_refs: set, bs: list) -> dict:
    """The numbers that open the report: the score and what it lost, the
    buckets by type, and the differences the score doesn't see."""
    tested = _tested(v, all_refs)
    total = sum(weight(weights, r) for r in tested)
    lost = {r: weight(weights, r) / total for r in tested if r not in v.passed} if total else {}
    groups = Counter()
    for r, x in lost.items():
        groups[r.split("/", 1)[0]] += x

    def reason(r):
        ex = (v.failed.get(r) or {}).get("example") or {}
        return ex.get("reason") or (f"documented: {v.documented[r]}" if r in v.documented else "")

    by_type = {}
    for b in bs:
        t = by_type.setdefault(b["type"], {"buckets": 0, "statements": 0})
        t["buckets"] += 1
        t["statements"] += b["members"]
    unscored = [b for b in bs if not b["scored"]]
    largest = sorted(unscored, key=lambda b: (-b["members"], b["rank"]))[:LARGEST_UNSCORED]
    return {
        "score": score(v, weights, all_refs), "lost": sum(lost.values()),
        "lost_by_group": [{"group": g, "lost": x} for g, x in sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))],
        "top_failing": [{"feature": r, "lost": x, "reason": reason(r)}
                        for r, x in sorted(lost.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_FAILING]],
        "issues": {"buckets": len(bs), "statements": sum(b["members"] for b in bs),
                   "by_type": {k: by_type[k] for k in sorted(by_type)},
                   "app_hit": sum(1 for b in bs if b["app_members"]),
                   "test_suites": [a["name"] for a in sorted(_apps(outcomes), key=lambda a: -a["statements"])],
                   "documented": sum(1 for b in bs if b["documented"])},
        "unscored": {"buckets": len(unscored), "statements": sum(b["members"] for b in unscored),
                     "largest": [{"feature": b["feature"], "type": b["type"], "signature": b["signature"],
                                  "statements": b["members"]} for b in largest]},
    }


def _summary_section(s: dict) -> list:
    pct = lambda x: f"{x * 100:.1f}%"
    L = ["## Summary", "",
         f"Score {pct(s['score'])}; the failing features cost {pct(s['lost'])}"
         + (": " + ", ".join(f"{g['group']} {pct(g['lost'])}" for g in s["lost_by_group"]) if s["lost_by_group"] else "")
         + ".", ""]
    if s["top_failing"]:
        L += ["| Failing feature | Score lost | Why |", "|---|---|---|"]
        L += [f"| `{f['feature']}` | {pct(f['lost'])} | {_cell(f['reason'], 80)} |" for f in s["top_failing"]]
        L.append("")
    i = s["issues"]
    types = ", ".join(f"{TYPE_LABEL[k].lower()} {t['buckets']} ({t['statements']} statements)" for k, t in i["by_type"].items())
    n = i["app_hit"]
    hit = (f"{suites_phrase(i['test_suites'])} hit {n} {'issue' if n == 1 else 'issues'}."
           if i.get("test_suites") else "No test application's statements were captured.")
    L += [f"{i['buckets']} distinct issues from {i['statements']} statements" + (f": {types}" if types else "") + ". "
          f"{hit} The product documents {i['documented']}.", ""]
    u = s["unscored"]
    L += [f"{u['buckets']} issues ({u['statements']} statements) don't move the score: every feature they use passes "
          "in another statement, and the score asks whether each feature works at least once.", ""]
    if u["largest"]:
        L += ["| Feature | Type | Signature | Statements |", "|---|---|---|---|"]
        L += [f"| `{x['feature']}` | {TYPE_LABEL[x['type']]} | {_cell(x['signature'], 80)} | {x['statements']} |"
              for x in u["largest"]]
        L.append("")
    return L


def render_report(subject: str, v, outcomes: list, weights: dict, all_refs: set) -> str:
    L = [f"# {subject}: PostgreSQL compatibility", ""]
    counts = Counter(o["outcome"] for o in outcomes)
    L += ["Statements replayed: " + ", ".join(f"{k} {n}" for k, n in sorted(counts.items())), ""]
    bs = buckets.build(outcomes, v.passed, set(v.failed), weights)
    L += _summary_section(summary(v, outcomes, weights, all_refs, bs))

    L += ["## Crashes", ""]
    crashes = [o for o in outcomes if o["outcome"] == "crash"]
    if not crashes:
        L += ["None.", ""]
    else:
        L += ["| Statement | Where | Error |", "|---|---|---|"]
        for o in crashes:
            L.append(f"| `{_cell(_shown(o))}` | {o['file']}:{o['line']} | {_cell(o.get('reason'))} |")
        L.append("")

    L += ["## Silent wrong answers", "",
          "Both answered, without an error, and the answers differ. These are the reportable bugs, after a 10/10 rerun.", ""]
    blamed = {}
    for ref, f in v.failed.items():
        if _silent(f["example"]):
            blamed[ref] = f
    silent_rows = sorted(blamed.items(), key=lambda kv: (-weight(weights, kv[0]), kv[0]))[:TOP]
    if not silent_rows:
        L += ["None.", ""]
    else:
        L += ["| Feature | Statement | PostgreSQL | Subject | Reproduce |", "|---|---|---|---|---|"]
        for ref, f in silent_rows:
            e = f["example"]
            L.append(f"| `{ref}` | `{_cell(_shown(e), 80)}` | `{_cell(_answer(e['a']), 60)}` | "
                     f"`{_cell(_answer(e['b']), 60)}` | `oracle repro {subject} '{ref}'` |")
        L.append("")
    unattributed = [o for o in outcomes if _silent(o)]
    L += [f"Statements with a silent wrong answer, attributed or not: {len(unattributed)}.", ""]
    L += _root_causes(outcomes)
    L += _buckets_section(bs)

    L += ["## Different result types", "",
          "Same values, but a different column type or name. Applications that read by type or name see the difference.", ""]
    typed = {r: f for r, f in v.failed.items() if _both_answered(f["example"]) and not _silent(f["example"])}
    if not typed:
        L += ["None.", ""]
    else:
        L += ["| Feature | Statement | PostgreSQL columns | Subject columns |", "|---|---|---|---|"]
        for ref, f in sorted(typed.items(), key=lambda kv: (-weight(weights, kv[0]), kv[0]))[:TOP]:
            e = f["example"]
            L.append(f"| `{ref}` | `{_cell(_shown(e), 80)}` | {_cell(_cols(e['a']), 60)} | {_cell(_cols(e['b']), 60)} |")
        L.append("")

    L += ["## Different column names", "",
          "Same types and values, different column names, often a default such as `?column?`. These count as matches.", ""]
    named = [o for o in outcomes if o["outcome"] == "names"]
    if not named:
        L += ["None.", ""]
    else:
        L += [f"{len(named)} statements.", "", "| Statement | PostgreSQL columns | Subject columns |", "|---|---|---|"]
        for o in named[:TOP]:
            L.append(f"| `{_cell(_shown(o), 80)}` | {_cell(_cols(o['a']), 60)} | {_cell(_cols(o['b']), 60)} |")
        L.append("")

    L += ["## Score", ""]
    s = score(v, weights, all_refs)
    tested, claimed, wcov = coverage(v, weights, all_refs)
    L += [f"**{s:.1%}** of the tested features pass, weighted by how often applications use them.", "",
          f"Coverage: {tested} of {claimed} claimed features tested ({wcov:.1%} by weight). Untested and undecided "
          "features are left out of the score.", ""]
    L += ["| Lattice | Members | Pass | Fail | Documented | Undecided | Not exercised |", "|---|---|---|---|---|---|---|"]
    for lat in SCORED:
        refs = {r for r in all_refs if r.startswith(lat + "/")}
        if not refs:
            continue
        L.append(f"| `{lat}` | {len(refs)} | {len(refs & v.passed)} | {len(refs & set(v.failed))} | "
                 f"{len(refs & set(v.documented))} | {len(refs & set(v.undecided))} | {len(refs & v.unexercised)} |")
    flat = len(all_refs & v.passed)
    L += ["", f"Unweighted: {flat} of {tested} tested features pass.", ""]

    L += ["## Applications", "",
          "Each application's share of its own captured statements that match, of those the subject ran.", ""]
    per_app = defaultdict(lambda: [0, 0])
    for o in outcomes:
        if o["file"].startswith("app:") and o["outcome"] not in ("noise", "postgres_executed"):
            per_app[o["file"][4:]][1] += 1
            if o["outcome"] in PROVING:
                per_app[o["file"][4:]][0] += 1
    if not per_app:
        L += ["No application traffic captured yet.", ""]
    else:
        L += ["| Application | Match | Share |", "|---|---|---|"]
        for app, (m, n) in sorted(per_app.items()):
            L.append(f"| {app} | {m} of {n} | {m / n:.1%} |")
        L.append("")

    L += ["## Documented differences", ""]
    if not v.documented:
        L += ["None.", ""]
    else:
        L += ["| Feature | Rule |", "|---|---|"]
        L += [f"| `{r}` | {_cell(rule)} |" for r, rule in sorted(v.documented.items())]
        L.append("")

    L += ["## Refused and other failures", ""]
    other = {r: f for r, f in v.failed.items() if r not in blamed and r not in typed}
    if not other:
        L += ["None.", ""]
    else:
        L += ["| Feature | Outcome | Statement | Subject |", "|---|---|---|---|"]
        for r, f in sorted(other.items(), key=lambda kv: (-weight(weights, kv[0]), kv[0])):
            e = f["example"]
            L.append(f"| `{r}` | {e['outcome']} | `{_cell(_shown(e), 80)}` | `{_cell(_answer(e['b']), 80)}` |")
        L.append("")

    L += ["## Undecided", "", "A failing statement used several unproven features; none is blamed.", ""]
    L += [", ".join(f"`{r}`" for r in sorted(v.undecided)) or "None.", ""]
    L += ["## Not exercised", "", "No statement the subject ran proves or disproves these.", ""]
    L += [", ".join(f"`{r}`" for r in sorted(v.unexercised & all_refs)) or "None.", ""]
    L += ["## Not scored", ""]
    L += [f"- `{lat}`: {why}." for lat, why in NOT_SCORED.items()]
    from compat.scope import load as load_scope
    for e in load_scope(subject):
        L += [f"- Not claimed: {', '.join(f'`{m}`' for m in e['members'])}. {e['why']} ({e['cite']})"]
    L += ["", "## Noise and row order", "",
          f"{counts.get('noise', 0)} statements gave two different answers on PostgreSQL itself and were dropped.",
          f"{counts.get('drift', 0)} statements failed only as a knock-on of an earlier difference (an aborted "
          "transaction, an object one side lacks, or an object an earlier statement changed differently); they "
          "prove and blame nothing.",
          f"{counts.get('order', 0)} statements returned the same rows in another order under ORDER BY; tied rows may "
          "come back in any order, so these neither prove nor disprove a feature. A different order on unique "
          "keys would be a bug; check these samples by hand.", ""]
    samples = [o for o in outcomes if o["outcome"] == "order"][:TOP]
    if samples:
        L += ["| Statement | Where | PostgreSQL | Subject |", "|---|---|---|---|"]
        for o in samples:
            L.append(f"| `{_cell(_shown(o), 80)}` | {o['file']}:{o['line']} | `{_cell(_answer(o['a']), 50)}` | "
                     f"`{_cell(_answer(o['b']), 50)}` |")
        L.append("")
    return "\n".join(L)


def checked_provenance(ledger: Path, subject: str) -> dict | None:
    """The ledger's last provenance line. Exits when the ledger changed after
    the stage that wrote it; warns when the ledger has no provenance."""
    from compat import provenance
    line = provenance.verify(ledger, subject)
    if line is None:
        print(f"warning: {Path(ledger) / subject} has no provenance: a stage older than method 1.3 wrote it",
              file=sys.stderr)
    return line


def main(argv) -> int:
    from compat.inventory import keys, load
    subject, out = argv[0], Path(argv[1])
    ledger = Path(argv[2] if len(argv) > 2 else "/ledger")
    prov = checked_provenance(ledger, subject)
    inv = keys(load(Path("/lattices")))
    all_refs = scored_refs(subject, inv)
    outcomes = load_outcomes(ledger, subject, inv)
    v = decide(outcomes, all_refs)
    wpath = Path("/corpus/weights.json")
    weights = json.loads(wpath.read_text()) if wpath.exists() else {}
    out.mkdir(parents=True, exist_ok=True)
    (out / "REPORT.md").write_text(render_report(subject, v, outcomes, weights, all_refs))
    write_buckets(out / "buckets.json", subject, buckets.build(outcomes, v.passed, set(v.failed), weights),
                  method_version())
    (out / "report.json").write_text(json.dumps(
        report_data(subject, v, outcomes, weights, all_refs, method_info(), pins_from_compose(subject),
                    inventory_total=sum(len(members) for members in inv.values()), provenance=prov),
        indent=1) + "\n")
    print(f"wrote {out / 'REPORT.md'}, buckets.json and report.json")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
