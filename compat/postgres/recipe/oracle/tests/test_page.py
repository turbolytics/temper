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
        "feature_name": "sum", "kind": "function", "what": "Totals come out one too high.",
        "postgres_short": "10", "product_short": "11",
        "statements": 9, "suite_statements": 1, "columns": ["Django"],
        "sql": "SELECT sum(x) FROM t", "postgres": "10", "product": "11",
        "confirmation": "Confirmed 10/10", "repro": "oracle confirm acmedb.release --bucket aaaa000002",
        "issue": "https://github.com/example/acmedb/issues/2", "inherited": "", "inherited_from": "", "withheld": False, "withheld_why": "", "expected": "",
        "impact": "Totals come out one too high.",
    }
    inherited = p["inherited"]
    assert [(x["anchor"], x["inherited"]) for x in inherited] == [
        ("aaaa000004", "https://github.com/example/upstream/issues/1")]


def test_header_and_tail_come_from_the_inputs():
    p = page_for("acmedb.release")
    assert (p["name"], p["version"], p["slug"], p["subject"]) == ("acmedb", "2.0.1", "acmedb-2.0.1", "acmedb.release")
    assert p["header"] == {"score": 0.9, "coverage": 0.5, "tested_features": 300, "claimed": 800,
                           "crashes": 1, "silent": 1, "withheld": 1}
    assert p["not_counted"] == [{"label": "Knock-ons", "n": 12}, {"label": "Noise", "n": 7},
                                {"label": "Row order", "n": 9}, {"label": "Not claimed", "n": 400},
                                {"label": "Didn't reproduce alone", "n": 1}]
    assert p["review"] == {"shared": "2026-11-27", "where": "https://github.com/example/acmedb/discussions/1",
                           "where_label": "Discussion #1", "until": "2026-12-04", "corrected": False}
    assert p["card"] == {"type": "Compatibility", "title": "acmedb 2.0.1 against PostgreSQL 17.12",
                         "summary": "Most statements acmedb ran matched PostgreSQL. Joins and aggregates held up."}
    assert [t["type"] for t in p["types"]] == ["crash", "silent", "wrong_error"]  # confirmed issues' types
    zebra = page_for("zebradb.release")["review"]
    assert zebra["corrected"] is True
    assert (zebra["where_label"], zebra["until"]) == ("Issue #9", "")  # no deadline set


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
        "rank,id,type,outcome,feature,statements,test_suite_statements,confirmed,issue,inherited,inherited_from"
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


def test_a_report_never_shared_with_its_maintainers_publishes(tmp_path):
    src = source(tmp_path)
    edit(src / "review.yml", "review:\n  shared: 2026-11-27\n  where: https://github.com/example/acmedb/discussions/1\n"
         "  until: 2026-12-04\ndiscussion: https://github.com/example/acmedb/discussions/1\n", "")
    page.publish(src, tmp_path / "out")
    p = json.loads((tmp_path / "out" / "page.json").read_text())
    assert p["review"]["shared"] == "" and p["review"]["where"] == "" and p["discussion"] == ""


def test_publish_still_requires_the_summary_line(tmp_path):
    src = source(tmp_path)
    s = (src / "review.yml").read_text()
    (src / "review.yml").write_text("\n".join(l for l in s.splitlines() if not l.startswith("held_up:")) + "\n")
    with pytest.raises(SystemExit, match="held_up"):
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


# --- the data page: scope, surface and buckets ---

def test_scope_steps_come_from_the_report():
    p = page_for("acmedb.release")
    assert p["page_version"] == 2
    assert p["scope_steps"] == [
        {"n": 2301, "title": "PostgreSQL 17 features", "detail": "Everything in the catalog we test against."},
        {"n": 800, "title": "features acmedb is responsible for",
         "detail": "These features are covered by acmedb's documentation."},
        {"n": 300, "title": "features we could compare",
         "detail": "A query using the feature ran on acmedb, so there was an answer to check."},
        {"n": 278, "title": "give PostgreSQL's answer", "detail": "22 differ. Those are the red in the bars below."}]


def example_of(p, key):
    return next((e["anchor"] for e in p["examples"] if e["key"] == key), None)


