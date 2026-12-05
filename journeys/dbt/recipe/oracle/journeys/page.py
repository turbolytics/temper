"""`oracle page` — fold the ledger, review.yml and a report manifest into one
page.json. The site renders this and computes nothing.

    oracle page --report dbt-postgres --root <project> --results <dir> --out <site-dir>
"""
import argparse
import json
import os
import re
from collections import Counter
from typing import Dict, List, Tuple

from journeys.runner_io import crash_signal_definition, failed_nodes, seeded_tables, stop_errors

PAGE_VERSION = "journeys-1"

# Worst-first severity of a per-run bucket.
_RANK = {"passed": 0, "wrong result": 1, "stopped": 2}


def _differs(run, comparable):
    """The comparable models this run's output does not match the reference on."""
    return [m for m in comparable if not run.outputs.get(m, {}).get("equal", False)]


def _bucket(run, comparable) -> str:
    if run.ending.startswith("stopped"):
        return "stopped"
    if run.ending == "completed with wrong results" or _differs(run, comparable):
        return "wrong result"
    return "passed"


_TONE = {"passed": "pass", "wrong result": "warn", "stopped": "fail"}


def control_models(cell):
    """(comparable, not comparable) models, from the answer key's own runs.

    Each answer-key run is compared with a separate reference build, so a model
    that ever differs there changes between builds of the same database: it is
    the negative control's noise and is not compared on any subject.
    """
    if cell is None:
        return [], []
    done = [r for r in cell.runs if r.ending.startswith("completed") and r.outputs]
    models = set().union(*[set(r.outputs) for r in done]) if done else set()
    unstable = {m for m in models if any(not r.outputs.get(m, {}).get("equal", False) for r in done)}
    return sorted(models - unstable), sorted(unstable)


_TYPE_FLAG = re.compile(r"^[^:]+: (.+) vs (.+)$")


def _type_changes(type_flags) -> List[str]:
    """Each distinct column type change, "answer-key type → this column's type",
    in model order: ["int → bigint"] for flags like "id: bigint vs int"."""
    out = []
    for _, flags in sorted(type_flags.items()):
        for f in flags:
            m = _TYPE_FLAG.match(f)
            change = f"{m.group(2)} → {m.group(1)}" if m else f
            if change not in out:
                out.append(change)
    return out


def _names(models) -> str:
    return ", ".join(sorted(m.split(".", 1)[-1] for m in models))


def _tables(models) -> str:
    return f"{_n(len(models), 'table')}: {_names(models)}"


def _type_sentence(c) -> str:
    """Which type change, and in which tables, seed tables first when the logs
    say which tables dbt seeded: a change there is in the data dbt loads."""
    changes = c.get("type_changes") or []
    what = (f"Columns change from {changes[0].replace(' → ', ' to ')}" if len(changes) == 1
            else f"Column types differ ({', '.join(changes)})")
    flagged = sorted(c["type_flags"])
    seeds = set(c.get("seeds") or [])
    in_seeds = [m for m in flagged if m in seeds]
    if not in_seeds:
        return f"{what} in {_tables(flagged)}"
    others = [m for m in flagged if m not in seeds]
    text = f"{what} in {len(in_seeds)} of {_n(len(seeds), 'seed table')} ({_names(in_seeds)})"
    if others:
        text += f" and in {len(others)} other {'table' if len(others) == 1 else 'tables'} ({_names(others)})"
    return text


