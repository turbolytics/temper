"""Pass 2 part A: raw isolated verdicts written to resumable shard files,
with a fake run_alone so no database is needed."""
import hashlib
import json
from types import SimpleNamespace

import psycopg

from compat import alone
from compat.corpus import Stmt
from compat.replay import answer_key

S = "postgres.reference"
R1 = {"cols": [["n", "int8"]], "rows": [["1"]], "sqlstate": None, "error": None}


def _line(n, outcome):
    return {"file": "f", "line": n, "sql": f"SELECT {n}", "reads": [], "writes": [], "creates": [], "uses": [],
            "session": False, "txn": None, "a": {"sqlstate": None}, "outcome": outcome,
            "akey": answer_key(R1, False)}


OUTCOMES = ["differs", "match", "differs", "documented", "differs", "differs", "match", "differs", "differs", "differs"]


def _ledger(tmp_path, outcomes=OUTCOMES):
    lines = [_line(n + 1, o) for n, o in enumerate(outcomes)]
    d = tmp_path / S
    d.mkdir()
    (d / "outcomes.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lines))
    files = [SimpleNamespace(statements=[Stmt("f", l["line"], l["sql"]) for l in lines], shared_db=False)]
    return files, lines


def _fake(monkeypatch, calls, fail=None):
    def run_alone(subject, setup, target, inputs, timeout_ms=30000, sql=None, roles=(), pool=None):
        calls.append(target.line - 1)
        if fail and target.line - 1 in fail:
            raise fail[target.line - 1]
        return {"a": R1, "a2": R1, "b": R1, "error": None, "code": None, "copied": [], "setup": len(setup)}
    monkeypatch.setattr(alone, "run_alone", run_alone)


def _shard_lines(tmp_path, run, shard):
    p = tmp_path / S / "isolate" / f"run-{run}.shard-{shard}.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines()]


def test_shards_partition_the_candidates(tmp_path):
    _, lines = _ledger(tmp_path)
    cands = alone.candidates(lines)
    assert cands == [0, 2, 3, 4, 5, 7, 8, 9]
    for run in (1, 2):
        shards = [[i for i in cands if alone.shard_of(i, run, 3) == k] for k in range(3)]
        assert sorted(i for s in shards for i in s) == cands


def test_run_two_deals_differently():
    for i in range(9):
        assert alone.shard_of(i, 2, 3) == alone.shard_of(i + 1, 1, 3)


def test_shard_resumes_without_rechecking(tmp_path, monkeypatch):
    files, _ = _ledger(tmp_path)
    calls = []
    _fake(monkeypatch, calls)
    left = alone.isolate_shard(S, files, tmp_path, shard=0, of=3, run=1, limit=1)
    assert left > 0
    assert alone.isolate_shard(S, files, tmp_path, shard=0, of=3, run=1) == 0
    mine = [i for i in alone.candidates(json.loads(l) for l in (tmp_path / S / "outcomes.jsonl").read_text().splitlines())
            if alone.shard_of(i, 1, 3) == 0]
    assert sorted(calls) == mine and len(calls) == len(set(calls))
    assert [l["i"] for l in _shard_lines(tmp_path, 1, 0)[1:]] == mine


def test_shard_ignores_a_cut_last_line(tmp_path, monkeypatch):
    files, _ = _ledger(tmp_path)
    calls = []
    _fake(monkeypatch, calls)
    alone.isolate_shard(S, files, tmp_path, shard=2, of=3, run=1)  # shard 2 of run 1: indices 2, 5, 8
    p = tmp_path / S / "isolate" / "run-1.shard-2.jsonl"
    kept = p.read_text().splitlines()[:-1]  # drop index 8's line, then cut a new one in half
    p.write_text("".join(l + "\n" for l in kept) + '{"i": 8, "re')
    calls.clear()
    assert alone.isolate_shard(S, files, tmp_path, shard=2, of=3, run=1) == 0
    assert calls == [8]
    assert [l["i"] for l in _shard_lines(tmp_path, 1, 2)[1:]] == [2, 5, 8]


def test_infrastructure_error_writes_no_verdict(tmp_path, monkeypatch):
    files, _ = _ledger(tmp_path)
    _fake(monkeypatch, [], fail={3: alone.InfrastructureError("Node n has insufficient disk space")})
    assert alone.run_shard(S, files, tmp_path, shard=0, of=3, run=1) == 4  # shard 0 of run 1: 0, 3, 9
    assert [l["i"] for l in _shard_lines(tmp_path, 1, 0)[1:]] == [0]


def test_postgres_failure_stops_the_shard(tmp_path, monkeypatch):
    files, _ = _ledger(tmp_path)
    _fake(monkeypatch, [], fail={0: psycopg.OperationalError("connection to server at \"reference\" failed")})
    assert alone.run_shard(S, files, tmp_path, shard=0, of=3, run=1) == 4
    assert _shard_lines(tmp_path, 1, 0)[1:] == []


def test_limit_with_checks_left_exits_3(tmp_path, monkeypatch):
    files, _ = _ledger(tmp_path)
    _fake(monkeypatch, [])
    assert alone.run_shard(S, files, tmp_path, shard=0, of=3, run=1, limit=1) == 3
    assert alone.run_shard(S, files, tmp_path, shard=0, of=3, run=1) == 0


def test_shard_never_writes_the_ledger(tmp_path, monkeypatch):
    files, _ = _ledger(tmp_path)
    before = (tmp_path / S / "outcomes.jsonl").read_bytes()
    _fake(monkeypatch, [])
    alone.isolate_shard(S, files, tmp_path, shard=1, of=3, run=1)
    assert (tmp_path / S / "outcomes.jsonl").read_bytes() == before


def test_header_names_pass1(tmp_path, monkeypatch):
    files, _ = _ledger(tmp_path)
    _fake(monkeypatch, [])
    alone.isolate_shard(S, files, tmp_path, shard=1, of=3, run=2)
    header = _shard_lines(tmp_path, 2, 1)[0]["header"]
    sha = hashlib.sha256((tmp_path / S / "outcomes.jsonl").read_bytes()).hexdigest()
    assert header == {"subject": S, "run": 2, "shard": 1, "of": 3, "pass1_sha256": sha}


def test_pass1_prefers_the_pass1_file(tmp_path):
    _ledger(tmp_path)
    assert alone.pass1(tmp_path, S) == tmp_path / S / "outcomes.jsonl"
    (tmp_path / S / "outcomes.pass1.jsonl").write_text("")
    assert alone.pass1(tmp_path, S) == tmp_path / S / "outcomes.pass1.jsonl"


def test_verdict_is_the_decide_record(tmp_path, monkeypatch):
    files, lines = _ledger(tmp_path)
    _fake(monkeypatch, [])
    alone.isolate_shard(S, files, tmp_path, shard=0, of=1, run=1)
    first = _shard_lines(tmp_path, 1, 0)[1]
    assert first == {"i": 0, "rec": alone.decide(lines[0], {"a": R1, "a2": R1, "b": R1, "error": None,
                                                           "copied": [], "setup": 0})}


# --- Part B: causes in ledger order, agreement between runs ---

import pytest  # noqa: E402


def _chain_ledger(tmp_path):
    """0 creates t; 1, 2 and 4 are roots; 5 reads t and its candidate is 2;
    9's candidate is 5, a knock-on itself, so 9's cause chains to 2."""
    L = [_line(n + 1, o) for n, o in enumerate(
        ["match", "differs", "differs", "match", "differs", "differs", "match", "differs", "match", "differs"])]
    L[0].update(sql="CREATE TABLE t (a int)", creates=["public.t"])
    L[1].update(sql="INSERT INTO t VALUES (1)", writes=["public.t"])
    L[2].update(sql="INSERT INTO t VALUES (2)", writes=["public.t"])
    L[5].update(sql="SELECT a FROM t", reads=["public.t"],
                candidate={"root": {"file": "f", "line": 3, "n": 2}, "via": ["public.t"]})
    L[9].update(candidate={"root": {"file": "f", "line": 6, "n": 5}, "via": ["public.t"]})
    d = tmp_path / S
    d.mkdir()
    (d / "outcomes.jsonl").write_text("".join(json.dumps(l) + "\n" for l in L))
    files = [SimpleNamespace(statements=[Stmt("f", l["line"], l["sql"]) for l in L], shared_db=False)]
    return files, L


def _rec(result, code=None):
    r = {"setup": 0, "copied": [], "result": result, "why": f"raw {result}"}
    if code:
        r["code"] = code
    return r


RAW = {1: _rec("root"), 2: _rec("root"), 4: _rec("root"), 5: _rec("knock_on"), 7: _rec("unverified", "transient"),
       9: _rec("knock_on")}


def _write_shards(tmp_path, raw_by_run, of, order=None, sha=None):
    src = tmp_path / S / "outcomes.jsonl"
    p1 = tmp_path / S / "outcomes.pass1.jsonl"
    sha = sha or hashlib.sha256((p1 if p1.exists() else src).read_bytes()).hexdigest()
    for run, raw in raw_by_run.items():
        for k in (order or range(of)):
            p = alone.shard_path(tmp_path, S, run, k)
            p.parent.mkdir(parents=True, exist_ok=True)
            head = {"subject": S, "run": run, "shard": k, "of": of, "pass1_sha256": sha}
            rows = [{"i": i, "rec": r} for i, r in sorted(raw.items()) if alone.shard_of(i, run, of) == k]
            p.write_text("".join(json.dumps(x) + "\n" for x in [{"header": head}] + rows))


def _merged(tmp_path):
    return [json.loads(l) for l in (tmp_path / S / "outcomes.jsonl").read_text().splitlines()]


def test_same_result_at_any_shard_count(tmp_path):
    out = {}
    for of in (1, 3):
        d = tmp_path / str(of)
        d.mkdir()
        files, _ = _chain_ledger(d)
        _write_shards(d, {1: RAW, 2: RAW}, of)
        alone.merge(S, files, d, runs=2)
        out[of] = (d / S / "outcomes.jsonl").read_bytes()
    assert out[1] == out[3]


def test_order_dependent_cause_ignores_finishing_order(tmp_path):
    files, _ = _chain_ledger(tmp_path)
    _write_shards(tmp_path, {1: RAW}, 3, order=[2, 0, 1])
    alone.merge(S, files, tmp_path, runs=1)
    lines = _merged(tmp_path)
    assert lines[5]["outcome"] == "drift" and lines[5]["root"]["n"] == 2
    assert lines[9]["outcome"] == "drift" and lines[9]["root"]["n"] == 2


def test_runs_agree_and_disagree(tmp_path):
    files, _ = _chain_ledger(tmp_path)
    run2 = {**RAW, 1: _rec("knock_on")}
    _write_shards(tmp_path, {1: RAW, 2: run2}, 2)
    counts = alone.merge(S, files, tmp_path, runs=2)
    lines = _merged(tmp_path)
    assert lines[4]["isolated"]["result"] == "root"
    assert lines[4]["isolated"]["runs"] == [RAW[4], RAW[4]]
    one = lines[1]["isolated"]
    assert (one["result"], one["code"]) == ("unverified", "runs_disagree")
    assert one["why"] == "the runs decided differently: root, knock_on"
    assert one["runs"] == [RAW[1], run2[1]]
    assert counts["unverified"] == 2


def test_merge_refuses_a_missing_verdict(tmp_path):
    files, _ = _chain_ledger(tmp_path)
    run2 = {i: r for i, r in RAW.items() if i != 4}
    _write_shards(tmp_path, {1: RAW, 2: run2}, 2)
    with pytest.raises(SystemExit, match="line 4"):
        alone.merge(S, files, tmp_path, runs=2)


def test_merge_refuses_shards_from_another_pass1(tmp_path):
    files, _ = _chain_ledger(tmp_path)
    _write_shards(tmp_path, {1: RAW}, 2, sha="0" * 64)
    with pytest.raises(SystemExit, match=r"run-1\.shard-0\.jsonl"):
        alone.merge(S, files, tmp_path, runs=1)


def test_merge_refuses_two_shard_counts_in_one_run(tmp_path):
    files, _ = _chain_ledger(tmp_path)
    _write_shards(tmp_path, {1: RAW}, 3)
    p = alone.shard_path(tmp_path, S, 1, 0)
    p.write_text(p.read_text().replace('"of": 3', '"of": 2'))
    with pytest.raises(SystemExit, match="shard counts"):
        alone.merge(S, files, tmp_path, runs=1)


def test_merge_keeps_pass1_and_reruns(tmp_path):
    files, _ = _chain_ledger(tmp_path)
    before = (tmp_path / S / "outcomes.jsonl").read_bytes()
    _write_shards(tmp_path, {1: RAW}, 1)
    alone.merge(S, files, tmp_path, runs=1)
    first = (tmp_path / S / "outcomes.jsonl").read_bytes()
    assert (tmp_path / S / "outcomes.pass1.jsonl").read_bytes() == before
    alone.merge(S, files, tmp_path, runs=1)
    assert (tmp_path / S / "outcomes.jsonl").read_bytes() == first
    assert (tmp_path / S / "outcomes.pass1.jsonl").read_bytes() == before
