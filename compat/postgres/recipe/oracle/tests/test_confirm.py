"""oracle confirm: each bucket's isolated check, once per round; synthetic
ledgers and a fake runner, so no database is needed."""
import json
from types import SimpleNamespace

import pytest

from compat import confirm
from compat.replay import answer_key

A = {"sqlstate": None, "error": None, "cols": [["x", "integer"]], "rows": [["1"]], "nrows": 1}
B = {"sqlstate": None, "error": None, "cols": [["x", "integer"]], "rows": [["2"]], "nrows": 1}
ERR = {"sqlstate": "XX000", "error": "boom", "cols": None, "rows": None, "nrows": None}


def line(sql, outcome="differs", result="root", n_line=1):
    return {"file": "f", "line": n_line, "sql": sql, "outcome": outcome, "reason": "different rows",
            "a": A, "b": B, "akey": answer_key(A, False), "refs": ["sql.function/abs"],
            "reads": [], "writes": [], "creates": [], "uses": [], "session": False, "txn": None,
            "isolated": {"result": result, "why": ""}}


def bucket(bid, positions, rep, sql, type_="silent", signature="rows differ"):
    return {"id": bid, "type": type_, "signature": signature, "positions": positions,
            "representative": {"file": "f", "line": 1, "sql": sql, "n": rep}}


def setup(tmp_path, lines, bs):
    ledger, reports = tmp_path / "ledger", tmp_path / "reports"
    (ledger / "s").mkdir(parents=True)
    (ledger / "s" / "outcomes.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    reports.mkdir()
    (reports / "buckets.json").write_text(json.dumps({"subject": "s", "buckets": bs}))
    files = [SimpleNamespace(statements=[SimpleNamespace(sql=x["sql"], file="f", line=1) for x in lines],
                             shared_db=False)]
    return ledger, reports, files


def fake(a=A, a2=A, b=B, error=None):
    def run(subject, setup, target, inputs, timeout_ms=30000, sql=None, roles=()):
        return {"a": a, "a2": a2, "b": b, "error": error, "copied": [], "setup": len(setup)}
    return run


def test_a_bucket_that_reproduces_every_round_is_ten_of_ten(tmp_path):
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [bucket("b1", [0], 0, "SELECT 1")])
    for _ in range(10):
        confirm.run_round("s", ledger, reports, run=fake(), files=files)
    assert confirm.tally("s", ledger)["b1"] == {"confirmed": 10, "runs": 10, "statement": "f:1", "misses": []}


def test_a_different_failure_is_a_miss():
    ok, why = confirm.reproduces(line("SELECT 1"), bucket("b1", [0], 0, "SELECT 1"),
                                 {"a": A, "a2": A, "b": ERR, "error": None})
    assert not ok and why.startswith("the product failed differently: ")


def test_a_crash_bucket_reproduces_when_the_connection_drops():
    crash = bucket("c1", [0], 0, "SELECT 1", type_="crash", signature="None / None: ")
    assert confirm.reproduces(line("SELECT 1", outcome="crash"), crash,
                              {"a": A, "a2": A, "error": "the product's connection dropped: server closed"}) == (True, "")


def test_postgres_changing_its_answer_is_a_miss():
    other = dict(A, rows=[["9"]])
    assert confirm.reproduces(line("SELECT 1"), bucket("b1", [0], 0, "SELECT 1"),
                              {"a": other, "a2": other, "b": B, "error": None}) == (False, "PostgreSQL's answer changed")


def test_postgres_disagreeing_with_itself_is_a_miss():
    assert confirm.reproduces(line("SELECT 1"), bucket("b1", [0], 0, "SELECT 1"),
                              {"a": A, "a2": B, "b": B, "error": None}) == (False, "PostgreSQL disagreed with itself")


def test_pick_is_the_representative():
    # no fallback to another member: the example shown is the statement rerun
    lines = [line("SELECT 1", result="unverified"), line("SELECT 2", result="root")]
    assert confirm.pick(bucket("b1", [0, 1], 0, "SELECT 1"), lines) == 0