def test_each_outcome_row_shows_an_example_from_the_results():
    p = page_for("acmedb.release")
    # data: the review's top pick; outage and app: the highest-ranked confirmed
    # finding; blocker: its only finding (LISTEN) didn't reproduce alone
    assert [example_of(p, k) for k in ("data", "outage", "app", "blocker")] == ["aaaa000002", "aaaa000001", "aaaa000004", None]
    # after the chart, in the chart's order, each with its row's label and color
    assert [(e["key"], e["label"], e["tone"]) for e in p["examples"]] == [
        ("data", "Wrong data, silently", "bad"), ("app", "Errors your app sees", "warn"), ("outage", "Outages", "bad")]
    assert all("example" not in r for r in p["buckets"])
    ex = p["examples"][0]
    assert set(ex) == {"key", "label", "tone", "anchor", "what", "sql", "postgres_answer", "product_answer"}
    assert (ex["sql"], ex["postgres_answer"], ex["product_answer"]) == ("SELECT sum(x) FROM t", "10", "11")
    crash = p["examples"][-1]
    assert crash["product_answer"] == "The server crashed."


def test_an_answer_reads_as_rows_one_per_line():
    assert page.answer('[["0"], ["-34.84"], [null, "a"]]') == "0\n-34.84\nNULL, a"
    assert page.answer("[]") == "No rows"
    assert page.answer("null") == "No error"
    assert page.answer("(none)", crashed=True) == "The server crashed."
    assert page.answer("ERROR 0A000: not supported") == "ERROR 0A000: not supported"
    assert page.answer(json.dumps([[str(i)] for i in range(9)])) == "0\n1\n2\n3\n4\n5\n… and 3 more rows"


def test_a_reviewed_top_pick_is_the_example_before_a_higher_ranked_finding():
    def pick(report, buckets, confirm, review):
        next(b for b in buckets if b["id"] == "aaaa000004")["type"] = "silent"
        review["teaser"] = ["aaaa000004"]
    assert example_of(page_for("acmedb.release", pick), "data") == "aaaa000004"


def test_a_difference_from_the_setup_is_never_the_example():
    def setup(report, buckets, confirm, review):
        review["expected"] = {"aaaa000001": "the image runs without a ClickHouse server"}
    assert example_of(page_for("acmedb.release", setup), "outage") is None


def test_the_review_says_what_the_product_is_responsible_for():
    def note(report, buckets, confirm, review):
        review["scope_note"] = "acmedb runs inside PostgreSQL and takes over queries."
    assert page_for("acmedb.release", note)["scope_steps"][1] == {
        "n": 800, "title": "features acmedb is responsible for",
        "detail": "acmedb runs inside PostgreSQL and takes over queries."}


def test_surface_rows_are_to_scale():
    p = page_for("acmedb.release")
    assert p["surface"] == [
        {"key": "sql.function", "label": "Functions", "match": 240, "differ": 20, "issues": 2,
         "match_share": 240 / 260, "differ_share": 20 / 260},
        {"key": "sql.operator", "label": "Operators", "match": 38, "differ": 2, "issues": 1,
         "match_share": 38 / 260, "differ_share": 2 / 260}]


def test_a_group_with_nothing_tested_gets_no_row():
    def empty(report, buckets, confirm, review):
        report["groups"].append({"key": "sql.type", "members": 50, "match": 0, "differ": 0})
    assert [r["key"] for r in page_for("acmedb.release", empty)["surface"]] == ["sql.function", "sql.operator"]

    def nothing(report, buckets, confirm, review):
        report["groups"] = [{"key": "sql.type", "members": 50, "match": 0, "differ": 0}]
    assert page_for("acmedb.release", nothing)["surface"] == []


def test_buckets_match_the_findings_listed():
    p = page_for("acmedb.release")
    assert [(b["key"], b["label"], b["issues"], b["tone"]) for b in p["buckets"]] == [
        ("data", "Wrong data, silently", 1, "bad"), ("app", "Errors your app sees", 1, "warn"),
        ("blocker", "SQL that won't run", 0, "warn"), ("outage", "Outages", 1, "bad")]
    for b in p["buckets"]:
        group = next(g for g in p["findings"] if g["key"] == b["key"])
        assert b["issues"] == len(group["issues"])
    blocker = next(b for b in p["buckets"] if b["key"] == "blocker")
    assert blocker["share"] == 0 and blocker["seen"] == []  # a zero bucket still shows, empty
    data = next(b for b in p["buckets"] if b["key"] == "data")
    assert data["share"] == 1.0 and data["seen"] == [{"name": "Django", "issues": 1}]
    assert data["meaning"] == "The query succeeds and returns different values."


