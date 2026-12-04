"""`oracle page` — fold the ledger, review.yml and a report manifest into one
page.json. The site renders this and computes nothing.

    oracle page --report dbt-postgres --root <project> --results <dir> --out <site-dir>
"""
import argparse
import json
import os
from collections import Counter
from typing import Dict, List, Tuple

PAGE_VERSION = "journeys-1"

# Worst-first severity of a per-run bucket.
_RANK = {"passed": 0, "wrong result": 1, "stopped": 2}


def _bucket(ending: str) -> str:
    if ending.startswith("stopped"):
        return "stopped"
    if ending == "completed with wrong results":
        return "wrong result"
    return "passed"


_TONE = {"passed": "pass", "wrong result": "warn", "stopped": "fail"}


def _label(aggregate, dist, total) -> str:
    if aggregate == "passed":
        return "completed"
    return f"{aggregate} {dist[aggregate]}/{total}"


def _cell_view(cell) -> dict:
    dist = Counter(_bucket(r.ending) for r in cell.runs)
    aggregate = max(dist, key=lambda b: _RANK[b]) if dist else None
    crashes = [r.crash_count for r in cell.runs if r.crash_count]
    return {
        "journey": cell.journey,
        "subject": cell.subject,
        "aggregate": aggregate,
        "label": _label(aggregate, dist, len(cell.runs)) if aggregate else "not run",
        "tone": _TONE.get(aggregate, "exempt"),
        "distribution": dict(dist),
        "total_runs": len(cell.runs),
        "crash_counts": crashes,
        "runs": [
            {
                "ending": r.ending,
                "crash_count": r.crash_count,
                "step_outcomes": r.step_outcomes,
                "evidence": r.evidence,
            }
            for r in cell.runs
        ],
    }


def _step_view(phase_id, st) -> dict:
    return {
        "phase": phase_id,
        "cmd": " ".join(st.cmd),
        "does": st.does,
        "quote": st.quote,
        "source": st.source,
        "read": st.read,
        "answer_key": st.answer_key,
    }


def _journey_view(j, invalid) -> dict:
    return {
        "id": j.id,
        "name": j.name,
        "why": j.why,
        "source": j.source,
        "invalid": j.id in invalid,
        "phases": [
            {"id": ph.id, "steps": [_step_view(ph.id, st) for st in ph.steps]}
            for ph in j.phases
        ],
        # The walkthrough table: every step in order, each naming its phase.
        "steps": [_step_view(ph.id, st) for ph in j.phases for st in ph.steps],
    }


def _broke(aggregate) -> bool:
    return aggregate in ("stopped", "wrong result")


def build_page(report, journeys, subjects: Dict, cells: Dict[Tuple[str, str], object], review: dict) -> dict:
    review = review or {}
    exemptions = {(e["journey"], e["subject"]): e["reason"] for e in review.get("exemptions", [])}

    # Which journeys are invalid: the answer key ran them and did not complete.
    # A journey not yet run on the answer key is "not run", never invalid.
    answer_key = report.answer_key
    invalid = set()
    for j in journeys:
        key_cell = cells.get((j.id, answer_key))
        if key_cell and _cell_view(key_cell)["aggregate"] != "passed":
            invalid.add(j.id)

    matrix = []
    for j in journeys:
        for sid in report.subjects:
            key = (j.id, sid)
            if key in cells:
                matrix.append(_cell_view(cells[key]))
            else:
                matrix.append({
                    "journey": j.id,
                    "subject": sid,
                    "aggregate": None,
                    "label": "not run",
                    "tone": "exempt",
                    "distribution": {},
                    "exempt_reason": exemptions.get(key, "not run"),
                })

    by_cell = {(c["journey"], c["subject"]): c for c in matrix}

    # Findings: only for valid journeys, from the hand-written review mapping.
    findings = []
    for f in review.get("findings", []):
        if f["journey"] in invalid:
            continue
        c = by_cell.get((f["journey"], f["subject"]), {})
        findings.append({
            "journey": f["journey"],
            "subject": f["subject"],
            "issue": f.get("issue"),
            "note": f.get("note"),
            "aggregate": c.get("aggregate"),
            "crash_counts": c.get("crash_counts", []),
        })

    by_subject = {}
    lines = []
    for sid in report.subjects:
        broke = sum(
            1 for j in journeys
            if j.id not in invalid and _broke(by_cell[(j.id, sid)].get("aggregate"))
        )
        by_subject[sid] = {"broke": broke}
        if broke:
            lines.append(f"{broke} of {len(journeys)} journeys break on {subjects[sid].label}.")

    rows = [
        {
            "id": j.id,
            "name": j.name,
            "invalid": j.id in invalid,
            "cells": [by_cell[(j.id, sid)] for sid in report.subjects],
        }
        for j in journeys
    ]

    return {
        "page_version": PAGE_VERSION,
        "report_id": report.id,
        "title": report.title,
        "answer_key": answer_key,
        "method": review.get("method"),
        "review": review.get("narrative"),
        "subjects": [{"id": sid, "label": subjects[sid].label} for sid in report.subjects],
        "journeys": [_journey_view(j, invalid) for j in journeys],
        "matrix": matrix,
        "rows": rows,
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
    args = ap.parse_args(argv)
    report, journeys, subjects, cells, review = _load_inputs(args.root, args.results, args.report)
    page = build_page(report, journeys, subjects, cells, review)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "page.json"), "w") as fh:
        json.dump(page, fh, indent=2, sort_keys=True)
    return 0