def test_unverified_buckets_are_not_confirmed(tmp_path):
    lines = [line("SELECT 1"), line("SELECT 2", result="unverified")]
    bs = [bucket("b1", [0], 0, "SELECT 1"), dict(bucket("b2", [1], 1, "SELECT 2"), unverified=True)]
    ledger, reports, files = setup(tmp_path, lines, bs)
    ran = []

    def run(subject, setup, target, inputs, timeout_ms=30000, sql=None, roles=()):
        ran.append(target.sql)
        return fake()(subject, setup, target, inputs)

    confirm.run_round("s", ledger, reports, run=run, files=files)
    assert ran == ["SELECT 1"]


def test_round_completes_without_unverified_buckets(tmp_path):
    lines = [line("SELECT 1"), line("SELECT 2", result="unverified")]
    bs = [bucket("b1", [0], 0, "SELECT 1"), dict(bucket("b2", [1], 1, "SELECT 2"), unverified=True)]
    ledger, reports, files = setup(tmp_path, lines, bs)
    confirm.run_round("s", ledger, reports, run=fake(), files=files)
    assert confirm.complete_rounds("s", ledger, reports) == 1


def test_a_stopped_round_resumes_without_doubling(tmp_path):
    lines = [line("SELECT 1"), line("SELECT 2")]
    bs = [bucket("b1", [0], 0, "SELECT 1"), bucket("b2", [1], 1, "SELECT 2")]
    ledger, reports, files = setup(tmp_path, lines, bs)
    calls = []

    def flaky(*args, **kw):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("docker went away")
        return fake()(*args, **kw)
    with pytest.raises(RuntimeError):
        confirm.run_round("s", ledger, reports, run=flaky, files=files)
    assert confirm.run_round("s", ledger, reports, run=fake(), files=files) == 1
    got = [json.loads(x)["id"] for x in (ledger / "s" / "confirm" / "round-1.jsonl").read_text().splitlines()]
    assert sorted(got) == ["b1", "b2"]
    assert confirm.run_round("s", ledger, reports, run=fake(), files=files) == 2


def test_a_bucket_whose_position_moved_is_refused(tmp_path):
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [bucket("b1", [0], 0, "SELECT 999")])
    with pytest.raises(SystemExit, match="b1"):
        confirm.run_round("s", ledger, reports, run=fake(), files=files)


def test_tally_records_misses_with_their_round(tmp_path):
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [bucket("b1", [0], 0, "SELECT 1")])
    confirm.run_round("s", ledger, reports, run=fake(), files=files)
    confirm.run_round("s", ledger, reports, run=fake(b=A), files=files)  # the product now matches
    t = confirm.tally("s", ledger)["b1"]
    assert (t["confirmed"], t["runs"]) == (1, 2)
    assert t["misses"] == [{"round": 2, "why": "the product matched PostgreSQL"}]


def test_a_statement_without_a_line_is_named_by_its_file(tmp_path):
    ledger, reports, files = setup(tmp_path, [dict(line("SELECT 1"), line=None)],
                                   [dict(bucket("b1", [0], 0, "SELECT 1"),
                                         representative={"file": "f", "line": None, "sql": "SELECT 1", "n": 0})])
    confirm.run_round("s", ledger, reports, run=fake(), files=files)
    assert confirm.tally("s", ledger)["b1"]["statement"] == "f"


def test_reproducing_one_bucket_prints_it(tmp_path, capsys):
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [bucket("b1", [0], 0, "SELECT 1")])
    assert confirm.reproduce("s", "b1", ledger, reports, run=fake(), files=files) is True
    out = capsys.readouterr().out
    assert "-- statement (f:1)\nSELECT 1;" in out and out.rstrip().endswith("-- reproduces")
    with pytest.raises(SystemExit, match="no bucket nope"):
        confirm.reproduce("s", "nope", ledger, reports, run=fake(), files=files)


def test_buckets_without_positions_ask_for_a_new_report(tmp_path):
    old = bucket("b1", [0], 0, "SELECT 1")
    del old["positions"], old["representative"]["n"]  # written before buckets recorded positions
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [old])
    with pytest.raises(SystemExit, match="rerun oracle report"):
        confirm.run_round("s", ledger, reports, run=fake(), files=files)


CRASH = bucket("c1", [0], 0, "SELECT 1", type_="crash", signature="None / None: ")


def test_a_crash_during_setup_doesnt_confirm_a_crash_bucket():
    # a and a2 never ran: the statement itself didn't run, so nothing reproduced
    ok, why = confirm.reproduces(line("SELECT 1", outcome="crash"), CRASH,
                                 {"a": None, "a2": None, "error": "the product's connection dropped: setup"})
    assert not ok and "didn't reach the statement" in why


