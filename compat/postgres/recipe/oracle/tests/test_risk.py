"""The risk rollup: issues by customer outcome and by test application."""
from compat import risk

APPS = [{"id": "app:django", "name": "Django", "statements": 10}]


def issue(type_, columns, rank, feature="sql.function/abs", signature="rows differ"):
    return {"type": type_, "columns": columns, "rank": rank, "feature": feature, "signature": signature,
            "members": sum(columns.values())}


def test_columns_split_locations_by_test_application():
    assert risk.columns(["app:django:1", "app:django:2", "regress:x:3"], ["app:django"]) == {
        "app:django": 2, "Other test SQL": 1}


def test_rollup_cells_match_the_issues_in_each_column():
    rows = risk.rollup([issue("silent", {"app:django": 3, "Other test SQL": 1}, rank=1),
                        issue("silent", {"Other test SQL": 2}, rank=2)], APPS)
    data = rows[0]
    assert (data["key"], data["issues"], data["statements"]) == ("data", 2, 6)
    assert [(c["issues"], c["statements"]) for c in data["cells"]] == [(1, 3), (2, 3)]
    assert data["shares"] == [0.3]


def test_rollup_marks_cells_that_are_mostly_type_changes():
    rows = risk.rollup([issue("type", {"app:django": 5}, rank=1, signature="character varying -> text"),
                        issue("wrong_error", {"app:django": 2, "Other test SQL": 4}, rank=2)], APPS)
    app = rows[3]
    assert app["key"] == "app"
    assert [c["mostly_type"] for c in app["cells"]] == [True, False]
    assert app["cells"][0]["parts"] == [{"type": "wrong_error", "label": "Wrong error", "statements": 2},
                                        {"type": "type", "label": "Different type", "statements": 5}]
    assert app["cells"][0]["largest"] == [{"label": "character varying returned as text", "statements": 5},
                                          {"label": "sql.function/abs: wrong error", "statements": 2}]


def test_largest_causes_break_ties_by_rank_and_keep_two():
    rows = risk.rollup([issue("silent", {"Other test SQL": 2}, rank=3, feature="sql.function/c"),
                        issue("silent", {"Other test SQL": 2}, rank=1, feature="sql.function/a"),
                        issue("silent", {"Other test SQL": 2}, rank=2, feature="sql.function/b")], APPS)
    assert [x["label"] for x in rows[0]["cells"][1]["largest"]] == [
        "sql.function/a: silent wrong answer", "sql.function/b: silent wrong answer"]


def test_shares_are_none_without_a_statement_count():
    rows = risk.rollup([issue("silent", {"app:x": 1}, rank=1)], [{"id": "app:x", "name": "X", "statements": 0}])
    assert rows[0]["shares"] == [None]


def test_a_zero_share_is_zero_not_none():
    assert risk.rollup([], APPS)[0]["shares"] == [0.0]


def test_outcome_rows_come_in_outcome_order():
    rows = risk.rollup([], APPS)
    assert [r["key"] for r in rows] == ["data", "outage", "blocker", "app"]
    assert [r["label"] for r in rows] == ["Wrong or lost data", "Outages", "Migration blockers", "App errors"]
    assert rows[0]["meaning"] == "Results are wrong with no error"


def test_outcome_follows_from_the_type():
    assert [risk.outcome(t) for t in ("silent", "crash", "refused", "wrong_error", "type")] == [
        "data", "outage", "blocker", "app", "app"]
