"""oracle prepare and oracle judge: the client path split at the subprocess (phased cells)."""
import gzip
import json
import os

import pytest

from journeys import runner_io
from journeys.client import phases
from journeys.client import run as client_run
from journeys.run import read_ledger
from tests.test_client_run import OK, SF, TRINO, binding, fake_trino, ref_of, snowflake, spec_for  # noqa: F401


def trino_spec(steps=None):
    spec = spec_for("/unused", steps=steps)
    spec["bindings"][0]["image"] = "localhost:5000/temper-client-trino-python@sha256:" + "a" * 64
    spec["bindings"][1] = binding("warehouse", "starburst-enterprise", "482-e.13", TRINO)
    return spec


def phase_dir(tmp_path, run=None, out=None, raw_log="", prepare_state=None):
    """An evidence folder as the executor leaves it after the run phase."""
    d = tmp_path / "ev"
    (d / "io" / "out").mkdir(parents=True, exist_ok=True)
    (d / "private").mkdir(exist_ok=True)
    if prepare_state is not None:
        (d / "prepare.json").write_text(json.dumps(prepare_state))
    if run is not None:
        (d / "run.json").write_text(json.dumps(run))
    if out is not None:
        (d / "private" / "toolchain-out.json").write_text(json.dumps(out) if not isinstance(out, str) else out)
    (d / "private" / "run.raw.log").write_text(raw_log)
    return str(d)


RAN = {"exit_code": 0, "seconds": 1.2, "timed_out": False}


def test_prepare_writes_the_actions_and_the_connection_never_a_secret(tmp_path, fake_trino):
    out = str(tmp_path / "ev")
    assert phases.prepare(trino_spec(), out) == 0
    doc = json.load(open(os.path.join(out, "io", "in.json")))
    assert [a["id"] for a in doc["actions"]] == ["c", "q"]
    assert set(doc["env"]) == {"TRINO_HOST", "TRINO_PORT", "TRINO_USER", "TRINO_CATALOG", "TRINO_SCHEMA"}
    state = json.load(open(os.path.join(out, "prepare.json")))
    assert state["schema"] == doc["env"]["TRINO_SCHEMA"] and state["error"] is None


def test_prepare_keeps_secret_values_out_of_in_json(tmp_path, snowflake):
    out = str(tmp_path / "ev")
    assert phases.prepare(spec_for("/unused"), out) == 0
    text = open(os.path.join(out, "io", "in.json")).read()
    assert "tok-secret" not in text and "acme-x1" not in text


def test_prepare_that_cant_ready_the_server_records_the_error_and_exits_0(tmp_path, monkeypatch):
    def boom(cp):
        raise RuntimeError("connection refused")
    monkeypatch.setattr(runner_io, "_trino_conn", boom)
    out = str(tmp_path / "ev")
    assert phases.prepare(trino_spec(), out) == 0
    assert "connection refused" in json.load(open(os.path.join(out, "prepare.json")))["error"]
    assert not os.path.exists(os.path.join(out, "io", "in.json"))


def test_judge_matches_client_cell_for_the_same_results(tmp_path, fake_trino):
    spec = trino_spec()
    ev = phase_dir(tmp_path, run=RAN, out=OK, prepare_state={"schema": "j_0123abcd", "error": None})
    assert phases.judge(spec, ev, ref_of(OK), is_reference=False) == 0
    row = read_ledger(os.path.join(ev, "ledger.jsonl")).runs[0]
    expected = client_run.results_cell(spec, client_run.actions_from(spec), OK, ref_of(OK))
    assert row.ending == expected.runs[0].ending == "completed"
    assert row.outputs == expected.runs[0].outputs


