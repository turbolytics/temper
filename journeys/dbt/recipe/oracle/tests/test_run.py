import os

from journeys.compare import Table
from journeys.load import Journey, Phase, Step
from journeys.run import StepExec, read_ledger, run_cell, write_ledger
from journeys.subjects import Subject


def step(cmd, answer_key=None):
    return Step(cmd=cmd, quote=" ".join(cmd), source="s", read="2026-12-03", answer_key=answer_key)


def journey(steps):
    return Journey(
        id="first-project",
        name="A first dbt project",
        source="https://example",
        commit="abc123",
        phases=[Phase(id="p", steps=steps)],
    )


def subject(connect=None):
    return Subject(id="pg_duckdb", adapter="dbt-postgres", label="pg_duckdb", connect=connect or {})


REF = subject()
REF.id = "postgres.local"


class FakeIO:
    """A scripted RunnerIO: no Docker, no dbt."""

    def __init__(self, execs, product=None, reference=None):
        self._execs = execs  # list of StepExec, one per step, reused each run
        self._product = product or {}
        self._reference = reference or {}
        self.fresh_calls = 0

    def fresh(self, subj):
        self.fresh_calls += 1

    def exec_step(self, subj, step, index):
        return self._execs[index]

    def fetch_table(self, subj, name):
        return self._product[name]

    def reference_table(self, ref, jrny, name):
        return self._reference[name]

    outputs = None  # set by a test to {model: {"equal": ..., "difference": ...}}

    def compare_outputs(self, subj):
        return self.outputs or {}


def test_outputs_compared_for_a_completed_run():
    io = FakeIO([StepExec(exit_code=0)])
    io.outputs = {"public.customers": {"equal": True, "difference": None}}
    cell = run_cell(journey([step(["dbt", "run"])]), subject(), REF, k=2, io=io)
    assert [r.outputs for r in cell.runs] == [{"public.customers": {"equal": True, "difference": None}}] * 2


def test_no_outputs_for_a_stopped_run():
    io = FakeIO([StepExec(exit_code=1)])
    io.outputs = {"public.customers": {"equal": True, "difference": None}}
    cell = run_cell(journey([step(["dbt", "run"])]), subject(), REF, k=1, io=io)
    assert cell.runs[0].outputs == {}


def test_outputs_roundtrip_the_ledger(tmp_path):
    io = FakeIO([StepExec(exit_code=0)])
    io.outputs = {"public.orders": {"equal": False, "difference": "row 7 differs"}}
    cell = run_cell(journey([step(["dbt", "run"])]), subject(), REF, k=1, io=io)
    path = os.path.join(tmp_path, "runs.jsonl")
    write_ledger(cell, path)
    assert read_ledger(path).runs[0].outputs == {"public.orders": {"equal": False, "difference": "row 7 differs"}}


def test_runs_k_times_fresh_state():
    io = FakeIO([StepExec(exit_code=0)])
    cell = run_cell(journey([step(["dbt", "seed"])]), subject(), REF, k=5, io=io)
    assert io.fresh_calls == 5
    assert len(cell.runs) == 5


def test_crash_recorded_not_raised():
    execs = [StepExec(exit_code=0), StepExec(exit_code=1, crash_count=3), StepExec(exit_code=0)]
    j = journey([step(["dbt", "deps"]), step(["dbt", "run"]), step(["dbt", "test"])])
    cell = run_cell(j, subject(), REF, k=1, io=FakeIO(execs))
    run = cell.runs[0]
    assert run.step_outcomes == ["passed", "stopped", "not reached"]
    assert run.ending == "stopped at step 2"
    assert run.crash_count == 3


def test_wrong_result_continues():
    execs = [StepExec(exit_code=0), StepExec(exit_code=0), StepExec(exit_code=0)]
    j = journey(
        [
            step(["dbt", "seed"]),
            step(["dbt", "run"], answer_key=["orders"]),
            step(["dbt", "test"]),
        ]
    )
    product = {"orders": Table(["total"], {"total": "numeric"}, [{"total": "61.00000000000001"}])}
    reference = {"orders": Table(["total"], {"total": "numeric"}, [{"total": "61.00"}])}
    cell = run_cell(j, subject(), REF, k=1, io=FakeIO(execs, product, reference))
    run = cell.runs[0]
    assert run.step_outcomes == ["passed", "wrong result", "passed"]
    assert run.ending == "completed with wrong results"


def test_ledger_roundtrips(tmp_path):
    execs = [StepExec(exit_code=0), StepExec(exit_code=1, crash_count=2)]
    j = journey([step(["dbt", "seed"]), step(["dbt", "run"])])
    cell = run_cell(j, subject(), REF, k=3, io=FakeIO(execs))
    path = os.path.join(tmp_path, "runs.jsonl")
    write_ledger(cell, path)
    back = read_ledger(path)
    assert back.journey == cell.journey and back.subject == cell.subject
    assert [r.step_outcomes for r in back.runs] == [r.step_outcomes for r in cell.runs]
    assert [r.crash_count for r in back.runs] == [r.crash_count for r in cell.runs]


def test_secret_not_in_ledger(tmp_path):
    secret = "SUPER-SECRET-TOKEN"
    # A step whose evidence accidentally carries the secret (a simulated leak).
    execs = [StepExec(exit_code=0, evidence={"note": f"connected with {secret}"})]
    j = journey([step(["dbt", "debug"])])
    subj = subject(connect={"via": "env", "secret_value": secret})
    cell = run_cell(j, subj, REF, k=1, io=FakeIO(execs))
    path = os.path.join(tmp_path, "runs.jsonl")
    write_ledger(cell, path, redact=[secret])
    text = open(path).read()
    assert secret not in text


def test_end_run_called_after_every_run():
    class EndIO(FakeIO):
        ended = 0

        def end_run(self, subj):
            self.ended += 1

    io = EndIO([StepExec(exit_code=0)])
    run_cell(journey([step(["dbt", "seed"])]), subject(), REF, k=3, io=io)
    assert io.ended == 3
