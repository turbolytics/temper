from compat.report import FLOOR, coverage, render_report, score
from compat.verdict import Verdicts, decide


def o(refs, outcome, sql="SELECT 1", file="regress:x", a_rows=None, b_rows=None, b_err=None, rule=None):
    d = {"refs": refs, "outcome": outcome, "sql": sql, "file": file, "line": 3, "reason": "r",
         "a": {"sqlstate": None, "rows": a_rows or [["1"]], "cols": [["c", 23]]},
         "b": {"sqlstate": b_err, "error": "boom" if b_err else None, "rows": b_rows, "cols": [["c", 23]]}}
    if rule:
        d["rule"] = rule
    return d


def test_documented_counts_against_score():
    v = Verdicts(passed={"a"}, documented={"b": "x"})
    assert score(v, {"a": 1.0, "b": 1.0}, {"a", "b"}) == 0.5


def test_unweighted_refs_get_the_floor():
    v = Verdicts(passed={"a"}, failed={"b": {"count": 1, "example": {}}})
    assert score(v, {}, {"a", "b"}) == 0.5
    assert score(v, {"a": 1.0}, {"a", "b"}) == 1.0 / (1.0 + FLOOR)


def test_untested_and_undecided_features_do_not_lower_the_score():
    v = Verdicts(passed={"a"}, undecided={"b": []}, unexercised={"c"})
    assert score(v, {}, {"a", "b", "c"}) == 1.0
    tested, total, weighted = coverage(v, {"a": 1.0}, {"a", "b", "c"})
    assert (tested, total) == (1, 3)
    assert weighted == 1.0 / (1.0 + 2 * FLOOR)


def test_report_gives_the_score_with_its_coverage():
    v = Verdicts(passed={"a"}, unexercised={"b"})
    text = render_report("s", v, [], {}, {"a", "b"})
    assert "of the tested features pass" in text
    assert "Coverage: 1 of 2 claimed features tested" in text


def test_report_sections_in_order_and_silent_wrong_answers_listed():
    outs = [o(["sql.function/abs"], "match"),
            o(["sql.operator//"], "differs", sql="SELECT 7 / 2", a_rows=[["3"]], b_rows=[["3.5"]]),
            o(["sql.function/boom"], "crash", sql="SELECT boom()"),
            o(["app:django"], "match", file="app:django")]
    v = decide(outs, {"sql.function/abs", "sql.operator//", "sql.function/boom"})
    text = render_report("pg_duckdb.release", v, outs, {}, {"sql.function/abs", "sql.operator//", "sql.function/boom"})
    assert text.index("## Crashes") < text.index("## Silent wrong answers") < text.index("## Score")
    assert "SELECT 7 / 2" in text and "3.5" in text
    assert "oracle repro pg_duckdb.release 'sql.operator//'" in text
    assert "SELECT boom()" in text


def test_applications_rows_are_each_apps_share_of_matches():
    outs = [o([], "match", file="app:django"), o([], "differs", file="app:django", b_rows=[["2"]]),
            o([], "postgres_executed", file="app:django")]
    text = render_report("s", decide(outs), outs, {}, set())
    assert "| django | 1 of 2 | 50.0% |" in text


def test_type_only_differences_are_not_silent_wrong_answers():
    outs = [o(["sql.function/array_length"], "differs", a_rows=[["3"]], b_rows=[["3"]])]
    outs[0]["reason"] = "different column types, same values"
    v = decide(outs, {"sql.function/array_length"})
    text = render_report("s", v, outs, {}, {"sql.function/array_length"})
    silent = text.split("## Silent wrong answers", 1)[1].split("\n## ", 1)[0]
    assert "array_length" not in silent
    assert "## Different result types" in text and "array_length" in text[text.index("## Different result types"):]


def test_order_statements_are_listed_for_a_person_to_check():
    outs = [o(["sql.syntax/ORDER BY"], "order", sql="SELECT a FROM t ORDER BY b", a_rows=[["1"], ["2"]], b_rows=[["2"], ["1"]])]
    text = render_report("s", decide(outs), outs, {}, set())
    assert "SELECT a FROM t ORDER BY b" in text[text.index("## Noise and row order"):]


