"""Every scored difference in exactly one bucket, with a type, an impact tier
and a score; synthetic ledger lines only."""
import hashlib
import random

import pytest

from compat.buckets import SEVERITY, build, feature, impact, kind, normalize, scored, signature


def L(outcome, a=None, b=None, reason="", refs=("sql.function/abs",), file="regress:x", line=1,
      rule=None, isolated=None, sql="SELECT 1"):
    x = {"outcome": outcome, "a": a or {"sqlstate": None, "error": None, "cols": [["x", "integer"]], "rows": [["1"]], "nrows": 1},
         "b": b or {"sqlstate": None, "error": None, "cols": [["x", "integer"]], "rows": [["2"]], "nrows": 1},
         "reason": reason, "refs": list(refs), "file": file, "line": line, "sql": sql}
    if rule:
        x["rule"] = rule
    if isolated is not None:
        x["isolated"] = isolated
    return x


def err(state, msg="boom"):
    return {"sqlstate": state, "error": msg, "cols": None, "rows": None, "nrows": None}


def test_kind_rules():
    assert kind(L("crash")) == "crash"
    assert kind(L("refused", b=err("0A000"))) == "refused"
    assert kind(L("differs", reason="different column types, same values")) == "type"
    assert kind(L("differs", b=err("XX000"))) == "wrong_error"
    assert kind(L("differs", a=err("22012"), b=err("XX000"))) == "wrong_error"
    assert kind(L("differs", a=err("22012"))) == "wrong_error"
    assert kind(L("differs")) == "silent"
    assert kind(L("drift")) is None
    assert kind(L("match")) is None


def test_documented_refusal_is_refused_and_flagged():
    x = L("documented", b=err("0A000", "not supported"), rule="no-cursors")
    assert kind(x) == "refused"
    [bk] = build([x], set(), set(), {})
    assert bk["type"] == "refused" and bk["documented"] is True
    y = L("documented", b=err("XX000", "feature not yet supported"), rule="r")
    assert kind(y) == "refused"


def test_messages_normalize():
    assert normalize('relation "t1" does not exist') == normalize('relation "t2" does not exist')
    assert normalize("syntax error at character 15") == normalize("syntax error at character 22")
    assert normalize("value 'abc' is bad") == normalize("value 'xyz'  is   bad")
    assert normalize(None) == ""


def test_signature_shapes():
    assert signature(L("differs", a=err("22012"), b=err("XX000", 'relation "t9" missing')), "wrong_error") \
        == '22012 / XX000: relation "<name>" missing'
    assert signature(L("differs", b={"sqlstate": None, "error": None, "cols": [["x", "integer"]], "rows": [["1"], ["2"]], "nrows": 2}),
                     "silent") == "row count differs"
    assert signature(L("differs", b={"sqlstate": None, "error": None, "cols": [["x", "integer"]], "rows": [[None]], "nrows": 1}),
                     "silent") == "NULL on one side"
    assert signature(L("differs"), "silent") == "rows differ"
    assert signature(L("differs", b={"sqlstate": None, "error": None, "cols": [["x", "bigint"]], "rows": [["1"]], "nrows": 1}),
                     "type") == "integer -> bigint"


def test_feature_blame():
    assert feature(L("differs", refs=["sql.function/abs"]), set()) == "sql.function/abs"
    assert feature(L("differs", refs=["x", "y"]), set()) == "x|y"
    refs = ["sql.command/SELECT", "sql.function/power", "sql.syntax/typecast"]
    assert feature(L("differs", refs=refs), set(refs)) == "sql.function/power"
    assert feature(L("differs", refs=["sql.syntax/typecast", "sql.command/SELECT"]),
                   {"sql.syntax/typecast", "sql.command/SELECT"}) == "sql.syntax/typecast"
    assert feature(L("differs", refs=[]), set()) == "unattributed"


def test_scored_follows_the_verdict():
    assert scored("sql.function/abs", {"sql.function/abs"}) is True
    assert scored("a|b", {"b"}) is True
    assert scored("sql.function/power", set()) is False


def test_impact_tiers():
    m = [L("differs")]
    assert impact(m, "f", {"f": 0.1}) == 10
    assert impact(m, "f", {"f": 0.0999}) == 5
    assert impact(m, "f", {"f": 0.0101}) == 5
    assert impact(m, "f", {"f": 0.01}) == 1
    assert impact(m, "f", {}) == 1
    assert impact([L("differs", file="app:django")], "f", {"f": 0.01}) == 10
    assert impact(m, "f|g", {"f": 0.01, "g": 0.2}) == 10