def _cell_view(cell, comparable=(), is_control=False) -> dict:
    comparable = list(comparable)
    buckets = [_bucket(r, comparable) for r in cell.runs]
    dist = Counter(buckets)
    aggregate = max(dist, key=lambda b: _RANK[b]) if dist else None
    total = len(cell.runs)
    differences, type_flags = {}, {}
    for r in cell.runs:
        if r.ending.startswith("completed"):
            for m in _differs(r, comparable):
                differences.setdefault(m, r.outputs.get(m, {}).get("difference") or "not compared")
            # Values decide; a column type that differs from the answer key's is
            # flagged and named, never counted as a different output on its own.
            for m in comparable:
                flags = r.outputs.get(m, {}).get("types") or []
                if flags:
                    type_flags.setdefault(m, flags)
    changes = _type_changes(type_flags)
    seeds = sorted(set().union(*[set((r.evidence or {}).get("seeds") or []) for r in cell.runs]))
    failed = []
    for r in cell.runs:
        for f in (r.evidence or {}).get("failed") or []:
            if f not in failed:
                failed.append(f)
    # label: the full sentence (notes, tooltips, findings); headline + sub: the
    # cell's face, a short headline over one short line.
    if aggregate is None:
        label, headline, sub = "not run", "not run", ""
    elif aggregate == "stopped":
        k = dist["stopped"]
        label, headline, sub = f"stopped {k}/{total}", "stopped", _keep(f"{k} of {total} runs")
    elif aggregate == "wrong result" and differences:
        k = dist["wrong result"]
        label = f"completed · {len(differences)} of {len(comparable)} models differ"
        headline, sub = "differs", _keep(f"{len(differences)} of {len(comparable)} models")
        if k < total:
            label += f" ({k}/{total} runs)"
            sub += " " + _keep(f"({k} of {total} runs)")
    elif aggregate == "wrong result":
        k = dist["wrong result"]
        label, headline, sub = f"wrong result {k}/{total}", "wrong result", _keep(f"{k} of {total} runs")
    elif is_control:
        label = f"control · {_n(len(comparable), 'model')}" if comparable else "control"
        headline, sub = "control", _keep(_n(len(comparable), "model")) if comparable else ""
    elif type_flags:
        what = changes[0] if len(changes) == 1 else "types differ"
        label = f"completed · same values · {what} ({len(type_flags)} of {len(comparable)})"
        headline, sub = "same values", _keep(what) + " " + _keep(f"({len(type_flags)} of {len(comparable)})")
    else:
        label = "completed · same output" if comparable else "completed"
        headline, sub = ("same output", "") if comparable else ("completed", "")
    tone = _TONE.get(aggregate, "exempt")
    if aggregate == "passed" and type_flags and not is_control:
        tone = "flag"
    crashes = [r.crash_count for r in cell.runs if r.crash_count]
    errors = _error_counts(cell.runs, total)
    detail = "; ".join(f"{m}: {d}" for m, d in sorted(differences.items()))
    if errors:
        detail = "; ".join(x for x in (detail, "errors: " + "; ".join(errors)) if x)
    if type_flags:
        detail = "; ".join(x for x in (detail, "types differ: " + "; ".join(
            f"{m} ({', '.join(f)})" for m, f in sorted(type_flags.items()))) if x)
    return {
        "journey": cell.journey,
        "subject": cell.subject,
        "aggregate": aggregate,
        "label": label,
        "headline": headline,
        "sub": sub,
        "tone": tone,
        "distribution": dict(dist),
        "total_runs": total,
        "crash_counts": crashes,
        "errors": errors,
        "models_compared": len(comparable),
        "models_differ": sorted(differences),
        "differences": differences,
        "type_flags": type_flags,
        "type_changes": changes,
        "seeds": seeds,
        "failed": failed,
        "detail": detail,
        "runs": [
            {
                "ending": r.ending,
                "crash_count": r.crash_count,
                "step_outcomes": r.step_outcomes,
                # step keys are ints from read_ledger, "errors" is a string: JSON keys are strings
                "evidence": {str(k): v for k, v in (r.evidence or {}).items()},
                "outputs": r.outputs,
            }
            for r in cell.runs
        ],
    }


def _error_counts(runs, total) -> List[str]:
    """Each distinct stop error with how many runs printed it, most frequent first."""
    seen = Counter()
    order = []
    for r in runs:
        for e in (r.evidence or {}).get("errors") or []:
            if e not in seen:
                order.append(e)
            seen[e] += 1
    ranked = sorted(order, key=lambda e: (-seen[e], order.index(e)))
    return [f"{e} ({seen[e]} of {total} runs)" for e in ranked]


def _issue_label(url):
    """'yugabyte-db#27037' for a GitHub issue URL; the URL itself otherwise."""
    m = re.match(r"https://github\.com/[^/]+/([^/]+)/(?:issues|pull)/(\d+)", url or "")
    return f"{m.group(1)}#{m.group(2)}" if m else url


def attach_stop_errors(results: str, cells) -> None:
    """Read each stopped run's errors from the dbt log of the step it stopped at."""
    for cell in cells.values():
        for r in cell.runs:
            if not r.ending.startswith("stopped at step "):
                continue
            n = int(r.ending.rsplit(" ", 1)[-1])
            ev = r.evidence or {}  # read_ledger keys steps by int
            log = (ev.get(n - 1) or ev.get(str(n - 1)) or {}).get("log")
            path = os.path.join(results, "logs", log) if log else None
            if path and os.path.exists(path):
                with open(path) as fh:
                    text = fh.read()
                r.evidence["errors"] = stop_errors(text)
                r.evidence["failed"] = failed_nodes(text)


