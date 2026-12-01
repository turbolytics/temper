"""Everything a product's public report page shows, computed here.

The site renders page.json and computes nothing: every count, label, split,
order and filter is decided in this module.
"""
from compat import risk

PAGE_VERSION = 1
CONFIRM_RUNS = 10  # rounds on fresh servers a confirmation takes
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


def _issue(b: dict, subject: str, names: dict, label: str, review: dict) -> dict:
    note = (review.get("buckets") or {}).get(b["id"]) or {}
    rep = b["representative"]
    return {
        "anchor": b["id"], "rank": b["rank"], "type": b["type"], "type_label": risk.TYPE_TEXT[b["type"]][0],
        "outcome": risk.outcome(b["type"]), "outcome_label": _OUTCOME_LABEL[risk.outcome(b["type"])],
        "feature": b["feature"], "statements": b["members"], "suite_statements": b["app_members"],
        "columns": [names[c] for c in names if b["columns"].get(c)],
        "sql": rep.get("sql") or "", "postgres": rep.get("postgres") or "", "product": rep.get("product") or "",
        "confirmation": label, "repro": f"oracle confirm {subject} --bucket {b['id']}",
        "issue": note.get("issue") or "", "inherited": (review.get("inherited") or {}).get(b["id"]) or "",
        "impact": note.get("impact") or "",
    }


def build_page(report: dict, buckets: list, confirm: dict, review: dict) -> dict:
    """The page.json for a report. `review` is validated and `buckets` hold
    no withheld bucket: publish does both before calling this."""
    subject, apps = report["subject"], report["apps"]
    app_ids = [a["id"] for a in apps]
    names = {a["id"]: a["name"] for a in apps} | {risk.OTHER: risk.OTHER}
    buckets = sorted(buckets, key=lambda b: b["rank"])
    issues, confirmed_ids, state = {}, set(), {}
    for b in buckets:
        b["columns"] = risk.columns(b["locations"], app_ids)
        label, ok = confirmation(confirm.get(b["id"]))
        issues[b["id"]] = _issue(b, subject, names, label, review)
        state[b["id"]] = label
        if ok:
            confirmed_ids.add(b["id"])
    confirmed = [b for b in buckets if b["id"] in confirmed_ids]
    present = {b["type"] for b in confirmed}
    counts = report.get("counts") or {}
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
        "risks": risk.rollup(confirmed, apps),
        "biggest": [issues[i] for i in review.get("teaser") or [] if i in issues],
        "types": [{"type": t, "label": risk.TYPE_TEXT[t][0], "meaning": risk.TYPE_TEXT[t][1],
                   "severity": risk.TYPE_TEXT[t][2]} for t in risk.TYPE_ORDER if t in present],
        "summary": report.get("summary") or {},
        "findings": [{"key": key, "label": label,
                      "issues": [issues[b["id"]] for b in confirmed if risk.outcome(b["type"]) == key]}
                     for key, label, _, _ in risk.OUTCOMES],
        "intermittent": [issues[b["id"]] for b in buckets if state[b["id"]].startswith("Intermittent")],
        "documented": [issues[b["id"]] for b in buckets if b.get("documented")],
        "inherited": [issues[b["id"]] for b in buckets if issues[b["id"]]["inherited"]],
        "not_counted": [{"label": "Knock-ons", "n": counts.get("drift", 0)},
                        {"label": "Noise", "n": counts.get("noise", 0)},
                        {"label": "Row order", "n": counts.get("order", 0)},
                        {"label": "Not claimed", "n": counts.get("postgres_executed", 0)},
                        {"label": "Didn't reproduce alone",
                         "n": sum(1 for s in state.values() if s == "Didn't reproduce alone")}],
        "scope": report.get("scope") or [], "pins": report.get("pins") or [],
        "review": {"shared": str((review.get("review") or {}).get("shared") or ""),
                   "where": str((review.get("review") or {}).get("where") or ""),
                   "corrected": bool(review.get("corrections"))},
        "discussion": str(review.get("discussion") or ""),
        "card": {"type": "Compatibility",
                 "title": f"{review['name']} {review['version']} against PostgreSQL {report['postgres_version']}",
                 "summary": str(review.get("held_up") or "")},
    }
