"""oracle page: everything the public report page shows, computed here."""
import json
from pathlib import Path

import yaml

from compat import page

FIXTURES = Path(__file__).parent / "fixtures"


def inputs(name):
    d = FIXTURES / "reports" / name
    report = json.loads((d / "report.json").read_text())
    buckets = json.loads((d / "buckets.json").read_text())["buckets"]
    confirm = json.loads((d / "confirm.json").read_text())
    review = yaml.safe_load((d / "review.yml").read_text())
    withheld = review.pop("withheld", None) or {}
    review["withheld_count"] = len(withheld)
    buckets = [b for b in buckets if b["id"] not in withheld]
    review["teaser"] = [t for t in review.get("teaser") or [] if t not in withheld]
    return report, buckets, confirm, review


def page_for(name, change=None):
    report, buckets, confirm, review = inputs(name)
    if change:
        change(report, buckets, confirm, review)
    return page.build_page(report, buckets, confirm, review)


def listed(p):
    return [i["anchor"] for g in p["findings"] for i in g["issues"]]


def test_grid_counts_only_confirmed_issues():
    p = page_for("acmedb.release")
    # 3 is withheld, 5 intermittent, 6 didn't reproduce alone
    assert listed(p) == ["aaaa000002", "aaaa000001", "aaaa000004"]  # by outcome: data, outage, app
    assert sum(r["issues"] for r in p["risks"]) == 3
    assert [i["anchor"] for i in p["intermittent"]] == ["aaaa000005"]
    assert {"label": "Didn't reproduce alone", "n": 1} in p["not_counted"]


def test_each_column_counts_the_listed_issues_that_touch_it():
    def spread(report, buckets, confirm, review):
        b = next(x for x in buckets if x["id"] == "aaaa000002")
        b["locations"] = ["app:django:20", "regress:sum:1", "regress:sum:2"]
        b["members"] = 3
    p = page_for("acmedb.release", spread)
    names = [c["name"] for c in p["columns"]]
    assert names == ["Django", "Other test SQL"]
    for row in p["risks"]:
        group = next(g for g in p["findings"] if g["key"] == row["key"])
        for n, cell in zip(names, row["cells"]):
            assert cell["issues"] == sum(1 for i in group["issues"] if n in i["columns"]), (row["key"], n)
    data = next(r for r in p["risks"] if r["key"] == "data")
    assert [(c["issues"], c["statements"]) for c in data["cells"]] == [(1, 1), (1, 2)]


def test_a_withheld_teaser_pick_is_not_a_biggest_risk():
    assert [i["anchor"] for i in page_for("acmedb.release")["biggest"]] == ["aaaa000002"]


def test_an_unconfirmed_teaser_pick_keeps_its_real_label():
    def pick(report, buckets, confirm, review):
        review["teaser"] = ["aaaa000005"]
    b = page_for("acmedb.release", pick)["biggest"]
    assert [(i["anchor"], i["confirmation"]) for i in b] == [("aaaa000005", "Intermittent, 6/10")]


def test_zero_share_and_missing_share_differ():
    def apps(report, buckets, confirm, review):
        report["apps"] = [{"id": "app:django", "name": "Django", "share": 0.0, "statements": 100},
                          {"id": "app:pgdump", "name": "pg_dump", "share": 0.0, "statements": 0}]
    p = page_for("acmedb.release", apps)
    outage = next(r for r in p["risks"] if r["key"] == "outage")
    assert outage["shares"] == [0.0, None]
    assert p["apps"] == [{"name": "Django", "share": 0.0}, {"name": "pg_dump", "share": 0.0}]


def test_confirmation_labels():
    assert page.confirmation({"confirmed": 10, "runs": 10}) == ("Confirmed 10/10", True)
    assert page.confirmation({"confirmed": 13, "runs": 13}) == ("Confirmed 13/13", True)
    assert page.confirmation({"confirmed": 2, "runs": 2}) == ("Not yet confirmed (2/2 so far)", False)
    assert page.confirmation({"confirmed": 0, "runs": 10}) == ("Didn't reproduce alone", False)
    assert page.confirmation({"confirmed": 6, "runs": 10}) == ("Intermittent, 6/10", False)
    assert page.confirmation(None) == ("Not yet confirmed", False)


def test_an_issue_carries_what_the_page_shows():
    p = page_for("acmedb.release")
    i = next(i for g in p["findings"] for i in g["issues"] if i["anchor"] == "aaaa000002")
    assert i == {
        "anchor": "aaaa000002", "rank": 2, "type": "silent", "type_label": "Silent wrong answer",
        "outcome": "data", "outcome_label": "Wrong or lost data", "feature": "sql.function/sum",
        "statements": 9, "suite_statements": 1, "columns": ["Django"],
        "sql": "SELECT sum(x) FROM t", "postgres": "10", "product": "11",
        "confirmation": "Confirmed 10/10", "repro": "oracle confirm acmedb.release --bucket aaaa000002",
        "issue": "https://github.com/example/acmedb/issues/2", "inherited": "",
        "impact": "Totals come out one too high.",
    }
    inherited = p["inherited"]
    assert [(x["anchor"], x["inherited"]) for x in inherited] == [
        ("aaaa000004", "https://github.com/example/upstream/issues/1")]


def test_header_and_tail_come_from_the_inputs():
    p = page_for("acmedb.release")
    assert p["page_version"] == 1
    assert (p["name"], p["version"], p["slug"], p["subject"]) == ("acmedb", "2.0.1", "acmedb-2.0.1", "acmedb.release")
    assert p["header"] == {"score": 0.9, "coverage": 0.5, "tested_features": 300, "claimed": 800,
                           "crashes": 1, "silent": 1, "withheld": 1}
    assert p["not_counted"] == [{"label": "Knock-ons", "n": 12}, {"label": "Noise", "n": 7},
                                {"label": "Row order", "n": 9}, {"label": "Not claimed", "n": 400},
                                {"label": "Didn't reproduce alone", "n": 1}]
    assert p["review"] == {"shared": "2026-11-27", "where": "https://github.com/example/acmedb/discussions/1",
                           "corrected": False}
    assert p["card"] == {"type": "Compatibility", "title": "acmedb 2.0.1 against PostgreSQL 17.12",
                         "summary": "Most statements acmedb ran matched PostgreSQL. Joins and aggregates held up."}
    assert [t["type"] for t in p["types"]] == ["crash", "silent", "wrong_error"]  # confirmed issues' types
    assert page_for("zebradb.release")["review"]["corrected"] is True


def test_nothing_confirmed_lists_nothing():
    def none(report, buckets, confirm, review):
        confirm.clear()
    p = page_for("acmedb.release", none)
    assert listed(p) == [] and sum(r["issues"] for r in p["risks"]) == 0
    assert p["header"]["crashes"] == 0 and p["intermittent"] == []
