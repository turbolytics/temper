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


# --- publish: the rules that keep a snapshot public-safe ---
import shutil

import pytest

SNAPSHOT = ("page.json", "findings.csv", "buckets.json")


def source(tmp_path, name="acmedb.release"):
    d = tmp_path / "src" / name
    shutil.copytree(FIXTURES / "reports" / name, d)
    return d


def edit(path, old, new):
    s = path.read_text()
    assert old in s, f"{path} lacks {old!r}"
    path.write_text(s.replace(old, new, 1))


def published(tmp_path, change=None):
    src = source(tmp_path)
    if change:
        change(src)
    dst = tmp_path / "out" / "acmedb.release"
    page.publish(src, dst)
    return dst


def test_publish_refuses_an_unpublished_report(tmp_path):
    src = source(tmp_path)
    edit(src / "review.yml", "status: published", "status: private")
    with pytest.raises(SystemExit, match="status"):
        page.publish(src, tmp_path / "out")


def test_publish_removes_withheld_findings_everywhere(tmp_path):
    dst = published(tmp_path)
    assert sorted(p.name for p in dst.iterdir()) == sorted(SNAPSHOT)
    for name in SNAPSHOT:
        text = (dst / name).read_text()
        for leak in ("aaaa000003", "hidden-sql", "regress:secret:30", "access checks", "hidden impact text", "secret_fn"):
            assert leak not in text, (name, leak)
    p = json.loads((dst / "page.json").read_text())
    assert p["header"]["withheld"] == 1
    assert "aaaa000002" in (dst / "buckets.json").read_text()
    assert (dst / "findings.csv").read_text().splitlines()[0] == \
        "rank,id,type,outcome,feature,statements,test_suite_statements,confirmed,issue,inherited"
    assert "aaaa000005" in (dst / "findings.csv").read_text()  # every bucket but the withheld one


def test_publish_names_an_unknown_withheld_id(tmp_path):
    src = source(tmp_path)
    edit(src / "review.yml", "  aaaa000003: touches", "  nope000000: touches")
    with pytest.raises(SystemExit, match="nope000000"):
        page.publish(src, tmp_path / "out")


def test_publish_names_an_unknown_inherited_id(tmp_path):
    src = source(tmp_path)
    edit(src / "review.yml", "  aaaa000004: https", "  gone000000: https")
    with pytest.raises(SystemExit, match="gone000000"):
        page.publish(src, tmp_path / "out")


def test_publish_replaces_the_snapshot_whole(tmp_path):
    src = source(tmp_path)
    dst = tmp_path / "out" / "acmedb.release"
    page.publish(src, dst)
    (src / "confirm.json").unlink()
    page.publish(src, dst)
    assert json.loads((dst / "page.json").read_text())["header"]["crashes"] == 0  # no confirmation any more
    assert sorted(p.name for p in dst.iterdir()) == sorted(SNAPSHOT)
    assert sorted(p.name for p in dst.parent.iterdir()) == ["acmedb.release"]  # no temporary or .old folder left


def test_publish_refuses_to_replace_a_foreign_directory(tmp_path):
    dst = tmp_path / "mine"
    dst.mkdir()
    (dst / "notes.txt").write_text("mine")
    with pytest.raises(SystemExit, match="notes.txt"):
        page.publish(source(tmp_path), dst)
    assert (dst / "notes.txt").read_text() == "mine"


def test_publish_requires_the_review_note(tmp_path):
    src = source(tmp_path)
    edit(src / "review.yml", "  shared: 2026-11-27\n", "")
    with pytest.raises(SystemExit, match="review.shared"):
        page.publish(src, tmp_path / "out")


def test_publish_refuses_a_misspelled_key(tmp_path):
    src = source(tmp_path)
    edit(src / "review.yml", "withheld:", "witheld:")
    with pytest.raises(SystemExit, match="witheld"):
        page.publish(src, tmp_path / "out")