@pytest.mark.parametrize("run,reason", [
    ({**RAN, "exit_code": 137, "timed_out": True, "seconds": 1800}, "killed after 1800s"),
    ({**RAN, "missing": True}, "wrote no results"),
    ({**RAN, "not_regular": True}, "not a regular file"),
    ({**RAN, "oversized": True}, "over the size limit"),
    ({**RAN, "exit_code": 3}, "client exited 3"),
])
def test_judge_records_a_crash_when_the_run_phase_didnt_deliver(tmp_path, fake_trino, run, reason):
    ev = phase_dir(tmp_path, run=run, out=OK, prepare_state={"schema": "j_0123abcd", "error": None})
    phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    row = read_ledger(os.path.join(ev, "ledger.jsonl")).runs[0]
    assert row.ending.startswith("crashed:") and reason in row.ending, row.ending


def test_judge_after_a_failed_prepare_is_a_crash_with_prepares_error(tmp_path, fake_trino):
    ev = phase_dir(tmp_path, prepare_state={"schema": None, "error": "connection refused"})
    phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    row = read_ledger(os.path.join(ev, "ledger.jsonl")).runs[0]
    assert row.ending == "crashed: connection refused"
    assert not any("DROP" in q for q in fake_trino.executed)


def test_judge_always_drops_the_schema_prepare_named(tmp_path, fake_trino, monkeypatch):
    ev = phase_dir(tmp_path, run=RAN, out=OK, prepare_state={"schema": "j_0123abcd", "error": None})
    monkeypatch.setattr(phases, "write_ledger", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    assert fake_trino.executed[-1] == 'DROP SCHEMA lake."j_0123abcd"'


def test_judge_keeps_what_the_server_received_before_it_drops_the_schema(tmp_path, fake_trino, monkeypatch):
    from journeys.client import server_log
    seen = []
    monkeypatch.setattr(server_log, "save", lambda cp, out, secrets: seen.append((cp["host"], out, list(fake_trino.executed))))
    ev = phase_dir(tmp_path, run=RAN, out=OK, prepare_state={"schema": "j_0123abcd", "error": None})
    phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    assert len(seen) == 1 and seen[0][0] == "starburst-local" and seen[0][1] == ev
    assert not any("DROP" in q for q in seen[0][2])  # read while the cell's tables are still there
    assert fake_trino.executed[-1] == 'DROP SCHEMA lake."j_0123abcd"'


def test_judge_keeps_what_the_server_received_for_a_reference_build_and_a_failed_judge(tmp_path, fake_trino, monkeypatch):
    from journeys.client import server_log
    seen = []
    monkeypatch.setattr(server_log, "save", lambda cp, out, secrets: seen.append(out))
    ev = phase_dir(tmp_path, run=RAN, out=OK, prepare_state={"schema": "j_0123abcd", "error": None})
    phases.judge(trino_spec(), ev, None, is_reference=True)
    monkeypatch.setattr(phases, "write_ledger", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    assert seen == [ev, ev]


def test_judge_reads_no_history_when_prepare_couldnt_ready_the_server_or_on_snowflake(tmp_path, fake_trino, snowflake,
                                                                                         monkeypatch):
    from journeys.client import server_log
    seen = []
    monkeypatch.setattr(server_log, "save", lambda cp, out, secrets: seen.append(out))
    ev = phase_dir(tmp_path, run=RAN, out=OK, prepare_state={"error": "connection refused"})
    phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    sf = phase_dir(tmp_path / "sf", run=RAN, out=OK, prepare_state={"database": "J_0123ABCD", "error": None})
    phases.judge(spec_for("/unused"), sf, ref_of(OK), is_reference=False)
    assert seen == []


def test_judge_still_drops_the_schema_and_keeps_its_outcome_when_reading_the_history_fails(tmp_path, fake_trino,
                                                                                            monkeypatch):
    from journeys.client import server_log
    monkeypatch.setattr(server_log, "save", lambda cp, out, secrets: (_ for _ in ()).throw(UnicodeEncodeError(
        "utf-8", "x", 0, 1, "surrogate")))
    ev = phase_dir(tmp_path, run=RAN, out=OK, prepare_state={"schema": "j_0123abcd", "error": None})
    assert phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False) == 0
    assert fake_trino.executed[-1] == 'DROP SCHEMA lake."j_0123abcd"'
    assert read_ledger(os.path.join(ev, "ledger.jsonl")).runs[0].ending == "completed"


def test_judge_never_drops_a_schema_name_it_didnt_make(tmp_path, fake_trino):
    ev = phase_dir(tmp_path, run=RAN, out=OK, prepare_state={"schema": 'x"; DROP SCHEMA lake.prod; --', "error": None})
    phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    assert not any("DROP" in q for q in fake_trino.executed)


def test_judge_redacts_the_log(tmp_path, snowflake):
    spec = spec_for("/unused")
    ev = phase_dir(tmp_path, run=RAN, out=OK, raw_log="password=tok-secret\n",
                   prepare_state={"database": "J_0123ABCD", "error": None})
    phases.judge(spec, ev, ref_of(OK), is_reference=False)
    log = open(os.path.join(ev, "run.log")).read()
    assert "tok-secret" not in log and "password=" in log


def test_judge_reference_writes_the_snapshot(tmp_path, fake_trino):
    ev = phase_dir(tmp_path, run=RAN, out=OK, prepare_state={"schema": "j_0123abcd", "error": None})
    assert phases.judge(trino_spec(), ev, None, is_reference=True) == 0
    saved = json.load(gzip.open(os.path.join(ev, "reference.json.gz"), "rt"))
    assert saved["ending"] == "completed" and set(saved["tables"]) == {"c", "q"}


@pytest.mark.parametrize("bad", [{"results": [1, 2]}, {"results": "x"}, "not json",
                                 {"results": [{"id": str(i)} for i in range(10001)]}])
def test_judge_refuses_a_malformed_or_huge_results_file(tmp_path, fake_trino, bad):
    ev = phase_dir(tmp_path, run=RAN, out=bad, prepare_state={"schema": "j_0123abcd", "error": None})
    phases.judge(trino_spec(), ev, None, is_reference=True)
    saved = json.load(gzip.open(os.path.join(ev, "reference.json.gz"), "rt"))
    assert saved["ending"].startswith("stopped:") and saved["tables"] == {}


def test_judge_names_no_file_after_out_json(tmp_path, fake_trino):
    ev = phase_dir(tmp_path, run=RAN, out={**OK, "driver": "../../escaped"},
                   prepare_state={"schema": "j_0123abcd", "error": None})
    phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    assert not (tmp_path / "escaped").exists() and not any("escaped" in f for f in os.listdir(tmp_path))


@pytest.mark.parametrize("bad", [{"results": [{"id": ["unhashable"], "status": "ok"}]},
                                 {"results": [{"id": "c", "status": "error", "error": "a string"}]}])
def test_judge_turns_results_it_cant_compare_into_a_crash_not_an_exit(tmp_path, fake_trino, bad):
    ev = phase_dir(tmp_path, run=RAN, out=bad, prepare_state={"schema": "j_0123abcd", "error": None})
    assert phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False) == 0
    row = read_ledger(os.path.join(ev, "ledger.jsonl")).runs[0]
    assert row.ending.startswith("crashed: malformed results"), row.ending
    assert fake_trino.executed[-1] == 'DROP SCHEMA lake."j_0123abcd"'