def test_name_only_differences_are_listed_apart_and_count_as_matches():
    outs = [o(["sql.function/abs"], "names", sql="SELECT abs(-1)", file="app:django")]
    outs[0]["reason"] = "different column names, same types and values"
    v = decide(outs, {"sql.function/abs"})
    assert "sql.function/abs" in v.passed
    text = render_report("s", v, outs, {}, {"sql.function/abs"})
    names = text[text.index("## Different column names"):]
    assert "SELECT abs(-1)" in names
    assert "SELECT abs(-1)" not in text[text.index("## Different result types"):text.index("## Different column names")]
    assert "| django | 1 of 1 | 100.0% |" in text


def knock(root_line, sql="SELECT * FROM t"):
    x = o(["sql.function/abs"], "drift", sql=sql)
    x.update(root={"file": "regress:x", "line": root_line}, via=["public.t"],
             isolated={"result": "knock_on", "why": "matches", "setup": 2, "copied": ["public.t"]})
    return x


def test_root_causes_ranked():
    r1 = o(["sql.function/abs"], "differs", sql="INSERT INTO t VALUES (1)")
    r1["line"] = 5
    r2 = o(["sql.function/abs"], "refused", sql="ALTER TABLE u ADD c int")
    r2["line"] = 9
    outs = [r1, r2, knock(5), knock(5), knock(5), knock(9)]
    text = render_report("s", decide(outs), outs, {}, set())
    section = text.split("## Root causes", 1)[1].split("\n## ", 1)[0]
    rows = [l for l in section.splitlines() if l.startswith("| regress:x:")]
    assert rows[0].startswith("| regress:x:5 |") and "| 3 |" in rows[0]
    assert rows[1].startswith("| regress:x:9 |") and "| 1 |" in rows[1]


def test_unverified_counted():
    u1 = o(["sql.function/abs"], "differs", sql="SELECT 1", a_rows=[["1"]], b_rows=[["2"]])
    u1["isolated"] = {"result": "unverified", "why": "setup failed on PostgreSQL at regress:x:3: 42P01", "setup": 1, "copied": []}
    u2 = o(["sql.function/abs"], "differs", sql="SELECT 2", a_rows=[["1"]], b_rows=[["2"]])
    u2["isolated"] = {"result": "unverified", "why": "PostgreSQL's answer changed when run alone", "setup": 0, "copied": []}
    text = render_report("s", decide([u1, u2]), [u1, u2], {}, set())
    assert "2 differences were checked alone and could not be verified; they still count." in text
    assert "setup failed on PostgreSQL at regress:x:3: 42P01" in text
    assert "PostgreSQL's answer changed when run alone" in text


def test_no_root_causes():
    text = render_report("s", decide([]), [], {}, set())
    section = text.split("## Root causes", 1)[1].split("\n## ", 1)[0]
    assert "\nNone.\n" in section
    assert "or an object an earlier statement changed differently" in text


def test_root_on_a_shared_line_shows_its_own_statement():
    # "INSERT ...; SELECT ...;" on one line: the root names the INSERT by position.
    ins = o(["sql.function/abs"], "differs", sql="INSERT INTO t VALUES (1)")
    sel = o(["sql.function/abs"], "match", sql="SELECT 42")
    ins["line"] = sel["line"] = 5
    k = knock(5)
    k["root"]["n"] = 0
    outs = [ins, sel, k]
    text = render_report("s", decide(outs), outs, {}, set())
    section = text.split("## Root causes", 1)[1].split("\n## ", 1)[0]
    row = next(l for l in section.splitlines() if l.startswith("| regress:x:5 |"))
    assert "INSERT INTO t VALUES (1)" in row and "| differs |" in row


# --- Buckets ---

def _section(text, name):
    return text.split(f"## {name}", 1)[1].split("\n## ", 1)[0]


def test_buckets_section_ranked():
    crash = o(["sql.function/abs"], "crash", sql="SELECT abs(1)")
    crash["b"] = {"sqlstate": None, "error": "server closed the connection", "rows": None, "cols": None}
    doc = o(["sql.function/abs"], "documented", sql="DECLARE c CURSOR", b_err="0A000", rule="no-cursors")
    outs = [doc, crash]
    text = render_report("s", decide(outs), outs, {}, set())
    rows = [l for l in _section(text, "Buckets").splitlines() if l.startswith("| 1 |") or l.startswith("| 2 |")]
    assert rows[0].startswith("| 1 | 5 | Crash |")
    assert "Refused (documented)" in rows[1]
    assert "2 buckets in all; buckets.json lists every one with its members." in text


