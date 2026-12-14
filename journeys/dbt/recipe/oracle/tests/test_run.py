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


class BoomIO(FakeIO):
    """Raises from chosen seam calls, the way a crashed or recovering server does."""

    def __init__(self, execs, fresh_fails=(), step_fails=(), compare_fails=False):
        super().__init__(execs)
        self.fresh_fails, self.step_fails, self.compare_fails = set(fresh_fails), set(step_fails), compare_fails
        self.ended = 0

    def fresh(self, subj):
        self.fresh_calls += 1
        if self.fresh_calls in self.fresh_fails:
            raise RuntimeError("the database system is in recovery mode")

    def exec_step(self, subj, step, index):
        if index in self.step_fails:
            raise RuntimeError("connection refused")
        return super().exec_step(subj, step, index)

    def compare_outputs(self, subj):
        if self.compare_fails:
            raise RuntimeError("server closed the connection")
        return {"public.t": {"equal": True, "difference": None}}

    def end_run(self, subj):
        self.ended += 1


def test_a_failed_fresh_start_is_a_stopped_run_not_a_lost_cell():
    io = BoomIO([StepExec(exit_code=0), StepExec(exit_code=0)], fresh_fails={3})
    cell = run_cell(journey([step(["dbt", "seed"]), step(["dbt", "run"])]), subject(), REF, k=5, io=io)
    assert len(cell.runs) == 5
    assert cell.runs[2].ending == "stopped at step 1"
    assert "recovery mode" in cell.runs[2].evidence[0]["error"]
    assert cell.runs[3].ending == "completed"


def test_a_step_that_raises_is_stopped_with_evidence():
    io = BoomIO([StepExec(exit_code=0), StepExec(exit_code=0)], step_fails={1})
    run = run_cell(journey([step(["dbt", "seed"]), step(["dbt", "run"])]), subject(), REF, k=1, io=io).runs[0]
    assert run.step_outcomes == ["passed", "stopped"]
    assert "connection refused" in run.evidence[1]["error"]


def test_a_failed_comparison_records_no_outputs_and_says_why():
    io = BoomIO([StepExec(exit_code=0)], compare_fails=True)
    run = run_cell(journey([step(["dbt", "run"])]), subject(), REF, k=1, io=io).runs[0]
    assert run.ending == "completed" and run.outputs == {}
    assert "server closed" in run.evidence["compare"]["error"]


def test_end_run_happens_even_when_the_run_fails():
    io = BoomIO([StepExec(exit_code=0)], fresh_fails={1, 2})
    run_cell(journey([step(["dbt", "run"])]), subject(), REF, k=2, io=io)
    assert io.ended == 2


def test_each_run_is_handed_out_as_it_finishes():
    seen = []
    run_cell(journey([step(["dbt", "run"])]), subject(), REF, k=3, io=FakeIO([StepExec(exit_code=0)]),
             on_run=lambda c: seen.append(len(c.runs)))
    assert seen == [1, 2, 3]


def test_reference_ending_roundtrips_the_ledger(tmp_path):
    cell = run_cell(journey([step(["dbt", "run"])]), subject(), REF, k=1, io=FakeIO([StepExec(exit_code=0)]))
    cell.reference_ending = "stopped at step 2"
    path = os.path.join(tmp_path, "runs.jsonl")
    write_ledger(cell, path)
    assert read_ledger(path).reference_ending == "stopped at step 2"


def test_a_step_for_other_subjects_is_skipped_not_run():
    only = step(["dbt-autofix", "deprecations"])
    only.only = ["somebody-else"]
    calls = []

    class IO(FakeIO):
        def exec_step(self, subj, st, index):
            calls.append(index)
            return StepExec(exit_code=0)

    cell = run_cell(journey([step(["dbt", "deps"]), only, step(["dbt", "build"])]), subject(), REF, 1, IO([]))
    run = cell.runs[0]
    assert run.step_outcomes == ["passed", "skipped", "passed"]
    assert run.ending == "completed"
    assert calls == [0, 2]  # the skipped step never reached the runner


def test_a_cells_server_version_roundtrips_the_ledger(tmp_path):
    from journeys.run import CellResult, RunResult
    cell = CellResult(journey="j", subject="s", reference="r", server_version="Redshift 1.0.567997",
                      runs=[RunResult(step_outcomes=["passed"], ending="completed")])
    path = str(tmp_path / "runs.jsonl")
    write_ledger(cell, path)
    assert read_ledger(path).server_version == "Redshift 1.0.567997"


def test_a_single_run_cell_records_the_version_the_runner_learned_during_it():
    class IO(FakeIO):
        server_version = None

        def fresh(self, subj):
            self.server_version = "Redshift 1.0.567997"

    cell = run_cell(journey([step(["dbt", "run"])]), subject(), REF, 1, IO([StepExec(exit_code=0)]))
    assert cell.server_version == "Redshift 1.0.567997"


