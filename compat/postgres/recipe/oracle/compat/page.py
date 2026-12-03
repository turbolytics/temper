"""Everything a product's public report page shows, computed here.

The site renders page.json and computes nothing: every count, label, split,
order and filter is decided in this module.
"""
import csv
import io
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import yaml

from compat import risk

PAGE_VERSION = 2
SHORT = 120  # the longest answer the findings table shows on its one line
CONFIRM_RUNS = 10  # rounds on fresh servers a confirmation takes
UNVERIFIED = "Couldn't isolate"
_OUTCOME_LABEL = {key: label for key, label, _, _ in risk.OUTCOMES}


def confirmation(entry: dict | None) -> tuple:
    """(label, confirmed) for a bucket's confirm.json entry."""
    if not entry or not entry.get("runs"):
        return "Not yet confirmed", False
    k, n = entry["confirmed"], entry["runs"]
    if n < CONFIRM_RUNS:
        return f"Not yet confirmed ({k}/{n} so far)", False
    if k == n:
        return f"Confirmed {k}/{n}", True
    if k == 0:
        return "Didn't reproduce alone", False
    return f"Intermittent, {k}/{n}", False


def label_of(b: dict, confirm: dict) -> tuple:
    """(label, confirmed) for a bucket: an unverified bucket is never
    confirmed, since confirmation skips it."""
    return (UNVERIFIED, False) if b.get("unverified") else confirmation(confirm.get(b["id"]))


def _short(text: str, limit: int = SHORT) -> str:
    """An answer on one line, cut to `limit` characters."""
    one = " ".join((text or "").split())
    return one if len(one) <= limit else one[:limit - 1] + "…"


ROWS = 6  # the most rows an example shows
SQL_SHORT = 400  # the longest statement an example shows


def answer(text: str, crashed: bool = False) -> str:
    """One side's answer in plain words: rows one per line, else the error
    text. A crashed product has no answer, only the crash."""
    if crashed:
        return "The server crashed."
    try:
        rows = json.loads(text or "")
    except ValueError:
        return text or ""
    if rows is None:
        return "No error"
    if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
        return text
    if not rows:
        return "No rows"
    lines = [_short(", ".join("NULL" if v is None else str(v) for v in r)) for r in rows[:ROWS]]
    if len(rows) > ROWS:
        lines.append(f"… and {len(rows) - ROWS} more rows")
    return "\n".join(lines)


def _issue(b: dict, subject: str, names: dict, label: str, review: dict, inherit: dict | None = None) -> dict:
    note = (review.get("buckets") or {}).get(b["id"]) or {}
    base = ((inherit or {}).get("buckets") or {}).get(b["id"]) or {}
    rep = b["representative"]
    first = b["feature"].split("|")[0]  # when blame is undecided, the first feature names the row
    group, _, feature_name = first.partition("/")
    return {
        "anchor": b["id"], "rank": b["rank"], "type": b["type"], "type_label": risk.TYPE_TEXT[b["type"]][0],
        "outcome": risk.outcome(b["type"]), "outcome_label": _OUTCOME_LABEL[risk.outcome(b["type"])],
        "feature": b["feature"], "feature_name": feature_name or first, "kind": group.rsplit(".", 1)[-1],
        "what": note.get("impact") or risk.TYPE_TEXT[b["type"]][0],
        "postgres_short": _short(rep.get("postgres")), "product_short": _short(rep.get("product")),
        "statements": b["members"], "suite_statements": b["app_members"],
        "columns": [names[c] for c in names if b["columns"].get(c)],
        "sql": rep.get("sql") or "", "postgres": rep.get("postgres") or "", "product": rep.get("product") or "",
        "confirmation": label, "repro": f"oracle confirm {subject} --bucket {b['id']}",
        "issue": note.get("issue") or "", "inherited": (review.get("inherited") or {}).get(b["id"]) or "",
        # Computed by oracle inherit: the product's base release fails the same way.
        "inherited_from": f"PostgreSQL {inherit['postgres']}" if base.get("status") == "inherited" else "",
        "impact": note.get("impact") or "",
        # Only a private page holds withheld findings: publish strips them otherwise.
        "withheld": b["id"] in (review.get("withheld") or {}),
        "withheld_why": (review.get("withheld") or {}).get(b["id"]) or "",
        # A difference from the product's setup, not its behavior (review.yml expected).
        "expected": (review.get("expected") or {}).get(b["id"]) or "",
    }