def test_a_crash_while_copying_doesnt_confirm_a_crash_bucket():
    ok, _ = confirm.reproduces(line("SELECT 1", outcome="crash"), CRASH,
                               {"a": A, "a2": A, "error": "the product's connection dropped while copying t: boom"})
    assert not ok


def test_a_crash_confirms_only_when_postgres_still_gives_its_answer():
    other = dict(A, rows=[["9"]])
    ok, why = confirm.reproduces(line("SELECT 1", outcome="crash"), CRASH,
                                 {"a": other, "a2": other, "error": "the product's connection dropped: x"})
    assert (ok, why) == (False, "PostgreSQL's answer changed")
    assert confirm.reproduces(line("SELECT 1", outcome="crash"), CRASH,
                              {"a": A, "a2": A, "error": "the product's connection dropped: x"}) == (True, "")


def test_a_picked_member_that_no_longer_fits_its_bucket_is_refused(tmp_path):
    # the representative's ledger line is now a match
    lines = [dict(line("SELECT 1"), outcome="match", reason="", b=A)]
    ledger, reports, files = setup(tmp_path, lines, [bucket("b1", [0], 0, "SELECT 1")])
    with pytest.raises(SystemExit, match="b1"):
        confirm.run_round("s", ledger, reports, run=fake(), files=files)


def test_rounds_for_another_report_are_refused(tmp_path):
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [bucket("b1", [0], 0, "SELECT 1")])
    confirm.run_round("s", ledger, reports, run=fake(), files=files)
    (reports / "buckets.json").write_text(json.dumps({"subject": "s", "buckets": [bucket("b1", [0], 0, "SELECT 1"),
                                                                                  bucket("b2", [0], 0, "SELECT 1")]}))
    with pytest.raises(SystemExit, match="older report"):
        confirm.run_round("s", ledger, reports, run=fake(), files=files)


def test_complete_rounds_are_counted(tmp_path):
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [bucket("b1", [0], 0, "SELECT 1")])
    assert confirm.complete_rounds("s", ledger, reports) == 0
    confirm.run_round("s", ledger, reports, run=fake(), files=files)
    confirm.run_round("s", ledger, reports, run=fake(), files=files)
    assert confirm.complete_rounds("s", ledger, reports) == 2


def test_a_line_cut_off_mid_write_is_ignored(tmp_path):
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [bucket("b1", [0], 0, "SELECT 1")])
    confirm.run_round("s", ledger, reports, run=fake(), files=files)
    p = ledger / "s" / "confirm" / "round-1.jsonl"
    p.write_text(p.read_text() + '{"id": "b1", "repro')  # a stop mid-write
    assert confirm.tally("s", ledger)["b1"]["runs"] == 1


def test_a_rerun_signature_matches_the_ledger_s_shortened_answers():
    # A fresh run's answers aren't shortened: no nrows, every row. The ledger's
    # signature came from shortened answers, so the rerun must use them too.
    rows_line = dict(line("SELECT g"), a=dict(A, rows=[], nrows=0), b=dict(B, rows=[["{}"]], nrows=1))
    rows_line["akey"] = answer_key(dict(A, rows=[], nrows=0), False)
    fresh_a = {"sqlstate": None, "error": None, "cols": [["x", "integer"]], "rows": []}
    fresh_b = {"sqlstate": None, "error": None, "cols": [["x", "integer"]], "rows": [["{}"]]}
    count = bucket("g1", [0], 0, "SELECT g", signature="row count differs")
    assert confirm.reproduces(rows_line, count, {"a": fresh_a, "a2": fresh_a, "b": fresh_b, "error": None}) == (True, "")


def stored_case(before, after):
    """_once on a write proven by its stored rows, with a fake table check
    that answers `before` for the setup alone and `after` with the write."""
    from compat import alone
    lines = [dict(line("INSERT INTO t VALUES (1)"), isolated={"result": "root", "why": "", "stored": "public.t"})]
    stmts = [SimpleNamespace(sql=lines[0]["sql"], file="f", line=1)]
    calls = []

    def stored(subject, setup, table, timeout_ms=30000):
        calls.append(table)
        return after if setup and setup[-1] is stmts[0] else before

    def run(*a, **k):
        raise AssertionError("a stored-row confirmation doesn't compare answers")

    n, idx, out, ok, why = confirm._once("s", lines, stmts, [False], alone._index(lines),
                                         bucket("b1", [0], 0, lines[0]["sql"]), run, stored=stored)
    assert calls == ["public.t", "public.t"]
    assert out == {"stored": {"before": before, "after": after}}
    return ok, why


