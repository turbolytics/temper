"""Provenance: every stage that writes a ledger records what wrote it, and an
edited ledger is refused."""
import hashlib
import json

import pytest

from compat import alone, provenance, replay, report
from compat.corpus import parse_file

S = "postgres.reference"


def _ledger(tmp_path, text="{}\n"):
    d = tmp_path / S
    d.mkdir(parents=True)
    (d / "outcomes.jsonl").write_text(text)
    return d


def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_record_appends_stage_commit_method_and_sha(tmp_path, monkeypatch):
    d = _ledger(tmp_path)
    monkeypatch.setenv("TEMPER_COMMIT", "abc123")
    provenance.record(tmp_path, S, "replay")
    line = json.loads((d / "provenance.jsonl").read_text())
    assert set(line) == {"stage", "commit", "method", "at", "sha256"}
    assert (line["stage"], line["commit"], line["sha256"]) == ("replay", "abc123", _sha(d / "outcomes.jsonl"))
    assert line["method"] == report.method_version()


def test_commit_is_unknown_when_unset(tmp_path, monkeypatch):
    d = _ledger(tmp_path)
    monkeypatch.delenv("TEMPER_COMMIT", raising=False)
    provenance.record(tmp_path, S, "replay")
    assert json.loads((d / "provenance.jsonl").read_text())["commit"] == "unknown"


def test_verify_refuses_an_edited_ledger(tmp_path):
    d = _ledger(tmp_path, '{"outcome": "differs"}\n')
    provenance.record(tmp_path, S, "isolate")
    assert provenance.verify(tmp_path, S)["stage"] == "isolate"
    (d / "outcomes.jsonl").write_text('{"outcome": "differz"}\n')
    with pytest.raises(SystemExit, match="isolate"):
        provenance.verify(tmp_path, S)


def test_verify_without_a_file_is_none(tmp_path):
    _ledger(tmp_path)
    assert provenance.verify(tmp_path, S) is None


def test_replay_and_merge_record_their_stage(tmp_path):
    f = parse_file("t", "CREATE TABLE t(a int); INSERT INTO t VALUES (1); SELECT a FROM t;")
    replay.run(S, [f], tmp_path, isolate=False)
    alone.check(S, [f], tmp_path)
    d = tmp_path / S
    lines = [json.loads(l) for l in (d / "provenance.jsonl").read_text().splitlines()]
    assert [l["stage"] for l in lines] == ["replay", "isolate"]
    assert lines[0]["sha256"] == _sha(d / "outcomes.pass1.jsonl")
    assert lines[1]["sha256"] == _sha(d / "outcomes.jsonl")


def test_a_new_pass1_clears_the_last_pass2(tmp_path):
    f = parse_file("t", "SELECT 1;")
    replay.run(S, [f], tmp_path)
    d = tmp_path / S
    assert (d / "outcomes.pass1.jsonl").exists() and (d / "isolate").exists()
    replay.run(S, [f], tmp_path, isolate=False)
    assert not (d / "outcomes.pass1.jsonl").exists()
    assert not (d / "isolate").exists()