def test_an_issue_names_its_feature_for_search():
    def undecided(report, buckets, confirm, review):
        next(b for b in buckets if b["id"] == "aaaa000002")["feature"] = "sql.function/sum|sql.operator/+"
    i = next(i for g in page_for("acmedb.release", undecided)["findings"] for i in g["issues"] if i["anchor"] == "aaaa000002")
    assert (i["feature_name"], i["kind"]) == ("sum", "function")
    assert i["what"] == "Totals come out one too high."
    j = next(i for g in page_for("acmedb.release")["findings"] for i in g["issues"] if i["anchor"] == "aaaa000001")
    assert j["what"] == "Crash" and (j["feature_name"], j["kind"]) == ("boom", "function")


def test_long_answers_are_cut_to_one_line():
    def long(report, buckets, confirm, review):
        b = next(b for b in buckets if b["id"] == "aaaa000002")
        b["representative"]["postgres"] = "x" * 300
        b["representative"]["product"] = "line one\nline two"
    i = next(i for g in page_for("acmedb.release", long)["findings"] for i in g["issues"] if i["anchor"] == "aaaa000002")
    assert i["postgres_short"] == "x" * 119 + "…" and len(i["postgres_short"]) == 120
    assert i["product_short"] == "line one line two"
    assert i["postgres"] == "x" * 300  # the full answer stays


def test_a_report_without_groups_asks_for_a_new_report(tmp_path):
    src = source(tmp_path)
    r = json.loads((src / "report.json").read_text())
    del r["groups"]
    (src / "report.json").write_text(json.dumps(r))
    with pytest.raises(SystemExit, match="rerun oracle report"):
        page.publish(src, tmp_path / "out")


INHERIT = {"subject": "acmedb.release", "base": "postgres15.base", "postgres": "15.12",
           "buckets": {"aaaa000002": {"status": "inherited", "why": "", "statement": "f:1"},
                       "aaaa000005": {"status": "own", "why": "the product matched PostgreSQL", "statement": "f:2"}}}


def test_an_issue_the_base_release_reproduces_says_it_is_inherited():
    report, buckets, confirm, review = inputs("acmedb.release")
    p = page.build_page(report, buckets, confirm, review, inherit=INHERIT)
    issues = {i["anchor"]: i for g in p["findings"] for i in g["issues"]}
    assert issues["aaaa000002"]["inherited_from"] == "PostgreSQL 15.12"
    assert issues.get("aaaa000005", {}).get("inherited_from", "") == ""
    assert "aaaa000002" in [i["anchor"] for i in p["inherited"]]


def test_without_an_inherit_file_no_issue_is_marked():
    p = page_for("acmedb.release")
    assert all(i["inherited_from"] == "" for g in p["findings"] for i in g["issues"])


def test_publish_reads_the_inherit_file_into_page_and_csv(tmp_path):
    src = source(tmp_path)
    (src / "inherit.json").write_text(json.dumps(INHERIT))
    page.publish(src, tmp_path / "out")
    rows = (tmp_path / "out" / "findings.csv").read_text().splitlines()
    assert rows[0].endswith(",inherited_from")
    assert any(r.split(",")[1] == "aaaa000002" and r.endswith(",PostgreSQL 15.12") for r in rows[1:])


def test_private_keeps_withheld_findings_marked(tmp_path):
    src = source(tmp_path)
    page.publish(src, tmp_path / "out", private=True)
    p = json.loads((tmp_path / "out" / "page.json").read_text())
    w = {i["anchor"]: i for i in p["withheld"]}
    assert set(w) == {"aaaa000003"}
    assert w["aaaa000003"]["withheld"] is True
    assert w["aaaa000003"]["withheld_why"] == "touches access checks; the maintainers are fixing it"
    assert "aaaa000003" in (tmp_path / "out" / "findings.csv").read_text()


def test_private_doesnt_need_status_published_or_a_review_note(tmp_path):
    src = source(tmp_path)
    edit(src / "review.yml", "status: published", "status: private")
    edit(src / "review.yml", "  shared: 2026-11-27\n", "")
    page.publish(src, tmp_path / "out", private=True)
    with pytest.raises(SystemExit, match="status"):
        page.publish(src, tmp_path / "pub")


def test_private_refuses_paths_outside_results(tmp_path):
    src = source(tmp_path)
    for bad in ("/tmp/x", "/results/../etc/x", "relative/x"):
        with pytest.raises(SystemExit, match="/results"):
            page.main(["acmedb.release", str(src), bad, "--private"])