WHERE_KINDS = {"discussions": "Discussion", "issues": "Issue", "pull": "Pull request"}


def _cause(b: dict, issue: dict) -> str:
    """One cause per issue, in this order: withheld, expected (the product's
    setup), documented (its own docs), inherited (a dependency or the base
    PostgreSQL release), else the product's own."""
    if issue["withheld"]:
        return "withheld"
    if issue["expected"]:
        return "expected"
    if b.get("documented"):
        return "documented"
    if issue["inherited"] or issue["inherited_from"]:
        return "inherited"
    return "own"


def where_label(url: str) -> str:
    """The link text for where the review was shared: "Discussion #1152" for
    a GitHub discussion, issue or pull request, otherwise the URL itself."""
    m = re.search(r"github\.com/[^/]+/[^/]+/(discussions|issues|pull)/(\d+)", url)
    return f"{WHERE_KINDS[m.group(1)]} #{m.group(2)}" if m else url


def build_page(report: dict, buckets: list, confirm: dict, review: dict, inherit: dict | None = None) -> dict:
    """The page.json for a report. `review` is validated and `buckets` hold
    no withheld bucket: publish does both before calling this."""
    subject, apps = report["subject"], report["apps"]
    app_ids = [a["id"] for a in apps]
    names = {a["id"]: a["name"] for a in apps} | {risk.OTHER: risk.OTHER}
    buckets = sorted(buckets, key=lambda b: b["rank"])
    issues, confirmed_ids, state = {}, set(), {}
    for b in buckets:
        b["columns"] = risk.columns(b["locations"], app_ids)
        # The isolated check couldn't run these alone, so confirmation skips them.
        label, ok = label_of(b, confirm)
        issues[b["id"]] = _issue(b, subject, names, label, review, inherit)
        state[b["id"]] = label
        if ok:
            confirmed_ids.add(b["id"])
    confirmed = [b for b in buckets if b["id"] in confirmed_ids]
    present = {b["type"] for b in confirmed}
    causes = {"own": 0, "inherited": 0, "expected": 0, "documented": 0, "withheld": 0,
              "base": f"PostgreSQL {inherit['postgres']}" if inherit else ""}
    # Only what is tracked: nobody checked the tracker for the rest, so the
    # page never says an issue isn't there.
    tracker = {"tracked": 0}
    for b in confirmed:
        cause = _cause(b, issues[b["id"]])
        causes[cause] += 1
        if cause == "withheld":
            continue
        if issues[b["id"]]["issue"]:
            tracker["tracked"] += 1
    counts = report.get("counts") or {}
    risks = risk.rollup(confirmed, apps)
    if "groups" not in report or not report.get("inventory_total"):
        raise SystemExit("report.json has no feature groups: rerun oracle report to write a new one")
    groups = [g for g in report["groups"] if g["match"] + g["differ"]]
    widest = max((g["match"] + g["differ"] for g in groups), default=0)
    surface = [{"key": g["key"], "label": risk.GROUP_LABEL.get(g["key"], g["key"]), "match": g["match"],
                "differ": g["differ"],
                "issues": sum(1 for b in confirmed if b["feature"].split("|")[0].startswith(g["key"] + "/")),
                "match_share": g["match"] / widest, "differ_share": g["differ"] / widest}
               for g in sorted(groups, key=lambda g: -(g["match"] + g["differ"]))]
    by_key = {r["key"]: r for r in risks}
    most = max((r["issues"] for r in risks), default=0)
    # Each row's example: the review's first top pick of that outcome, else its
    # highest-ranked confirmed finding. A difference from the setup never is.
    shown = [i for i in review.get("teaser") or [] if i in confirmed_ids] + [b["id"] for b in confirmed]
    example = {}
    for i in shown:
        x = issues[i]
        if not x["expected"]:
            example.setdefault(x["outcome"], {"anchor": x["anchor"], "what": x["what"], "sql": _short(x["sql"], SQL_SHORT),
                                              "postgres_answer": answer(x["postgres"]),
                                              "product_answer": answer(x["product"], crashed=x["type"] == "crash")})
    bucket_rows = [{"key": key, "label": label, "meaning": meaning, "tone": tone, "issues": by_key[key]["issues"],
                    "share": (by_key[key]["issues"] / most) if most else 0,
                    "seen": [{"name": n, "issues": c["issues"]}
                             for n, c in zip(names.values(), by_key[key]["cells"]) if c["issues"]]}
                   for key, (label, meaning, tone) in risk.PLAIN.items()]
    major = str(report["postgres_version"]).split(".")[0]
    matching = sum(g["match"] for g in report["groups"])
    name = review["name"]
    scope_steps = [
        {"n": report["inventory_total"], "title": f"PostgreSQL {major} features",
         "detail": "Everything in the catalog we test against."},
        # review.yml's scope_note says it in the product's terms; it differs
        # between an extension and a database of its own.
        {"n": report["coverage"]["claimed"], "title": f"features {name} is responsible for",
         "detail": str(review.get("scope_note") or f"These features are covered by {name}'s documentation.")},
        {"n": report["coverage"]["tested"], "title": "features we could compare",
         "detail": f"A query using the feature ran on {name}, so there was an answer to check."},
        {"n": matching, "title": "give PostgreSQL's answer",
         "detail": f"{report['coverage']['tested'] - matching} differ. Those are the red in the bars below."}]
    summary = json.loads(json.dumps(report.get("summary") or {}))  # a copy: the page adds labels to it
    for x in (summary.get("unscored") or {}).get("largest") or []:
        x["outcome_label"] = _OUTCOME_LABEL[risk.outcome(x["type"])]
    return {
        "page_version": PAGE_VERSION,
        "subject": subject, "name": str(review["name"]), "version": str(review["version"]),
        "slug": f"{review['name']}-{review['version']}", "report_id": str(review["report_id"]),
        "tested": str(review["tested"]), "postgres_version": report["postgres_version"],
        "method": {"version": report["method"]["version"], "date": report["method"]["date"]},
        "header": {"score": report["score"], "coverage": report["coverage"]["weighted"],
                   "tested_features": report["coverage"]["tested"], "claimed": report["coverage"]["claimed"],
                   "crashes": sum(1 for b in confirmed if b["type"] == "crash"),
                   "silent": sum(1 for b in confirmed if b["type"] == "silent"),
                   "withheld": int(review.get("withheld_count") or 0)},
        "held_up": str(review.get("held_up") or ""),
        "apps": [{"name": a["name"], "share": a["share"]} for a in apps],
        "columns": [{"id": c, "name": n} for c, n in names.items()],
        "scope_steps": scope_steps, "surface": surface, "buckets": bucket_rows,
        # shown after the chart, in its order, so the bars stay together
        "examples": [{"key": r["key"], "label": r["label"], "tone": r["tone"]} | example[r["key"]]
                     for r in bucket_rows if r["key"] in example],
        "risks": risks, "causes": causes, "tracker": tracker,
        "confirmed": len(confirmed),
        "mostly_type_note": any(c["mostly_type"] for r in risks for c in r["cells"]),
        "biggest": [issues[i] for i in review.get("teaser") or [] if i in issues],
        "types": [{"type": t, "label": risk.TYPE_TEXT[t][0], "meaning": risk.TYPE_TEXT[t][1],
                   "severity": risk.TYPE_TEXT[t][2]} for t in risk.TYPE_ORDER if t in present],
        "summary": summary,
        "findings": [{"key": key, "label": label,
                      "issues": [issues[b["id"]] for b in confirmed if risk.outcome(b["type"]) == key]}
                     for key, label, _, _ in risk.OUTCOMES],
        "intermittent": [issues[b["id"]] for b in buckets if state[b["id"]].startswith("Intermittent")],
        "unverified": [issues[b["id"]] for b in buckets if state[b["id"]] == UNVERIFIED],
        "withheld": [issues[b["id"]] for b in buckets if issues[b["id"]]["withheld"]],
        "documented": [issues[b["id"]] for b in buckets if b.get("documented")],
        "expected": [issues[b["id"]] for b in buckets if issues[b["id"]]["expected"]],
        "inherited": [issues[b["id"]] for b in buckets if issues[b["id"]]["inherited"] or issues[b["id"]]["inherited_from"]],
        "not_counted": [{"label": "Knock-ons", "n": counts.get("drift", 0)},
                        {"label": "Noise", "n": counts.get("noise", 0)},
                        {"label": "Row order", "n": counts.get("order", 0)},
                        {"label": "Not claimed", "n": counts.get("postgres_executed", 0)},
                        {"label": "Didn't reproduce alone",
                         "n": sum(1 for s in state.values() if s == "Didn't reproduce alone")}],
        "scope": report.get("scope") or [], "pins": report.get("pins") or [],
        "review": {"shared": str((review.get("review") or {}).get("shared") or ""),
                   "where": str((review.get("review") or {}).get("where") or ""),
                   "where_label": where_label(str((review.get("review") or {}).get("where") or "")),
                   "until": str((review.get("review") or {}).get("until") or ""),
                   "corrected": bool(review.get("corrections"))},
        "discussion": str(review.get("discussion") or ""),
        "card": {"type": "Compatibility",
                 "title": f"{review['name']} {review['version']} against PostgreSQL {report['postgres_version']}",
                 "summary": str(review.get("held_up") or "")},
    }