def test_buckets_none():
    text = render_report("s", decide([]), [], {}, set())
    assert "\nNone.\n" in _section(text, "Buckets")


def test_buckets_json_written(tmp_path):
    import json
    from compat.report import write_buckets
    p = tmp_path / "buckets.json"
    write_buckets(p, "s", [{"rank": 1, "feature": "f"}], "1.1")
    d = json.loads(p.read_text())
    assert d == {"subject": "s", "method_version": "1.1", "buckets": [{"rank": 1, "feature": "f"}]}
    write_buckets(p, "s", [], None)
    assert json.loads(p.read_text())["buckets"] == []


def test_method_version_from_file(tmp_path):
    from compat.report import method_version
    m = tmp_path / "METHOD"
    m.write_text("# comment\nversion: 1.1\ndate: 2026-11-30\n")
    assert method_version(m) == "1.1"
    assert method_version(tmp_path / "missing") is None


# --- Summary ---

def _sum_fixture():
    a, b, c = "sql.function/a", "sql.function/b", "sql.type/c"
    outs = [o([a], "match"), o([b], "differs", b_rows=[["2"]]), o([c], "differs", b_rows=[["2"]]),
            o([a], "differs", sql="SELECT a(2)", b_rows=[["9"]]), o([a], "differs", sql="SELECT a(3)", b_rows=[["9"]])]
    outs[1]["reason"] = "different rows"
    for i, x in enumerate(outs):
        x["line"] = i + 1
    refs = {a, b, c}
    weights = {a: 0.5, b: 0.3, c: 0.2}
    v = decide(outs, refs)
    from compat import buckets
    bs = buckets.build(outs, v.passed, set(v.failed), weights)
    return v, outs, weights, refs, bs


def test_summary_lost_adds_up():
    from compat.report import summary
    v, outs, weights, refs, bs = _sum_fixture()
    s = summary(v, outs, weights, refs, bs)
    assert abs(s["score"] - 0.5) < 1e-9 and abs(s["lost"] - 0.5) < 1e-9
    assert [(g["group"], round(g["lost"], 9)) for g in s["lost_by_group"]] == [("sql.function", 0.3), ("sql.type", 0.2)]
    assert abs(sum(g["lost"] for g in s["lost_by_group"]) - (1 - s["score"])) < 1e-9
    assert [f["feature"] for f in s["top_failing"]] == ["sql.function/b", "sql.type/c"]
    assert s["top_failing"][0]["reason"] == "different rows"


def test_summary_counts_match_buckets():
    from compat.report import summary
    v, outs, weights, refs, bs = _sum_fixture()
    s = summary(v, outs, weights, refs, bs)
    assert s["issues"]["buckets"] == len(bs)
    assert s["issues"]["statements"] == sum(b["members"] for b in bs) == 4
    assert sum(t["statements"] for t in s["issues"]["by_type"].values()) == 4
    assert sum(t["buckets"] for t in s["issues"]["by_type"].values()) == len(bs)
    assert s["issues"]["app_hit"] == 0 and s["issues"]["documented"] == 0


def test_summary_unscored():
    from compat.report import summary
    v, outs, weights, refs, bs = _sum_fixture()
    s = summary(v, outs, weights, refs, bs)
    # sql.function/a passes (a match proves it), so its two differences don't move the score.
    assert s["unscored"]["buckets"] == 1 and s["unscored"]["statements"] == 2
    assert s["unscored"]["largest"][0] == {"feature": "sql.function/a", "type": "silent",
                                          "signature": "rows differ", "statements": 2}


def test_summary_section_first():
    v, outs, weights, refs, bs = _sum_fixture()
    text = render_report("s", v, outs, weights, refs)
    assert text.index("## Summary") < text.index("## Crashes") < text.index("## Score")
    section = text.split("## Summary", 1)[1].split("\n## ", 1)[0]
    assert "50.0%" in section and "sql.function" in section and "don't move the score" in section