def test_private_folder_may_hold_the_pdfs(tmp_path):
    src = source(tmp_path)
    page.publish(src, tmp_path / "out", private=True)
    (tmp_path / "out" / "report.pdf").write_bytes(b"%PDF")
    page.publish(src, tmp_path / "out", private=True)  # rewrites page.json, keeps going


def test_public_mode_still_strips_withheld(tmp_path):
    src = source(tmp_path)
    page.publish(src, tmp_path / "pub")
    p = json.loads((tmp_path / "pub" / "page.json").read_text())
    assert p["withheld"] == []
    assert "aaaa000003" not in (tmp_path / "pub" / "findings.csv").read_text()


def _with_inherit(change=None):
    report, buckets, confirm, review = inputs("acmedb.release")
    inherit = json.loads((FIXTURES / "reports" / "acmedb.release" / "inherit.json").read_text())
    if change:
        change(report, buckets, confirm, review)
    return page.build_page(report, buckets, confirm, review, inherit=inherit)


def test_causes_count_confirmed_issues_by_cause():
    # Confirmed and public: aaaa000001 (own crash), aaaa000002 (inherited by
    # oracle inherit), aaaa000004 (inherited by review.yml's upstream link).
    assert _with_inherit()["causes"] == {"own": 1, "inherited": 2, "expected": 0, "documented": 0,
                                         "withheld": 0, "base": "PostgreSQL 15.12"}


def test_tracker_counts_only_the_linked_issues():
    # the page says what is tracked, never what isn't: nobody checked the rest
    assert _with_inherit()["tracker"] == {"tracked": 1}


def test_a_bucket_counts_under_one_cause():
    def mark(report, buckets, confirm, review):
        review["expected"] = {"aaaa000002": "a setup difference", "aaaa000001": "preinstalled extension"}
    c = _with_inherit(mark)["causes"]
    assert (c["expected"], c["inherited"], c["own"]) == (2, 1, 0)  # expected wins over inherited


def test_expected_issues_carry_their_reason_and_list():
    def mark(report, buckets, confirm, review):
        review["expected"] = {"aaaa000001": "preinstalled extension"}
    p = _with_inherit(mark)
    assert [(i["anchor"], i["expected"]) for i in p["expected"]] == [("aaaa000001", "preinstalled extension")]


def test_review_yml_accepts_expected_and_checks_its_ids(tmp_path):
    src = source(tmp_path)
    edit(src / "review.yml", "corrections: []", "corrections: []\nexpected:\n  nope000000: setup")
    with pytest.raises(SystemExit, match="nope000000"):
        page.publish(src, tmp_path / "out")


def _mark_unverified(bid):
    def change(report, buckets, confirm, review):
        next(b for b in buckets if b["id"] == bid)["unverified"] = True
    return change


def test_unverified_buckets_are_listed_apart():
    p = page_for("acmedb.release", _mark_unverified("aaaa000001"))
    assert [i["anchor"] for i in p["unverified"]] == ["aaaa000001"]
    assert "aaaa000001" not in listed(p)
    assert all(i["anchor"] != "aaaa000001" for i in p["intermittent"])
    assert p["unverified"][0]["confirmation"] == "Couldn't isolate"


def test_no_unverified_buckets_is_an_empty_list():
    assert page_for("acmedb.release")["unverified"] == []


def test_publish_strips_withheld_unverified(tmp_path):
    def change(src):
        path = src / "buckets.json"
        data = json.loads(path.read_text())
        next(b for b in data["buckets"] if b["id"] == "aaaa000003")["unverified"] = True
        path.write_text(json.dumps(data))
    dst = published(tmp_path, change)
    p = json.loads((dst / "page.json").read_text())
    assert p["unverified"] == []
    for leak in ("aaaa000003", "hidden-sql"):
        assert leak not in (dst / "page.json").read_text()


def test_findings_csv_labels_unverified_like_the_page(tmp_path):
    def change(src):
        path = src / "buckets.json"
        data = json.loads(path.read_text())
        next(b for b in data["buckets"] if b["id"] == "aaaa000001")["unverified"] = True
        path.write_text(json.dumps(data))
    dst = published(tmp_path, change)
    row = next(r for r in (dst / "findings.csv").read_text().splitlines() if ",aaaa000001," in r)
    assert "Couldn't isolate" in row