# --- publish: write the public snapshot, and keep withheld findings out of it ---

SNAPSHOT = ("page.json", "findings.csv", "buckets.json")
REVIEW_KEYS = ("name", "version", "report_id", "status", "tested", "teaser", "buckets", "corrections",
               "held_up", "withheld", "inherited", "expected", "review", "discussion", "scope_note")
NOTE_KEYS = ("issue", "impact")
CSV_HEADER = ("rank", "id", "type", "outcome", "feature", "statements", "test_suite_statements",
              "confirmed", "issue", "inherited", "inherited_from")


def _load_review(path: Path, private: bool = False) -> dict:
    # BaseLoader reads every value as a string: an id such as 12e4567890
    # stays an id, and a date stays the text that was written.
    rv = yaml.load(path.read_text(), Loader=yaml.BaseLoader) or {}
    if not isinstance(rv, dict):
        raise SystemExit("review.yml must be a mapping of keys to values")
    unknown = sorted(set(rv) - set(REVIEW_KEYS))
    if unknown:  # a misspelled key, such as witheld, must fail, not be ignored
        raise SystemExit(f"review.yml can't set {', '.join(unknown)}")
    if not private and rv.get("status") != "published":
        raise SystemExit(f"review.yml status is {rv.get('status')!r}: only a published report goes public")
    note = rv.get("review") if isinstance(rv.get("review"), dict) else {}
    need = {"name": rv.get("name"), "version": rv.get("version"), "report_id": rv.get("report_id"),
            "tested": rv.get("tested")}
    if not private:  # a private report hasn't been shared or published yet
        need |= {"held_up": rv.get("held_up"), "review.shared": note.get("shared"),
                 "review.where": note.get("where"), "discussion": rv.get("discussion")}
    for key, v in need.items():
        if not str(v or "").strip():
            raise SystemExit(f"review.yml lacks {key}, which a published report needs")
    for key in ("name", "version"):  # each becomes part of the page's path
        if not re.fullmatch(r"[A-Za-z0-9._-]+", str(rv[key])):
            raise SystemExit(f"review.yml {key} {rv[key]!r} must be letters, digits, dots, dashes or underscores: it names the page")
    for key in ("withheld", "inherited", "expected", "buckets"):
        if rv.get(key) and not isinstance(rv[key], dict):
            raise SystemExit(f"review.yml {key} must map bucket ids to values")
    for bid, n in (rv.get("buckets") or {}).items():
        bad = sorted(set(n or {}) - set(NOTE_KEYS))
        if bad:
            raise SystemExit(f"review.yml bucket {bid} can't set {', '.join(bad)}")
    return rv