def test_stored_confirmation_reproduces():
    assert stored_case(False, True) == (True, "")


def test_stored_confirmation_same_rows():
    assert stored_case(False, False) == (False, "the product stored the same rows")


def test_stored_confirmation_already_differed():
    assert stored_case(True, True) == (False, "the table already differed before the write")


def test_stored_confirmation_cant_tell():
    assert stored_case(None, True) == (False, "couldn't compare the stored rows")
    assert stored_case(False, None) == (False, "couldn't compare the stored rows")


# --- Rounds by number, for rounds that run in parallel ---

def _two(tmp_path):
    lines = [line("SELECT 1"), line("SELECT 2")]
    bs = [bucket("b1", [0], 0, "SELECT 1"), bucket("b2", [1], 1, "SELECT 2")]
    return setup(tmp_path, lines, bs)


def _ids(ledger, n):
    return sorted(json.loads(x)["id"] for x in (ledger / "s" / "confirm" / f"round-{n}.jsonl").read_text().splitlines())


def test_round_n_runs_that_round(tmp_path):
    ledger, reports, files = _two(tmp_path)
    assert confirm.run_round("s", ledger, reports, run=fake(), files=files, number=3) == 3
    assert sorted(p.name for p in (ledger / "s" / "confirm").glob("round-*")) == ["round-3.jsonl"]


def test_round_n_refuses_a_complete_round(tmp_path):
    ledger, reports, files = _two(tmp_path)
    confirm.run_round("s", ledger, reports, run=fake(), files=files, number=3)
    with pytest.raises(SystemExit, match="round 3 is complete"):
        confirm.run_round("s", ledger, reports, run=fake(), files=files, number=3)


def test_round_n_resumes_an_incomplete_round(tmp_path):
    ledger, reports, files = _two(tmp_path)
    d = ledger / "s" / "confirm"
    confirm._check_fingerprint("s", ledger, reports)
    (d / "round-3.jsonl").write_text(json.dumps({"id": "b1", "n": 0, "statement": "f:1", "reproduced": True,
                                                 "why": ""}) + "\n")
    ran = []

    def run(subject, setup, target, *a, **k):
        ran.append(target.sql)
        return fake()(subject, setup, target, *a, **k)
    confirm.run_round("s", ledger, reports, run=run, files=files, number=3)
    assert ran == ["SELECT 2"]
    assert _ids(ledger, 3) == ["b1", "b2"]


def test_round_n_takes_a_lock(tmp_path):
    ledger, reports, files = _two(tmp_path)
    d = ledger / "s" / "confirm"
    d.mkdir(parents=True)
    (d / "round-3.lock").write_text("")
    with pytest.raises(SystemExit, match="round 3 is running"):
        confirm.run_round("s", ledger, reports, run=fake(), files=files, number=3)
    assert not (d / "round-3.jsonl").exists()


def test_round_n_removes_its_lock(tmp_path):
    ledger, reports, files = _two(tmp_path)
    confirm.run_round("s", ledger, reports, run=fake(), files=files, number=2)
    assert not (ledger / "s" / "confirm" / "round-2.lock").exists()


def test_missing_lists_incomplete_rounds(tmp_path):
    ledger, reports, files = _two(tmp_path)
    for n in (1, 3):
        confirm.run_round("s", ledger, reports, run=fake(), files=files, number=n)
    (ledger / "s" / "confirm" / "round-4.jsonl").write_text(
        json.dumps({"id": "b1", "n": 0, "statement": "f:1", "reproduced": True, "why": ""}) + "\n")
    assert confirm.missing("s", ledger, reports, 4) == [2, 4]


def test_the_pool_reaches_run_alone(tmp_path):
    ledger, reports, files = _two(tmp_path)
    pool, seen = object(), []

    def run(subject, setup, target, inputs, timeout_ms=30000, sql=None, roles=(), pool=None):
        seen.append(pool)
        return fake()(subject, setup, target, inputs)
    confirm.run_round("s", ledger, reports, run=run, files=files, number=1, pool=pool)
    assert seen == [pool, pool]