def attach_seeds(results: str, cells) -> None:
    """Record which tables each run seeded, read from its step logs (dbt seed,
    dbt build), so a type change can be traced to the data dbt loads."""
    for cell in cells.values():
        for r in cell.runs:
            seeds = set()
            for ev in list((r.evidence or {}).values()):
                log = ev.get("log") if isinstance(ev, dict) else None
                path = os.path.join(results, "logs", log) if log else None
                if path and os.path.exists(path):
                    with open(path) as fh:
                        seeds.update(seeded_tables(fh.read()))
            if seeds:
                r.evidence["seeds"] = sorted(seeds)


def _short_version(v: str) -> str:
    """'Redshift 1.0.567997' from Redshift's long version(); 'PostgreSQL 17.12' from
    PostgreSQL's; anything else up to its first ' on ' or ','."""
    m = re.search(r"Redshift [0-9.]+", v)
    if m:
        return m.group(0)
    return re.split(r" on |,", v, maxsplit=1)[0].strip()


def _tested(report, cells, label_of) -> List[str]:
    found = []
    for sid in report.subjects:
        v = next((c.server_version for (j, s), c in cells.items() if s == sid and getattr(c, "server_version", None)), None)
        if v:
            found.append((sid, _short_version(v)))
    versions = {v for _, v in found}
    if len(found) > 1 and len(found) == len(report.subjects) and len(versions) == 1:
        return [f"{versions.pop()} (every column)"]
    return [f"{label_of(sid)}: {v}" for sid, v in found]


def _keep(phrase: str) -> str:
    """Hold a phrase together (no-break spaces), so a narrow cell wraps only between phrases."""
    return phrase.replace(" ", "\u00a0")