def _strings(v, out: list) -> None:
    if isinstance(v, str):
        out.append(v)
    elif isinstance(v, list):
        for x in v:
            _strings(x, out)
    elif isinstance(v, dict):
        for k, x in v.items():
            out.append(str(k))
            _strings(x, out)


def scan_leaks(files: dict, terms: list) -> None:
    """Refuse any file that holds a withheld bucket's text. JSON is decoded
    first, so escaping can't hide a term; keys count too."""
    terms = [t.strip() for t in terms if t and t.strip()]
    for name, text in files.items():
        texts = [text]
        if name.endswith(".json"):
            _strings(json.loads(text), texts)
        for s in texts:
            for t in terms:
                if t in s:
                    raise SystemExit(f"{name} would hold {t!r} from a withheld bucket")


def _parts(feature: str) -> list:
    return [p for p in (feature or "").split("|") if p]


def _strip_withheld(report: dict, buckets: list, confirm: dict, rv: dict) -> tuple:
    """(kept buckets, leak terms). Removes every trace of a withheld bucket
    from the report, the confirmations and the review."""
    withheld = rv.get("withheld") or {}
    kept = [b for b in buckets if b["id"] not in withheld]
    gone = [b for b in buckets if b["id"] in withheld]
    kept_features = {p for b in kept for f in [b["feature"], *b.get("features", [])] for p in _parts(f)}
    kept_sigs = {b["signature"] for b in kept}
    kept_locs = {loc for b in kept for loc in b["locations"]}
    leaks, hidden_features, triples, locs = [], set(), set(), set()
    for b in gone:
        note = (rv.get("buckets") or {}).get(b["id"]) or {}
        leaks += [b["id"], withheld[b["id"]], b["representative"].get("sql"), note.get("impact"), note.get("issue")]
        for f in [b["feature"], *b.get("features", [])]:
            for p in _parts(f):
                hidden_features.add(p)
                if p not in kept_features:
                    leaks.append(p)
        if b["signature"] not in kept_sigs:  # "rows differ" names nothing
            leaks.append(b["signature"])
        leaks += [loc for loc in b["locations"] if loc not in kept_locs]  # a file and line can hold several statements
        locs.update(b["locations"])
        triples.add((b["feature"], b["type"], b["signature"]))
    crashes = []
    for c in report.get("crashes") or []:
        if f"{c.get('file')}:{c.get('line')}" in locs:
            leaks += [c.get("sql"), c.get("reason")]
        else:
            crashes.append(c)
    report["crashes"] = crashes
    summary = report.get("summary") or {}
    if gone:
        # A line that could name a withheld bucket goes, even when a kept
        # bucket shares its feature: withholding wins. Counts stay.
        if "top_failing" in summary:
            summary["top_failing"] = [x for x in summary["top_failing"] if x.get("feature") not in hidden_features]
        unscored = summary.get("unscored") or {}
        if "largest" in unscored:
            unscored["largest"] = [x for x in unscored["largest"]
                                   if x.get("feature") not in hidden_features
                                   and (x.get("feature"), x.get("type"), x.get("signature")) not in triples]
    for bid in withheld:
        confirm.pop(bid, None)
        (rv.get("buckets") or {}).pop(bid, None)
        (rv.get("inherited") or {}).pop(bid, None)
        (rv.get("expected") or {}).pop(bid, None)
    rv["teaser"] = [t for t in rv.get("teaser") or [] if t not in withheld]
    rv["withheld_count"] = len(withheld)
    rv.pop("withheld", None)
    return kept, [x for x in leaks if x]


