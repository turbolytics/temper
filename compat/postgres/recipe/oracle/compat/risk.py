"""Issues rolled up by customer outcome and by where they show up.

The outcome follows from a bucket's type alone, and the column from where
its statements came from (a test application, or other test SQL), so every
number here is computed. Nothing here runs SQL or reads a database.
"""
# key, label, meaning, the bucket types it holds
OUTCOMES = (("data", "Wrong or lost data", "Results are wrong with no error", ("silent",)),
            ("outage", "Outages", "The server process stops", ("crash",)),
            ("blocker", "Migration blockers", "Existing SQL won't run", ("refused",)),
            ("app", "App errors", "Error handling and drivers break", ("wrong_error", "type")))
OTHER = "Other test SQL"
# The data page's buckets, in the order it shows them: plain words for a
# founder or a product lead, the same on every report. key: (label, meaning, tone)
PLAIN = {"data": ("Wrong data, silently", "The query succeeds and returns different values.", "bad"),
         "app": ("Errors your app sees", "A different error, or the same values in a different type.", "warn"),
         "blocker": ("SQL that won't run", "The product refuses the statement.", "warn"),
         "outage": ("Outages", "The server stops.", "bad")}
GROUP_LABEL = {"sql.function": "Functions", "sql.syntax": "Syntax", "sql.operator": "Operators", "sql.type": "Types",
               "sql.command": "Commands"}
# What each bucket type means for a customer, and how severe it is: fixed
# copy, the same in every report.
TYPE_TEXT = {
    "crash": ("Crash", "The server process stops, and every connection to it drops.",
              "The most severe: an outage."),
    "silent": ("Silent wrong answer", "The statement runs without an error and returns different values.",
               "The most severe short of a crash: nothing tells the application."),
    "wrong_error": ("Wrong error", "An application's error handling sees a different error, or one where PostgreSQL had none.",
                    "Visible to the application, which may handle it wrongly."),
    "type": ("Different type", "The values match, but drivers and ORMs receive another type, which can change how an "
             "application parses or compares them.", "The mildest app error: the values are the same."),
    "refused": ("Refused", "The product says it doesn't support the statement, so existing SQL needs changing.",
                "Explicit: nothing runs wrong, but the SQL must change."),
}
TYPE_ORDER = ("crash", "silent", "wrong_error", "type", "refused")
_BY_TYPE = {t: key for key, _, _, types in OUTCOMES for t in types}


def outcome(bucket_type: str) -> str:
    """The customer outcome a bucket type belongs to."""
    return _BY_TYPE[bucket_type]


def columns(locations: list, app_ids: list) -> dict:
    """Statements per column: a test application, or other test SQL."""
    apps = set(app_ids)
    out = {}
    for loc in locations:
        f = loc.rsplit(":", 1)[0]
        c = f if f in apps else OTHER
        out[c] = out.get(c, 0) + 1
    return out


def cause_label(bucket: dict) -> str:
    """A bucket's cause in plain words."""
    if bucket["type"] == "type":
        return bucket["signature"].replace(" -> ", " returned as ")
    return f"{bucket['feature']}: {TYPE_TEXT[bucket['type']][0].lower()}"


def _cell(mine: list, col: str) -> dict:
    hit = [b for b in mine if b["columns"].get(col)]
    statements = sum(b["columns"][col] for b in hit)
    per, totals, first = {}, {}, {}
    for b in hit:  # by rank, so the first appearance breaks ties
        per[b["type"]] = per.get(b["type"], 0) + b["columns"][col]
        lab = cause_label(b)
        totals[lab] = totals.get(lab, 0) + b["columns"][col]
        first.setdefault(lab, b["rank"])
    largest = sorted(totals.items(), key=lambda kv: (-kv[1], first[kv[0]]))[:2]
    return {"issues": len(hit), "statements": statements,
            "mostly_type": per.get("type", 0) * 2 > statements > 0,
            "parts": [{"type": t, "label": TYPE_TEXT[t][0], "statements": per[t]} for t in TYPE_ORDER if per.get(t)],
            "largest": [{"label": lab, "statements": n} for lab, n in largest]}


def rollup(issues: list, apps: list) -> list:
    """One row per outcome. cells follow the column order (the apps, then
    Other test SQL); shares follow the apps."""
    cols = [a["id"] for a in apps] + [OTHER]
    rows = []
    for key, label, meaning, _ in OUTCOMES:
        mine = sorted((b for b in issues if outcome(b["type"]) == key), key=lambda b: b["rank"])
        cells = [_cell(mine, c) for c in cols]
        shares = [(cells[i]["statements"] / a["statements"]) if a.get("statements") else None
                  for i, a in enumerate(apps)]
        rows.append({"key": key, "label": label, "meaning": meaning, "issues": len(mine),
                     "statements": sum(b["members"] for b in mine), "cells": cells, "shares": shares})
    return rows