def test_summary_empty():
    from compat.report import summary
    s = summary(decide([]), [], {}, set(), [])
    assert s["lost"] == 0 and s["lost_by_group"] == [] and s["top_failing"] == []
    assert s["issues"]["buckets"] == 0 and s["unscored"]["largest"] == []


# --- report.json ---

METHOD_TEXT = ("# c\nversion: 1.1\ndate: 2026-11-30\ncontrol_statements: 52296\n"
               "control_matched: 52154\ncontrol_noise: 142\n")


def _rj_fixture(tmp_path):
    v, outs, weights, refs, bs = _sum_fixture()
    crash = o(["sql.function/b"], "crash", sql="SELECT b(0)", file="regress:y")
    crash["reason"] = "server closed the connection"
    app_ok, app_bad = o(["sql.function/a"], "match", file="app:django"), o(["sql.function/a"], "differs", file="app:django")
    outs = outs + [crash, app_ok, app_bad]
    m = tmp_path / "METHOD"
    m.write_text(METHOD_TEXT)
    from compat.report import method_info
    return decide(outs, refs), outs, weights, refs, method_info(m)


def test_report_json_has_the_report_numbers(tmp_path):
    from compat.report import coverage, report_data, score
    v, outs, weights, refs, method = _rj_fixture(tmp_path)
    d = report_data("pg_duckdb.release", v, outs, weights, refs, method, pins=[{"name": "pg_duckdb", "image": "x@sha256:1"}])
    assert d["subject"] == "pg_duckdb.release"
    assert d["method"] == {"version": "1.1", "date": "2026-11-30"}
    assert d["control"] == {"statements": 52296, "matched": 52154, "noise": 142}
    assert d["score"] == score(v, weights, refs)
    t, c, w = coverage(v, weights, refs)
    assert d["coverage"] == {"tested": t, "claimed": c, "weighted": w}
    assert d["counts"]["crash"] == 1 and sum(d["counts"].values()) == len(outs)
    assert d["crashes"] == [{"file": "regress:y", "line": 3, "sql": "SELECT b(0)", "reason": "server closed the connection"}]
    assert d["apps"] == [{"id": "app:django", "name": "Django", "share": 0.5, "statements": 2}]
    assert d["postgres_version"] == "17.12"
    assert d["pins"] == [{"name": "pg_duckdb", "image": "x@sha256:1"}]
    assert isinstance(d["scope"], list)


def test_report_json_carries_the_summary(tmp_path):
    from compat import buckets
    from compat.report import report_data, summary
    v, outs, weights, refs, method = _rj_fixture(tmp_path)
    d = report_data("pg_duckdb.release", v, outs, weights, refs, method, pins=[])
    bs = buckets.build(outs, v.passed, set(v.failed), weights)
    assert d["summary"] == summary(v, outs, weights, refs, bs)


def test_pins_from_compose(tmp_path):
    from compat.report import pins_from_compose
    c = tmp_path / "compose.yml"
    c.write_text("x-pg: &pg\n  image: postgres:17.12@sha256:aa\nservices:\n  pg_duckdb_a: *pg\n  pg_duckdb_a2: *pg\n"
                 "  pg_duckdb:\n    image: pgduckdb/pgduckdb:17-v1.2.2@sha256:bb\n")
    assert pins_from_compose("pg_duckdb.release", c) == [
        {"name": "pg_duckdb", "image": "pgduckdb/pgduckdb:17-v1.2.2@sha256:bb"},
        {"name": "PostgreSQL", "image": "postgres:17.12@sha256:aa"}]
    assert pins_from_compose("pg_duckdb.release", tmp_path / "missing.yml") == []


def test_summary_names_the_test_suites_that_hit_issues():
    from compat.report import _summary_section, summary
    v, outs, weights, refs, bs = _sum_fixture()
    outs = outs + [{"file": "app:django", "line": 1, "outcome": "match", "refs": []},
                   {"file": "app:pgdump", "line": 1, "outcome": "match", "refs": []}]
    s = summary(v, outs, weights, refs, bs)
    assert s["issues"]["test_suites"] == ["Django", "pg_dump"]
    text = "\n".join(_summary_section(s))
    assert "The Django and pg_dump test suites hit 0 issues." in text
    assert "Application traffic" not in text