def test_score_and_order():
    refused_app = L("refused", b=err("0A000"), refs=["r"], file="app:django")
    silent_low = L("differs", refs=["s1"])
    silent_mid = L("differs", refs=["s2"])
    bs = build([silent_low, refused_app, silent_mid], set(), set(), {"r": 0.01, "s1": 0.01, "s2": 0.05})
    assert [(b["feature"], b["score"]) for b in bs] == [("s2", 20), ("r", 10), ("s1", 4)]
    assert [b["rank"] for b in bs] == [1, 2, 3]
    assert SEVERITY == {"crash": 5, "silent": 4, "wrong_error": 3, "type": 2, "refused": 1}
    # Equal scores: application members, then members, then the key.
    a = [L("differs", refs=["a"], line=i) for i in range(3)]
    b = [L("differs", refs=["b"], line=10 + i) for i in range(2)] + [L("differs", refs=["b"], file="app:x", line=99)]
    c = [L("differs", refs=["c"], line=20)]
    bs = build(c + b + a, set(), set(), {"a": 0.05, "b": 0.05, "c": 0.05})
    assert [x["feature"] for x in bs] == ["b", "a", "c"]


def _mixed(n=50):
    out = []
    for i in range(n):
        o = ["differs", "refused", "crash", "documented", "drift", "match"][i % 6]
        b = err("0A000") if o in ("refused", "documented") else (err("XX000", f'relation "t{i}"') if i % 4 == 0 else None)
        out.append(L(o, b=b, refs=[f"sql.function/f{i % 7}"], line=i, rule="r" if o == "documented" else None,
                     file="app:django" if i % 5 == 0 else "regress:x"))
    return out


def test_every_line_in_exactly_one_bucket():
    lines = _mixed()
    bs = build(lines, set(), set(), {})
    bucketable = [x for x in lines if kind(x)]
    assert sum(b["members"] for b in bs) == len(bucketable)
    locs = [loc for b in bs for loc in b["locations"]]
    assert sorted(locs) == sorted(f"{x['file']}:{x['line']}" for x in bucketable)


def test_input_order_does_not_matter():
    lines = _mixed()
    shuffled = lines[:]
    random.Random(7).shuffle(shuffled)

    def order_free(bs):  # positions index the input, so they follow its order by design
        out = []
        for b in bs:
            b = {k: v for k, v in b.items() if k != "positions"}
            b["representative"] = {k: v for k, v in b["representative"].items() if k != "n"}
            out.append(b)
        return out
    a, s = build(lines, set(), set(), {}), build(shuffled, set(), set(), {})
    assert order_free(a) == order_free(s)
    # Each position still names its own member, whatever the order.
    for bs, src in ((a, lines), (s, shuffled)):
        for b in bs:
            assert sorted(f"{src[n]['file']}:{src[n]['line']}" for n in b["positions"]) == sorted(b["locations"])


def test_representative_prefers_smallest_setup():
    m = [L("differs", line=1, isolated={"result": "root", "setup": 9}),
         L("differs", line=2, isolated={"result": "root", "setup": 2}),
         L("differs", line=3)]
    [bk] = build(m, set(), set(), {})
    assert bk["representative"]["line"] == 2
    [bk] = build([L("differs", line=5), L("differs", line=3)], set(), set(), {})
    assert bk["representative"]["line"] == 3


def test_bucket_fields():
    [bk] = build([L("differs", refs=["sql.function/abs"], file="app:django", line=4)], set(), {"sql.function/abs"}, {})
    assert set(bk) >= {"rank", "score", "severity", "impact", "type", "documented", "feature", "scored", "signature",
                       "members", "app_members", "representative", "locations"}
    assert bk["scored"] is True and bk["app_members"] == 1
    r = bk["representative"]
    assert (r["file"], r["line"], r["sql"]) == ("app:django", 4, "SELECT 1")
    assert {"postgres", "product"} <= set(r)


def test_type_signature_names_only_the_columns_that_differ():
    # varchar returned as text is one cause, whatever columns sit beside it.
    def t(a_cols, b_cols):
        side = lambda cols: {"sqlstate": None, "error": None, "cols": [[f"c{i}", c] for i, c in enumerate(cols)],
                             "rows": [["1"] * len(cols)], "nrows": 1}
        return L("differs", a=side(a_cols), b=side(b_cols), reason="different column types, same values")
    two = t(["integer", "character varying"], ["integer", "text"])
    three = t(["integer", "character varying", "integer"], ["integer", "text", "integer"])
    assert signature(two, "type") == signature(three, "type") == "character varying -> text"
    assert signature(t(["numeric", "integer"], ["bigint", "text"]), "type") == "numeric -> bigint, integer -> text"
    assert len(build([two, three], set(), set(), {})) == 1
    both = t(["character varying", "character varying"], ["text", "text"])
    assert signature(both, "type") == "character varying -> text"


# --- Hybrid key (2026-11-30): by signature when it names the cause ---

def test_a_named_cause_is_one_bucket_across_features():
    m = [L("differs", b=err("XX000", 'Conversion Error: "x" to INT'), refs=["sql.function/a"], line=1),
         L("differs", b=err("XX000", 'Conversion Error: "y" to INT'), refs=["sql.function/b"], line=2),
         L("differs", b=err("XX000", 'Conversion Error: "z" to INT'), refs=["sql.function/b"], line=3)]
    [bk] = build(m, set(), {"sql.function/a"}, {"sql.function/a": 0.01, "sql.function/b": 0.05})
    assert bk["members"] == 3
    assert bk["features"] == ["sql.function/a", "sql.function/b"]
    assert bk["feature"] == "sql.function/b"          # the one most of its statements blame
    assert bk["scored"] is True                       # any of its features fails
    assert bk["impact"] == 5                          # the highest weight among them