def test_judge_caps_out_json_well_under_its_memory(tmp_path, fake_trino):
    assert phases.MAX_OUT_BYTES <= 8 * 1024 * 1024


def test_prepare_that_cant_list_the_actions_creates_nothing(tmp_path, fake_trino, monkeypatch):
    monkeypatch.setattr(phases, "actions_from", lambda spec: (_ for _ in ()).throw(ValueError("not a client step")))
    out = str(tmp_path / "ev")
    with pytest.raises(ValueError):
        phases.prepare(trino_spec(), out)
    assert fake_trino.executed == []


def test_judge_names_a_toolchain_that_never_ran(tmp_path, fake_trino):
    ev = phase_dir(tmp_path, run={"never_ran": True, "error": "the toolchain failed to start: exec format error"},
                   prepare_state={"schema": "j_0123abcd", "error": None})
    phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    row = read_ledger(os.path.join(ev, "ledger.jsonl")).runs[0]
    assert row.ending == "crashed: the client never ran: the toolchain failed to start: exec format error"
    assert fake_trino.executed[-1] == 'DROP SCHEMA lake."j_0123abcd"'


def test_judge_reads_the_toolchains_results_only_from_private(tmp_path, fake_trino):
    """The executor keeps the toolchain's raw results in private/, which is never uploaded: judge redacts them."""
    ev = phase_dir(tmp_path, run=RAN, out=OK, prepare_state={"schema": "j_0123abcd", "error": None})
    os.rename(os.path.join(ev, "private", "toolchain-out.json"), os.path.join(ev, "toolchain-out.json"))
    phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    assert read_ledger(os.path.join(ev, "ledger.jsonl")).runs[0].ending.startswith("crashed: malformed results")