def _replace_dir(dst: Path, files: dict) -> None:
    """Write files to a new folder beside dst, then swap it in. Refuses to
    replace a folder holding anything but snapshot files."""
    if dst.exists():
        foreign = sorted(p.name for p in dst.iterdir() if p.name not in SNAPSHOT)
        if foreign:
            raise SystemExit(f"{dst} holds {', '.join(foreign)}, so it isn't a snapshot: not replacing it")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=dst.parent, prefix=f".{dst.name}-"))
    for name, text in files.items():
        (tmp / name).write_text(text)
    tmp.chmod(0o755)
    old = dst.with_name(dst.name + ".old")
    had = dst.exists()
    if had:
        dst.rename(old)
    try:
        tmp.rename(dst)
    except OSError:
        if had:
            old.rename(dst)  # put the old snapshot back
        for name in files:
            (tmp / name).unlink(missing_ok=True)
        tmp.rmdir()
        raise
    if had:
        for name in SNAPSHOT:  # the old snapshot: only its known files
            (old / name).unlink(missing_ok=True)
        old.rmdir()


def publish(src: Path, dst: Path, private: bool = False) -> None:
    """Write the public snapshot of the report in src to dst. private keeps
    withheld findings, marked, for the vendor's own copy, and needs neither
    publication nor review."""
    src, dst = Path(src), Path(dst)
    rv = _load_review(src / "review.yml", private)
    report = json.loads((src / "report.json").read_text())
    bfile = json.loads((src / "buckets.json").read_text())
    buckets = bfile["buckets"]
    cpath = src / "confirm.json"
    confirm = json.loads(cpath.read_text()) if cpath.exists() else {}
    ipath = src / "inherit.json"  # oracle inherit's verdicts, for a product with a base release
    inherit = json.loads(ipath.read_text()) if ipath.exists() else None
    ids = {b["id"] for b in buckets}
    named = [*(rv.get("withheld") or {}), *(rv.get("inherited") or {}), *(rv.get("expected") or {}),
             *(rv.get("buckets") or {}), *(rv.get("teaser") or [])]
    for bid in named:
        if bid not in ids:
            raise SystemExit(f"review.yml names bucket {bid}, which isn't in buckets.json")
    if private:
        kept, leaks = buckets, []
        rv["withheld_count"] = len(rv.get("withheld") or {})
    else:
        kept, leaks = _strip_withheld(report, buckets, confirm, rv)
    bfile["buckets"] = kept
    downloads = json.dumps(bfile, indent=1, sort_keys=True) + "\n"  # before build_page adds its columns
    page = build_page(report, kept, confirm, rv, inherit)
    rows = io.StringIO()
    w = csv.writer(rows, lineterminator="\n")
    w.writerow(CSV_HEADER)
    for b in sorted(kept, key=lambda b: b["rank"]):
        note = (rv.get("buckets") or {}).get(b["id"]) or {}
        w.writerow([b["rank"], b["id"], b["type"], _OUTCOME_LABEL[risk.outcome(b["type"])], b["feature"], b["members"],
                    b["app_members"], label_of(b, confirm)[0], note.get("issue") or "",
                    (rv.get("inherited") or {}).get(b["id"]) or "",
                    page_issue(page, b["id"]).get("inherited_from", "")])
    files = {"page.json": json.dumps(page, indent=1, sort_keys=True) + "\n", "findings.csv": rows.getvalue(),
             "buckets.json": downloads}
    if private:
        _write_in_place(dst, files)  # beside the PDFs rendered from it
        return
    scan_leaks(files, leaks)
    _replace_dir(dst, files)