def test_summary_says_when_no_test_suite_ran():
    from compat.report import _summary_section, summary
    v, outs, weights, refs, bs = _sum_fixture()
    s = summary(v, outs, weights, refs, bs)
    assert s["issues"]["test_suites"] == []
    assert "No test application's statements were captured." in "\n".join(_summary_section(s))


def test_suite_names_read_as_a_list():
    from compat.report import suites_phrase
    assert suites_phrase(["Django"]) == "The Django test suite"
    assert suites_phrase(["Django", "psycopg"]) == "The Django and psycopg test suites"
    assert suites_phrase(["Django", "psycopg", "pg_dump"]) == "The Django, psycopg and pg_dump test suites"


def test_bucket_impact_rule_names_test_applications():
    from compat.report import _buckets_section
    text = "\n".join(_buckets_section([]))
    assert "a statement one of the test applications sent" in text and "application traffic" not in text


def test_summary_names_test_suites_largest_first():
    from compat.report import summary
    v, outs, weights, refs, bs = _sum_fixture()
    outs = outs + [{"file": "app:django", "line": 1, "outcome": "match", "refs": []}] + \
        [{"file": "app:psycopg", "line": n, "outcome": "match", "refs": []} for n in range(3)]
    assert summary(v, outs, weights, refs, bs)["issues"]["test_suites"] == ["psycopg", "Django"]


def test_report_json_counts_each_group():
    from compat.report import report_data
    v, outs, weights, refs, bs = _sum_fixture()
    d = report_data("pg_duckdb.release", v, outs, weights, refs, {"version": "1.1", "date": "2026-11-30"}, pins=[],
                    inventory_total=7)
    assert d["inventory_total"] == 7
    assert d["groups"] == [{"key": "sql.function", "members": 2, "match": 1, "differ": 1},
                           {"key": "sql.type", "members": 1, "match": 0, "differ": 1}]
    assert sum(g["match"] + g["differ"] for g in d["groups"]) == d["coverage"]["tested"]


def _iso(result, code=None, runs=None):
    x = o(["sql.function/abs"], "drift" if result == "knock_on" else "differs")
    x["isolated"] = {"result": result, "why": "w", "setup": 0, "copied": []}
    if code:
        x["isolated"]["code"] = code
    if runs:
        x["isolated"]["runs"] = [{"result": r} for r in runs]
    return x


def test_report_counts_isolated_results_by_code():
    from compat.report import report_data
    outs = [_iso("knock_on", runs=["knock_on", "knock_on"]), _iso("knock_on", runs=["knock_on", "knock_on"]),
            _iso("root", runs=["root", "root"]),
            _iso("unverified", "setup_failed", runs=["unverified", "unverified"]),
            _iso("unverified", "setup_failed", runs=["unverified", "unverified"]),
            _iso("unverified", "runs_disagree", runs=["root", "knock_on"]),
            o(["sql.function/abs"], "match")]
    data = report_data("s", decide(outs), outs, {}, set(), {}, pins=[])
    assert data["isolated"] == {"knock_on": 2, "root": 1, "unverified": 3,
                                "unverified_by": {"runs_disagree": 1, "setup_failed": 2},
                                "agreement": {"same": 5, "candidates": 6}}
    assert data["provenance"] is None
    text = render_report("s", decide(outs), outs, {}, set())
    assert "Checked alone: 2 knock-ons, 1 root, 3 unverified." in text
    assert "| runs_disagree | 1 |" in text and "| setup_failed | 2 |" in text


def test_report_refuses_an_edited_ledger(tmp_path):
    import pytest
    from compat import provenance, report
    d = tmp_path / "s"
    d.mkdir()
    (d / "outcomes.jsonl").write_text("{}\n")
    provenance.record(tmp_path, "s", "isolate")
    (d / "outcomes.jsonl").write_text("{} \n")
    with pytest.raises(SystemExit, match="isolate"):
        report.main(["s", str(tmp_path / "out"), str(tmp_path)])


def test_report_without_provenance_warns(tmp_path, capsys):
    from compat import report
    d = tmp_path / "s"
    d.mkdir()
    (d / "outcomes.jsonl").write_text("{}\n")
    assert report.checked_provenance(tmp_path, "s") is None
    assert "no provenance" in capsys.readouterr().err