# A client that crashes partway keeps the results it wrote (toolchains write each result as it finishes).
FIRST_ONLY = {"driver": "fake 1.0", "results": [OK["results"][0]]}
CRASHED = {**RAN, "exit_code": 139}


def test_a_crash_keeps_the_results_before_it(tmp_path, fake_trino):
    ev = phase_dir(tmp_path, run=CRASHED, out=FIRST_ONLY, prepare_state={"schema": "j_0123abcd", "error": None})
    phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    row = read_ledger(os.path.join(ev, "ledger.jsonl")).runs[0]
    assert row.ending == "stopped at step 2: client exited 139"
    assert row.crash_count == 1
    assert row.outputs["c"]["equal"] is True


def test_a_reference_crash_keeps_its_first_results(tmp_path, fake_trino):
    ev = phase_dir(tmp_path, run=CRASHED, out=FIRST_ONLY, prepare_state={"schema": "j_0123abcd", "error": None})
    phases.judge(trino_spec(), ev, None, is_reference=True)
    saved = json.load(gzip.open(os.path.join(ev, "reference.json.gz"), "rt"))
    assert saved["ending"] == "stopped at step 2: client exited 139"
    assert set(saved["tables"]) == {"c"}


def test_a_crash_with_no_results_is_unchanged(tmp_path, fake_trino):
    ev = phase_dir(tmp_path, run={**CRASHED, "missing": True}, prepare_state={"schema": "j_0123abcd", "error": None})
    phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    row = read_ledger(os.path.join(ev, "ledger.jsonl")).runs[0]
    assert row.ending == "crashed: client wrote no results"



def test_a_step_the_client_never_ran_is_never_equal(tmp_path, fake_trino):
    """A crash at step 1: step 2 has no result. Even where the reference errored, it reads as a difference."""
    ref = {"driver": "fake 1.0", "results": [OK["results"][0],
                                            {"id": "q", "status": "error", "error": {"code": "13", "message": "boom"}}]}
    ev = phase_dir(tmp_path, run=CRASHED, out=FIRST_ONLY, prepare_state={"schema": "j_0123abcd", "error": None})
    phases.judge(trino_spec(), ev, ref_of(ref), is_reference=False)
    row = read_ledger(os.path.join(ev, "ledger.jsonl")).runs[0]
    assert row.outputs["q"]["equal"] is False and row.outputs["q"]["difference"] == "no result"


def test_a_timed_out_client_keeps_the_results_before_it(tmp_path, fake_trino):
    timed_out = {**RAN, "exit_code": 137, "timed_out": True, "seconds": 1800}
    ev = phase_dir(tmp_path, run=timed_out, out=FIRST_ONLY, prepare_state={"schema": "j_0123abcd", "error": None})
    phases.judge(trino_spec(), ev, ref_of(OK), is_reference=False)
    row = read_ledger(os.path.join(ev, "ledger.jsonl")).runs[0]
    assert row.ending == "stopped at step 2: killed after 1800s"
    assert row.crash_count == 1 and row.outputs["c"]["equal"] is True