def _write_in_place(dst: Path, files: dict) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        tmp = dst / f".{name}.tmp"
        tmp.write_text(text)
        tmp.replace(dst / name)


def page_issue(page: dict, bid: str) -> dict:
    """A bucket's issue in page.json, wherever the page lists it."""
    for i in [i for g in page["findings"] for i in g["issues"]] + page["intermittent"] + page.get("unverified", []):
        if i["anchor"] == bid:
            return i
    return {}


def main(argv) -> int:
    """oracle page SUBJECT REPORTS_DIR OUT_DIR: write a published report's
    public snapshot (page.json, findings.csv, buckets.json)."""
    private = "--private" in argv
    argv = [a for a in argv if a != "--private"]
    if len(argv) != 3:
        print("usage: oracle page SUBJECT REPORTS_DIR OUT_DIR [--private]", file=sys.stderr)
        return 2
    subject, src, dst = argv[0], Path(argv[1]), Path(argv[2])
    if private and not (dst.is_absolute() and Path(os.path.normpath(dst)).is_relative_to("/results")):
        raise SystemExit(f"--private writes only under /results, the results checkout: not {dst}")
    got = json.loads((src / "report.json").read_text()).get("subject")
    if got != subject:
        raise SystemExit(f"{src} holds the report for {got}, not {subject}")
    publish(src, dst, private)
    print(json.dumps({"subject": subject, "snapshot": str(dst), "private": private}))
    return 0