def withhold_crash(src):
    """The withheld bucket becomes a crash with two members, both in report.json's crashes."""
    b = json.loads((src / "buckets.json").read_text())
    w = next(x for x in b["buckets"] if x["id"] == "aaaa000003")
    w["type"], w["locations"] = "crash", ["regress:secret:30", "regress:secret:31"]
    (src / "buckets.json").write_text(json.dumps(b))
    r = json.loads((src / "report.json").read_text())
    r["crashes"] = [{"file": "regress:secret", "line": 31, "sql": 'SELECT secret_two("quoted")\n  FROM t',
                     "reason": "server closed: secret_two"}]
    (src / "report.json").write_text(json.dumps(r))


def test_publish_drops_withheld_crash_statements(tmp_path):
    dst = published(tmp_path, withhold_crash)
    for name in SNAPSHOT:
        assert "secret_two" not in (dst / name).read_text(), name


def test_leak_scan_sees_escaped_text():
    term = 'SELECT secret_fn("T" <1)\n FROM t'
    files = {"page.json": json.dumps({"x": term}), "findings.csv": "a,b\n"}
    with pytest.raises(SystemExit, match="page.json"):
        page.scan_leaks(files, [term])


def test_publish_drops_summary_lines_of_a_withheld_bucket_that_shares_its_feature(tmp_path):
    def share(src):
        b = json.loads((src / "buckets.json").read_text())
        w = next(x for x in b["buckets"] if x["id"] == "aaaa000003")
        w["feature"], w["features"], w["signature"] = "sql.function/sum", ["sql.function/sum"], "XX000: secret error text"
        (src / "buckets.json").write_text(json.dumps(b))
        r = json.loads((src / "report.json").read_text())
        r["summary"]["unscored"]["largest"] = [{"feature": "sql.function/sum", "type": "silent",
                                                "signature": "XX000: secret error text", "statements": 2}]
        r["summary"]["top_failing"] = [{"feature": "sql.function/sum", "lost": 0.01, "reason": "secret error text"}]
        (src / "report.json").write_text(json.dumps(r))
    dst = published(tmp_path, share)
    assert "secret error text" not in (dst / "page.json").read_text()


def test_the_cli_checks_the_subject(tmp_path, capsys):
    src = source(tmp_path)
    assert page.main(["acmedb.release", str(src), str(tmp_path / "o" / "acmedb.release")]) == 0
    with pytest.raises(SystemExit, match="zebradb.release"):
        page.main(["zebradb.release", str(src), str(tmp_path / "o2")])


def test_golden_pages_match_the_code(tmp_path):
    for name in ("acmedb.release", "zebradb.release"):
        page.publish(FIXTURES / "reports" / name, tmp_path / name)
        for f in SNAPSHOT:
            want = FIXTURES / "pages" / "postgres-17" / name / f
            assert (tmp_path / name / f).read_bytes() == want.read_bytes(), f"{name}/{f}: regenerate with oracle page"


def test_the_page_file_answers_what_a_template_would_otherwise_compute():
    p = page_for("acmedb.release")
    assert p["confirmed"] == 3 and p["mostly_type_note"] is False

    def types(report, buckets, confirm, review):
        confirm["aaaa000005"] = {"confirmed": 10, "runs": 10}  # the type change now confirms
        next(b for b in buckets if b["id"] == "aaaa000005")["locations"] = ["regress:types:50", "regress:types:51", "regress:types:52"]
        report["summary"]["unscored"]["largest"] = [{"feature": "sql.type/text", "type": "type",
                                                     "signature": "character varying -> text", "statements": 6}]
    q = page_for("acmedb.release", types)
    assert q["confirmed"] == 4 and q["mostly_type_note"] is True
    assert q["summary"]["unscored"]["largest"][0]["outcome_label"] == "App errors"
    assert page_for("acmedb.release", lambda r, b, c, v: c.clear())["confirmed"] == 0


def test_publish_refuses_a_name_that_isnt_a_safe_path_segment(tmp_path):
    src = source(tmp_path)
    edit(src / "review.yml", "name: acmedb", "name: acme db")
    with pytest.raises(SystemExit, match="name"):
        page.publish(src, tmp_path / "out")