def _n(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _step_view(phase_id, st, answer_label, label_of=lambda s: s) -> dict:
    compared = None
    if st.answer_key and answer_label:
        compared = f"Compared with {answer_label}: {', '.join(st.answer_key)}."
    return {
        "phase": phase_id,
        "cmd": " ".join(st.cmd),
        "does": st.does,
        "compared": compared,
        "quote": st.quote,
        "source": st.source,
        "read": st.read,
        "answer_key": st.answer_key,
        "only": f"Only on {', '.join(label_of(s) for s in st.only)}." if st.only else None,
    }


def _outputs_line(answer_label, comparable, unstable):
    if not answer_label or not (comparable or unstable):
        return None
    text = f"Outputs compared with {answer_label}: {_n(len(comparable), 'model')}."
    if unstable:
        one = len(unstable) == 1
        text += (f" {len(unstable)} {'changes' if one else 'change'} between {answer_label} runs"
                 f" and {'is' if one else 'are'} not compared: {', '.join(unstable)}.")
    return text


def _journey_view(j, invalid, answer_label, control=((), ()), label_of=lambda s: s) -> dict:
    return {
        "id": j.id,
        "name": j.name,
        "why": j.why,
        "outputs": _outputs_line(answer_label, list(control[0]), list(control[1])),
        "source": j.source,
        "invalid": j.id in invalid,
        "phases": [
            {"id": ph.id, "steps": [_step_view(ph.id, st, answer_label, label_of) for st in ph.steps]}
            for ph in j.phases
        ],
        # The walkthrough table: every step in order, each naming its phase.
        "steps": [_step_view(ph.id, st, answer_label, label_of) for ph in j.phases for st in ph.steps],
    }


def _stopped_at(journey, cell):
    """The command of the step where most stopped runs stopped, or None."""
    steps = [st for ph in journey.phases for st in ph.steps]
    at = Counter(
        int(r.ending.rsplit(" ", 1)[-1])
        for r in cell.runs
        if r.ending.startswith("stopped at step ")
    )
    if not at:
        return None
    n = at.most_common(1)[0][0]
    return " ".join(steps[n - 1].cmd) if 0 < n <= len(steps) else None


def _lead(journeys, report, cells, answer_label) -> str:
    text = f"{_n(len(journeys), 'journey')} on {_n(len(report.subjects), getattr(report, 'subject_noun', 'database'))}"
    runs = sorted({len(c.runs) for c in cells.values()})
    if len(runs) == 1:
        text += f", {_n(runs[0], 'run')} each on fresh state"
    elif runs:
        text += f", {runs[0]} to {_n(runs[-1], 'run')} each on fresh state"
    text += "."
    if answer_label:
        return text + f" {answer_label} is the answer key."
    return text + " No row-level answer key: a step passes when it completes."


_EXPECT_NOTE = {"stopped": "expected to stop", "wrong result": "expected to differ", "passed": "expected to complete"}


def _subject_view(sid, subjects, label_of) -> dict:
    view = {"id": sid, "label": label_of(sid)}
    exp = getattr(subjects.get(sid), "expect", None) or {}
    if exp.get("outcome") in _EXPECT_NOTE:
        view["note"] = _EXPECT_NOTE[exp["outcome"]]
    return view


def _broke(aggregate) -> bool:
    return aggregate in ("stopped", "wrong result")


def _ref_failed(cell) -> bool:
    return cell is not None and bool(cell.reference_ending) and not cell.reference_ending.startswith("completed")


def _join(*parts) -> str:
    return "; ".join(p for p in parts if p)


def build_page(report, journeys, subjects: Dict, cells: Dict[Tuple[str, str], object], review: dict,
               method: str = None) -> dict:
    review = review or {}
    answer_key = report.answer_key
    answer_label = subjects[answer_key].label if answer_key in subjects else None
    by_journey = {j.id: j for j in journeys}
    label_of = lambda sid: subjects[sid].label if sid in subjects else sid
    exemptions = {(e["journey"], e["subject"]): e["reason"] for e in review.get("exemptions", [])}

    # A journey is invalid when the answer key ran it and did not complete, or
    # when the answer key's own reference build did not complete (there is then
    # nothing trustworthy to compare with). Not yet run is never invalid.
    control = {j.id: control_models(cells.get((j.id, answer_key))) for j in journeys}
    invalid = {}
    for j in journeys:
        key_cell = cells.get((j.id, answer_key))
        if key_cell is None:
            continue
        if _ref_failed(key_cell):
            invalid[j.id] = f"the answer key's reference build {key_cell.reference_ending}"
        elif _cell_view(key_cell, control[j.id][0], True)["aggregate"] != "passed":
            invalid[j.id] = "did not complete on the answer key"

    matrix, missing = [], []
    for j in journeys:
        for sid in report.subjects:
            key = (j.id, sid)
            if key in cells:
                c = cells[key]
                ref_failed = sid != answer_key and _ref_failed(c)
                view = _cell_view(c, [] if ref_failed else control[j.id][0], sid == answer_key)
                if view["aggregate"] == "stopped":
                    crashes = view["crash_counts"]
                    view["detail"] = _join(
                        f"stopped at {_stopped_at(j, c)} in {view['distribution']['stopped']} of {view['total_runs']} runs"
                        + (f" (crash signals per run: {', '.join(map(str, crashes))})" if crashes else ""),
                        view["detail"])
                if ref_failed:
                    if view["aggregate"] == "passed":
                        view["label"], view["tone"] = "completed · not compared", "exempt"
                        view["headline"], view["sub"] = "completed", "not compared"
                    view["detail"] = _join(view["detail"], f"not compared: the reference build {c.reference_ending}")
            elif key in exemptions:
                view = {"journey": j.id, "subject": sid, "aggregate": None, "label": "not run",
                        "headline": "not run", "sub": "", "tone": "exempt", "distribution": {}, "exempt_reason": exemptions[key],
                        "detail": exemptions[key]}
            else:
                missing.append({"journey": j.id, "subject": sid})
                view = {"journey": j.id, "subject": sid, "aggregate": None, "label": "no result",
                        "headline": "no result", "sub": "", "tone": "missing", "distribution": {}, "detail": "no result recorded for this cell"}
            exp = getattr(subjects.get(sid), "expect", None) or {}
            if exp and sid != answer_key and view.get("aggregate") == exp.get("outcome"):
                view["tone"], view["expected"] = "expected", exp.get("why") or ""
            if j.id in invalid:
                view["tone"] = "exempt"  # an invalid journey is never a product finding
            matrix.append(view)

    by_cell = {(c["journey"], c["subject"]): c for c in matrix}

    # Every cell that is not a plain pass explains itself, as visible text.
    notes = [f"{by_journey[jid].name}: invalid, {why}." for jid, why in invalid.items()]
    for c in matrix:
        if c.get("detail"):
            notes.append(f"{label_of(c['subject'])} · {by_journey[c['journey']].name}: {c['detail']}.")

    # The high-level summary: one row per cell that is not a plain pass, naming
    # the source (answer key), the target and a one-line synopsis. The detail
    # behind each row stays in the cell's detail and in page.json.
    issue_of = {(f["journey"], f["subject"]): f.get("issue") for f in review.get("findings", [])}
    synopsis = [{"source": answer_label or "none", "target": answer_label or "none",
                 "journey": by_journey[jid].name, "text": f"Invalid: {why}",
                 "errors": [], "issue": None, "issue_label": None} for jid, why in invalid.items()]
    for c in matrix:
        jid, sid = c["journey"], c["subject"]
        if jid in invalid:
            continue
        key, text = (jid, sid), None
        if c["aggregate"] is None:
            text = f"Not run: {c['exempt_reason']}" if c.get("exempt_reason") else "No result"
        elif c["aggregate"] == "stopped":
            text = (f"Stopped at {_stopped_at(by_journey[jid], cells[key])} in "
                    f"{c['distribution']['stopped']} of {c['total_runs']} runs")
            if c.get("crash_counts"):
                text += f", crash signals in {len(c['crash_counts'])} of {c['total_runs']} runs"
            if c.get("tone") == "expected":
                text += f", as expected: {c['expected']}" if c.get("expected") else ", as expected"
            if c.get("failed"):
                what = ", ".join(c["failed"])
                text += (f". The {_n(len(c['seeds']), 'seed table')} loaded, then {what} failed" if c.get("seeds")
                         else f". {what[0].upper() + what[1:]} failed")
        elif c["aggregate"] == "wrong result":
            text = f"Output differs in {_tables(c['differences'])}" if c.get("differences") else \
                "Wrong result at a compared step"
        elif c.get("tone") == "flag":
            text = "Same values. " + _type_sentence(c)
        elif c.get("headline") == "completed" and c.get("sub") == "not compared":
            text = f"Not compared: the reference build {cells[key].reference_ending}"
        if text:
            issue = issue_of.get(key)
            synopsis.append({"source": answer_label or "none", "target": label_of(sid),
                             "journey": by_journey[jid].name, "text": text,
                             "errors": c.get("errors", []),
                             "issue": issue, "issue_label": _issue_label(issue) if issue else None})

    # Findings: review.yml says only which cell maps to which issue. Everything
    # the page says about a finding is generated from the results; free text in
    # review.yml never reaches the page.
    findings = []
    for f in review.get("findings", []):
        if f["journey"] in invalid or f["journey"] not in by_journey:
            continue
        key = (f["journey"], f["subject"])
        c = by_cell.get(key, {})
        if not _broke(c.get("aggregate")):
            continue  # the results decide: a cell that did not break shows no issue
        findings.append({
            "journey": f["journey"],
            "subject": f["subject"],
            "journey_name": by_journey[f["journey"]].name,
            "subject_label": label_of(f["subject"]),
            "issue": f.get("issue"),
            "aggregate": c.get("aggregate"),
            "label": c.get("label"),
            "crash_counts": c.get("crash_counts", []),
            "stopped_at": _stopped_at(by_journey[f["journey"]], cells[key]) if key in cells else None,
        })

    by_subject = {}
    lines = []
    for sid in report.subjects:
        broke = sum(
            1 for j in journeys
            if j.id not in invalid and _broke(by_cell[(j.id, sid)].get("aggregate"))
        )
        by_subject[sid] = {"broke": broke}
        J = len(journeys)
        journeys_word = "journey" if J == 1 else "journeys"
        cells_of = [(j, by_cell[(j.id, sid)]) for j in journeys if j.id not in invalid]
        flagged = [c for _, c in cells_of if c.get("tone") == "flag"]
        if flagged:
            n = len(flagged)
            verb = "returns" if n == 1 else "return"
            changes = sorted({ch for c in flagged for ch in c.get("type_changes") or []})
            if len(changes) == 1:
                lines.append(f"{n} of {J} {journeys_word} {verb} the same values on {label_of(sid)}, "
                             f"but columns change from {changes[0].replace(' → ', ' to ')}.")
            else:
                lines.append(f"{n} of {J} {journeys_word} {verb} different column types on "
                             f"{label_of(sid)}, with the same values.")
        # A stop and a different output are different claims; never lump them as "break".
        for agg, verb_one, verb_many in (("stopped", "stops", "stop"),
                                         ("wrong result", "gives different output", "give different output")):
            hit = [(j, c) for j, c in cells_of if c.get("aggregate") == agg]
            expected = [j for j, c in hit if c.get("tone") == "expected"]
            other = [j for j, c in hit if c.get("tone") != "expected"]
            if expected:
                n = len(expected)
                why = subjects[sid].expect.get("why")
                lines.append(f"{n} of {J} {journeys_word} {verb_one if n == 1 else verb_many} on {label_of(sid)}, "
                             f"as expected{': ' + why if why else ''}.")
            if other:
                n = len(other)
                text = f"{n} of {J} {journeys_word} {verb_one if n == 1 else verb_many} on {label_of(sid)}"
                if n < J:
                    text += ": " + ", ".join(j.name for j in other)
                lines.append(text + ".")

    rows = [
        {
            "id": j.id,
            "name": j.name,
            "invalid": j.id in invalid,
            "cells": [by_cell[(j.id, sid)] for sid in report.subjects],
        }
        for j in journeys
    ]

    lead = _lead(journeys, report, cells, answer_label)
    return {
        "page_version": PAGE_VERSION,
        "report_id": report.id,
        "title": report.title,
        "answer_key": answer_key,
        "answer_key_label": answer_label,
        "method": method,
        "lead": lead,
        # The Case Studies card, generated like everything else on the page.
        "card": {"type": "Onboarding journeys", "title": report.title, "summary": " ".join([lead] + lines)},
        "subjects": [_subject_view(sid, subjects, label_of) for sid in report.subjects],
        "journeys": [_journey_view(j, invalid, answer_label, control[j.id], label_of) for j in journeys],
        "matrix": matrix,
        "rows": rows,
        "notes": notes,
        "synopsis": synopsis,
        # The Issue column shows only when a row links one.
        "synopsis_has_issues": any(r["issue"] for r in synopsis),
        # The exact server version each column ran on, as its server reports it.
        "tested": _tested(report, cells, label_of),
        # One generated line defining "crash signals", shown only when a cell has them.
        "crash_note": crash_signal_definition() if any(c.get("crash_counts") for c in matrix) else "",
        "missing": missing,
        "findings": findings,
        "summary": {"journeys_total": len(journeys), "by_subject": by_subject, "lines": lines},
    }


def _load_inputs(root: str, results: str, report_id: str):
    import yaml

    from journeys.load import load_journey
    from journeys.reports import load_report
    from journeys.run import read_ledger
    from journeys.subjects import load_subject

    report = load_report(os.path.join(root, "reports", report_id + ".yml"))
    subjects = {sid: load_subject(os.path.join(root, "subjects", sid + ".yml")) for sid in report.subjects}
    jdir = os.path.join(root, "journeys")
    ids = report.journeys or [f[:-4] for f in sorted(os.listdir(jdir)) if f.endswith(".yml")]
    journeys = [load_journey(os.path.join(jdir, jid + ".yml")) for jid in ids]
    cells = {}
    for j in journeys:
        for sid in report.subjects:
            path = os.path.join(results, "ledger", f"{j.id}.{sid}", "runs.jsonl")
            if os.path.exists(path):
                cells[(j.id, sid)] = read_ledger(path)
    attach_stop_errors(results, cells)
    attach_seeds(results, cells)
    review_path = os.path.join(results, "review.yml")
    review = {}
    if os.path.exists(review_path):
        with open(review_path) as fh:
            review = yaml.safe_load(fh) or {}
    return report, journeys, subjects, cells, review


def main(argv) -> int:
    ap = argparse.ArgumentParser(prog="oracle page")
    ap.add_argument("--report", required=True)
    ap.add_argument("--root", default=os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
    ap.add_argument("--results", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--partial", action="store_true",
                    help="allow cells with no result (a preview while runs are still going)")
    args = ap.parse_args(argv)
    report, journeys, subjects, cells, review = _load_inputs(args.root, args.results, args.report)
    method = None
    method_path = os.path.join(args.root, "METHOD")
    if os.path.exists(method_path):
        with open(method_path) as fh:
            method = fh.read().strip()
    page = build_page(report, journeys, subjects, cells, review, method=method)
    if page["missing"] and not args.partial:
        import sys

        cells_txt = ", ".join(f"{m['journey']} x {m['subject']}" for m in page["missing"])
        print(f"oracle page: no result for {cells_txt}; rerun them, declare an exemption, "
              f"or pass --partial for a preview", file=sys.stderr)
        return 1
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "page.json"), "w") as fh:
        json.dump(page, fh, indent=2, sort_keys=True)
    return 0