def test_a_cells_dbt_version_roundtrips_the_ledger(tmp_path):
    """A 2.0.18 column that silently ran another dbt must show it: the ledger names the dbt that ran."""
    from journeys.run import CellResult, RunResult
    cell = CellResult(journey="j", subject="s", reference="r", dbt_version="dbt 2.0.18",
                      runs=[RunResult(step_outcomes=["passed"], ending="completed")])
    path = str(tmp_path / "runs.jsonl")
    write_ledger(cell, path)
    assert read_ledger(path).dbt_version == "dbt 2.0.18"


def test_a_cell_records_the_dbt_version_the_runner_ran():
    class IO(FakeIO):
        dbt_version = None

        def fresh(self, subj):
            self.dbt_version = "dbt 2.0.18"

    cell = run_cell(journey([step(["dbt", "run"])]), subject(), REF, 1, IO([StepExec(exit_code=0)]))
    assert cell.dbt_version == "dbt 2.0.18"


def test_a_secret_is_redacted_in_any_case():
    """A hostname or account identifier may come back from a driver in another case."""
    from journeys.run import redact_text
    assert redact_text("login to ACME-X1.snowflakecomputing.com", ["acme-x1"]) == \
        "login to ***REDACTED***.snowflakecomputing.com"


# -- journeys.parts ---------------------------------------------------------------
def keep_going(cmd):
    st = step(cmd)
    st.keep_going = True
    return st


def part_step(cmd, name, expect):
    st = step(cmd)
    st.part, st.expect = name, expect
    return st


def test_keep_going_step_with_node_errors_continues():
    io = FakeIO([StepExec(exit_code=1, nodes={"public.m_ok": {"status": "success", "message": None},
                                              "public.m_bad": {"status": "error",
                                                               "message": "Strategy merge is not supported\nmore"}}),
                 StepExec(exit_code=0)])
    io.outputs = {"public.m_ok": {"equal": True, "difference": None},
                  "public.m_bad": {"equal": False, "difference": "not built on this database"}}
    cell = run_cell(journey([keep_going(["dbt", "build"]), step(["dbt", "test"])]), subject(), REF, k=1, io=io)
    run = cell.runs[0]
    assert run.ending == "completed"
    assert run.outputs["public.m_bad"] == {"equal": False, "difference": "dbt error: Strategy merge is not supported",
                                           "rule": None}
    assert run.outputs["public.m_ok"] == {"equal": True, "difference": None}


def test_a_later_error_wins_over_a_table_an_earlier_step_built():
    io = FakeIO([StepExec(exit_code=0, nodes={"public.m": {"status": "success", "message": None}}),
                 StepExec(exit_code=1, nodes={"public.m": {"status": "error", "message": "merge failed"}})])
    io.outputs = {"public.m": {"equal": False, "difference": "row 2 differs"}}
    cell = run_cell(journey([keep_going(["dbt", "run"]), keep_going(["dbt", "run"])]), subject(), REF, k=1, io=io)
    assert cell.runs[0].outputs["public.m"]["difference"] == "dbt error: merge failed"


def test_keep_going_step_without_run_results_stops():
    io = FakeIO([StepExec(exit_code=1, nodes=None), StepExec(exit_code=0)])
    cell = run_cell(journey([keep_going(["dbt", "build"]), step(["dbt", "test"])]), subject(), REF, k=1, io=io)
    assert cell.runs[0].ending == "stopped at step 1"


def test_part_step_holds_when_exit_matches_expect():
    io = FakeIO([StepExec(exit_code=1)])
    cell = run_cell(journey([part_step(["dbt", "run-operation", "x"], "not null enforced", "fails")]),
                    subject(), REF, k=1, io=io)
    assert cell.runs[0].ending == "completed"
    assert cell.runs[0].outputs["part:not null enforced"] == {"equal": True, "difference": None, "rule": None}


def test_part_step_that_succeeds_when_it_should_fail_differs():
    io = FakeIO([StepExec(exit_code=0)])
    cell = run_cell(journey([part_step(["dbt", "run-operation", "x"], "not null enforced", "fails")]),
                    subject(), REF, k=1, io=io)
    assert cell.runs[0].outputs["part:not null enforced"] == {
        "equal": False, "difference": "expected the command to fail, and it succeeded", "rule": None}


def test_test_nodes_compare_with_expected_statuses():
    io = FakeIO([StepExec(exit_code=1, nodes={"test:unique_orders_id": {"status": "pass", "message": None},
                                              "test:not_null_orders_id": {"status": "fail", "message": "1"}})])
    io.expected_statuses = {"test:unique_orders_id": "fail", "test:not_null_orders_id": "fail",
                            "test:relationships_x": "pass"}
    cell = run_cell(journey([keep_going(["dbt", "build"])]), subject(), REF, k=1, io=io)
    out = cell.runs[0].outputs
    assert out["test:unique_orders_id"] == {"equal": False, "difference": "expected fail, got pass", "rule": None}
    assert out["test:not_null_orders_id"] == {"equal": True, "difference": None, "rule": None}
    assert out["test:relationships_x"] == {"equal": False, "difference": "expected pass, the test didn't run",
                                           "rule": None}