def test_silent_answers_and_crashes_split_by_feature():
    silent = [L("differs", refs=["sql.function/avg"], line=1), L("differs", refs=["sql.function/ln"], line=2)]
    crash = [L("crash", b=err(None, "server closed the connection"), refs=["sql.function/x"], line=3),
             L("crash", b=err(None, "server closed the connection"), refs=["sql.function/y"], line=4)]
    bs = build(silent + crash, set(), set(), {})
    assert sorted((b["type"], b["feature"]) for b in bs) == [
        ("crash", "sql.function/x"), ("crash", "sql.function/y"),
        ("silent", "sql.function/avg"), ("silent", "sql.function/ln")]
    assert all(b["features"] == [b["feature"]] for b in bs)


def test_feature_ties_break_by_name():
    m = [L("refused", b=err("0A000", "nope"), refs=["sql.function/b"], line=1),
         L("refused", b=err("0A000", "nope"), refs=["sql.function/a"], line=2)]
    [bk] = build(m, set(), set(), {})
    assert bk["feature"] == "sql.function/a"


def test_bucket_ids_are_stable():
    lines = _mixed()
    a = build(lines, set(), set(), {})
    b = build(list(reversed(lines)), set(), set(), {})
    assert [x["id"] for x in a] == [x["id"] for x in b]
    assert len({x["id"] for x in a}) == len(a)
    assert all(len(x["id"]) == 10 and int(x["id"], 16) >= 0 for x in a)
    one = build([L("differs", refs=["sql.function/abs"])], set(), set(), {})[0]["id"]
    assert one == build([L("differs", refs=["sql.function/abs"], line=9)], set(), set(), {})[0]["id"]
    assert one != build([L("differs", refs=["sql.function/ln"])], set(), set(), {})[0]["id"]


def test_representative_carries_both_answers():
    [bk] = build([L("differs", b=err("XX000", "boom"))], set(), set(), {})
    assert bk["representative"]["postgres"] == '[["1"]]'
    assert bk["representative"]["product"] == "ERROR XX000: boom"
    t = L("differs", reason="different column types, same values",
          b={"sqlstate": None, "error": None, "cols": [["x", "bigint"]], "rows": [["1"]], "nrows": 1})
    t["a"]["rows"] = [["1"]]
    [bk] = build([t], set(), set(), {})
    assert bk["representative"]["postgres"] == '[["1"]] (integer)'
    assert bk["representative"]["product"] == '[["1"]] (bigint)'


def test_buckets_record_ledger_positions():
    lines = [L("match"), L("differs", line=2, sql="SELECT 2"), L("differs", line=2, sql="SELECT 3")]
    b = build(lines, set(), {"sql.function/abs"}, {})[0]
    assert b["positions"] == [1, 2]
    assert b["representative"]["n"] in (1, 2)
    assert lines[b["representative"]["n"]]["sql"] == b["representative"]["sql"]


def test_positions_leave_bucket_ids_unchanged():
    assert build([L("differs")], set(), {"sql.function/abs"}, {})[0]["id"] == "41d6bc4d18"  # fix C: silent and crash keys include the statement shape


def test_unverified_lines_group_apart_from_roots():
    lines = [L("differs", line=1, isolated={"result": "root", "setup": 0}),
             L("differs", line=2, isolated={"result": "unverified", "setup": 0})]
    bs = build(lines, set(), {"sql.function/abs"}, {})
    assert sorted(b["unverified"] for b in bs) == [False, True]


def test_a_bucket_without_unverified_lines_keeps_its_id():
    bs = build([L("differs", b=err("XX000"), isolated={"result": "root", "setup": 0})], set(), {"sql.function/abs"}, {})
    old_key = "\x1f".join(["wrong_error", "False", "", "None / XX000: boom"])
    assert bs[0]["id"] == hashlib.sha256(old_key.encode()).hexdigest()[:10]


def test_shape():
    from compat.buckets import shape
    assert shape({"sql": "DELETE FROM t", "reads": ["public.t"]}) == "delete"
    assert shape({"sql": "SELECT relname FROM pg_class", "reads": ["pg_catalog.pg_class"]}) == "select/catalog"
    assert shape({"sql": "SELECT * FROM t", "reads": ["public.t"]}) == "select"
    assert shape({"sql": "SELEC oops", "reads": []}) == "unparsed"


def test_catalog_query_and_delete_never_share_a_silent_bucket():
    lines = [L("differs", sql="SELECT relname FROM pg_class", line=1),
             L("differs", sql="DELETE FROM t RETURNING a", line=2)]
    lines[0]["reads"], lines[1]["reads"] = ["pg_catalog.pg_class"], ["public.t"]
    bs = build(lines, set(), {"sql.function/abs"}, {})
    assert len(bs) == 2
