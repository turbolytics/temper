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