def test_a_dbt_error_shows_the_line_that_says_what_went_wrong():
    msg = ("Database Error in model t_nulls (models/t_nulls.sql)\n"
           "  Received ClickHouse exception, code: 70, server response: Code: 70. DB::Exception: Cannot convert NULL")
    io = FakeIO([StepExec(exit_code=1, nodes={"public.t_nulls": {"status": "error", "message": msg}})])
    cell = run_cell(journey([keep_going(["dbt", "build"])]), subject(), REF, k=1, io=io)
    assert cell.runs[0].outputs["public.t_nulls"]["difference"] == (
        "dbt error: Received ClickHouse exception, code: 70, server response: Code: 70. "
        "DB::Exception: Cannot convert NULL")


def test_a_model_dbt_skipped_because_its_input_failed_says_so():
    io = FakeIO([StepExec(exit_code=1, nodes={"public.hash": {"status": "skipped", "message": None}})])
    cell = run_cell(journey([keep_going(["dbt", "build"])]), subject(), REF, k=1, io=io)
    assert cell.runs[0].outputs["public.hash"]["difference"] == "dbt skipped it: something it depends on failed"


def test_nested_generic_dbt_error_lines_are_skipped():
    from journeys.run import _error_line

    msg = "Runtime Error\n  Database Error\n    org.apache.hive.service.cli.HiveSQLException: Error running query: boom"
    assert _error_line(msg) == "org.apache.hive.service.cli.HiveSQLException: Error running query: boom"
    assert _error_line("ERROR") == "ERROR"


def test_a_part_steps_own_nodes_are_not_extra_parts():
    io = FakeIO([StepExec(exit_code=1, nodes={"public.bad_contract": {"status": "error", "message": "contract"}})])
    io.expected_statuses = {}
    st = part_step(["dbt", "run", "--select", "bad_contract"], "a mismatched contract is refused", "fails")
    cell = run_cell(journey([st]), subject(), REF, k=1, io=io)
    assert set(cell.runs[0].outputs) == {"part:a mismatched contract is refused"}


def test_with_expected_rows_a_node_error_only_replaces_a_compared_table():
    io = FakeIO([StepExec(exit_code=1, nodes={"public.helper": {"status": "error", "message": "x"},
                                              "public.listed": {"status": "error", "message": "y"}})])
    io.expected_statuses = {}
    io.outputs = {"public.listed": {"equal": False, "difference": "not built on this database"}}
    cell = run_cell(journey([keep_going(["dbt", "build"])]), subject(), REF, k=1, io=io)
    assert set(cell.runs[0].outputs) == {"public.listed"}
    assert cell.runs[0].outputs["public.listed"]["difference"] == "dbt error: y"


def test_a_part_whose_prerequisite_failed_is_not_run():
    io = FakeIO([StepExec(exit_code=1), StepExec(exit_code=1)])
    build = part_step(["dbt", "run"], "contracts build", "succeeds")
    insert = part_step(["dbt", "run-operation", "insert_violation"], "unique enforced", "fails")
    insert.needs = "contracts build"
    cell = run_cell(journey([build, insert]), subject(), REF, k=1, io=io)
    assert cell.runs[0].outputs["part:unique enforced"] == {
        "equal": False, "difference": "not run: contracts build didn't hold", "rule": None}


def test_a_part_that_should_succeed_shows_dbts_error_when_it_fails():
    io = FakeIO([StepExec(exit_code=1, nodes={"public.parent": {"status": "error", "message":
                 "Runtime Error\n  Cannot change nullable column to non-nullable: id"}})])
    cell = run_cell(journey([part_step(["dbt", "run"], "contracts build", "succeeds")]), subject(), REF, k=1, io=io)
    assert cell.runs[0].outputs["part:contracts build"]["difference"] == (
        "expected the command to succeed, and it failed: Cannot change nullable column to non-nullable: id")


# -- a part expected to fail must fail for its reason -----------------------------
def violation_step(pattern):
    st = part_step(["dbt", "run-operation", "insert_violation"], "unique enforced", "fails")
    st.expect_error = pattern
    return st


def test_a_part_that_fails_for_another_reason_doesnt_hold():
    io = FakeIO([StepExec(exit_code=1, evidence={"tail": ["Database Error", "connection refused"]})])
    cell = run_cell(journey([violation_step("(?i)duplicate|violat")]), subject(), REF, k=1, io=io)
    assert cell.runs[0].outputs["part:unique enforced"] == {
        "equal": False, "rule": None,
        "difference": "expected it to fail with an error matching (?i)duplicate|violat, and it failed with: connection refused"}


def test_a_part_that_fails_for_its_reason_holds_and_records_the_error():
    io = FakeIO([StepExec(exit_code=1, evidence={"tail": ["Database Error",
                                                          "duplicate key value violates unique constraint"]})])
    cell = run_cell(journey([violation_step("(?i)duplicate|violat")]), subject(), REF, k=1, io=io)
    assert cell.runs[0].outputs["part:unique enforced"] == {
        "equal": True, "difference": None, "rule": None, "error": "duplicate key value violates unique constraint"}
