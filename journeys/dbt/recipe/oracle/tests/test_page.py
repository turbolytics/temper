import json
import os
import textwrap

from journeys import cli_run, page as page_mod
from journeys.load import Journey, Phase, Step
from journeys.page import PAGE_VERSION, build_page
from journeys.reports import Report
from journeys.run import CellResult, RunResult, StepExec
from journeys.subjects import Subject

PG = "postgres.local"


def subj(sid, label=None):
    return Subject(id=sid, adapter="dbt-postgres", label=label or sid)


def jny(jid):
    step = Step(cmd=["dbt", "run"], quote="$ dbt run", source="s", read="2026-12-03")
    return Journey(id=jid, name=jid.title(), source="https://x", commit="abc", phases=[Phase("p", [step])])


def cell(jid, sid, endings):
    runs = [RunResult(step_outcomes=["stopped"], ending=e, crash_count=(3 if e.startswith("stopped") else 0)) for e in endings]
    return CellResult(journey=jid, subject=sid, reference=PG, runs=runs)


def report(subjects):
    return Report(id="dbt-postgres", title="dbt onboarding on Postgres-compatible databases", answer_key=PG, subjects=subjects)


SUBJECTS = {PG: subj(PG, "Local PostgreSQL"), "yugabyte": subj("yugabyte", "YugabyteDB")}
COMPLETED = ["completed"]


def test_journeys_carry_step_attribution():
    page = build_page(report([PG]), [jny("first-project")], SUBJECTS,
                      {("first-project", PG): cell("first-project", PG, COMPLETED)}, review={})
    row = next(j for j in page["journeys"] if j["id"] == "first-project")
    step = row["phases"][0]["steps"][0]
    assert step["quote"] == "$ dbt run"
    assert step["source"] == "s"
    assert step["read"] == "2026-12-03"
    assert step["cmd"] == "dbt run"


def test_journeys_carry_why_and_step_walkthrough():
    j = jny("first-project")
    j.why = "The very first thing a new dbt user runs."
    j.phases[0].steps[0].does = "Builds the models."
    page = build_page(report([PG]), [j], SUBJECTS,
                      {("first-project", PG): cell("first-project", PG, COMPLETED)}, review={})
    row = page["journeys"][0]
    assert row["why"] == "The very first thing a new dbt user runs."
    step = row["phases"][0]["steps"][0]
    assert step["does"] == "Builds the models."
    assert step["phase"] == "p"  # each step names its phase, for the walkthrough table
    # the walkthrough table is one flat list of steps, in order
    assert [s["does"] for s in row["steps"]] == ["Builds the models."]


def test_cell_carries_per_run_detail():
    c = cell("obs", "yugabyte", ["stopped at step 2"] * 5)
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS,
                      {("obs", PG): cell("obs", PG, COMPLETED), ("obs", "yugabyte"): c}, review={})
    yb = next(x for x in page["matrix"] if x["journey"] == "obs" and x["subject"] == "yugabyte")
    assert len(yb["runs"]) == 5
    assert yb["runs"][0]["ending"] == "stopped at step 2"
    assert yb["runs"][0]["crash_count"] == 3


def test_cell_label_and_tone_come_from_the_pipeline():
    cells = {
        ("obs", PG): cell("obs", PG, COMPLETED),
        ("obs", "yugabyte"): cell("obs", "yugabyte", ["stopped at step 2"] * 4 + ["completed"]),
    }
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, cells, review={})
    pg = next(c for c in page["matrix"] if c["subject"] == PG)
    yb = next(c for c in page["matrix"] if c["subject"] == "yugabyte")
    assert (pg["label"], pg["tone"]) == ("control", "pass")  # the answer key is the control
    assert (yb["label"], yb["tone"]) == ("stopped 4/5", "fail")


def test_exempt_cell_label_is_not_run():
    review = {"exemptions": [{"journey": "obs", "subject": "yugabyte", "reason": "r"}]}
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS,
                      {("obs", PG): cell("obs", PG, COMPLETED)}, review)
    yb = next(c for c in page["matrix"] if c["subject"] == "yugabyte")
    assert (yb["label"], yb["tone"]) == ("not run", "exempt")


def test_rows_follow_journey_and_subject_order():
    cells = {(j, s): cell(j, s, COMPLETED) for j in ("b", "a") for s in (PG, "yugabyte")}
    page = build_page(report([PG, "yugabyte"]), [jny("b"), jny("a")], SUBJECTS, cells, review={})
    assert [r["id"] for r in page["rows"]] == ["b", "a"]
    assert [c["subject"] for c in page["rows"][0]["cells"]] == [PG, "yugabyte"]


def test_summary_lines_use_labels_in_subject_order():
    cells = {
        ("a", PG): cell("a", PG, COMPLETED), ("a", "yugabyte"): cell("a", "yugabyte", ["stopped at step 2"] * 5),
        ("b", PG): cell("b", PG, COMPLETED), ("b", "yugabyte"): cell("b", "yugabyte", COMPLETED),
    }
    page = build_page(report([PG, "yugabyte"]), [jny("a"), jny("b")], SUBJECTS, cells, review={})
    assert page["summary"]["lines"] == ["1 of 2 journeys stops on YugabyteDB: A."]


def test_summary_tells_a_different_output_apart_from_a_stop():
    cells = {("j", PG): ocell("j", PG, CONTROL), ("j", "yugabyte"): ocell("j", "yugabyte", [{"a": True, "b": False}] * 5)}
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    assert page["summary"]["lines"] == ["1 of 1 journey gives different output on YugabyteDB."]


def test_missing_answer_key_cell_is_not_invalid():
    # Not yet run on PostgreSQL is "not run", never "did not complete".
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, {}, review={})
    row = next(j for j in page["journeys"] if j["id"] == "obs")
    assert row["invalid"] is False


def test_lead_is_generated_from_the_results():
    cells = {(j, s): cell(j, s, COMPLETED * 5) for j in ("a", "b") for s in (PG, "yugabyte")}
    page = build_page(report([PG, "yugabyte"]), [jny("a"), jny("b")], SUBJECTS, cells, review={})
    assert page["lead"] == "2 journeys on 2 databases, 5 runs each on fresh state. Local PostgreSQL is the answer key."
    assert page["answer_key_label"] == "Local PostgreSQL"


def test_lead_without_an_answer_key_says_how_steps_pass():
    rep = Report(id="w", title="t", answer_key=None, subjects=["yugabyte"])
    page = build_page(rep, [jny("a")], SUBJECTS, {("a", "yugabyte"): cell("a", "yugabyte", COMPLETED)}, review={})
    assert page["lead"] == ("1 journey on 1 database, 1 run each on fresh state. "
                            "No row-level answer key: a step passes when it completes.")


def test_finding_detail_is_generated_not_written():
    runs = [RunResult(step_outcomes=["stopped"], ending="stopped at step 1", crash_count=c) for c in (13, 10, 8)]
    cells = {("obs", PG): cell("obs", PG, COMPLETED),
             ("obs", "yugabyte"): CellResult(journey="obs", subject="yugabyte", reference=PG, runs=runs)}
    review = {"findings": [{"journey": "obs", "subject": "yugabyte", "issue": "https://x/1", "note": "hand-written"}]}
    f = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, cells, review)["findings"][0]
    assert f["subject_label"] == "YugabyteDB" and f["journey_name"] == "Obs"
    assert f["label"] == "stopped 3/3"
    assert f["crash_counts"] == [13, 10, 8]
    assert f["stopped_at"] == "dbt run"
    assert "note" not in f  # free text in review.yml never reaches the page


def test_step_compared_line_comes_from_the_answer_key():
    j = jny("first-project")
    j.phases[0].steps[0].answer_key = ["customers", "orders"]
    page = build_page(report([PG]), [j], SUBJECTS,
                      {("first-project", PG): cell("first-project", PG, COMPLETED)}, review={})
    assert page["journeys"][0]["steps"][0]["compared"] == "Compared with Local PostgreSQL: customers, orders."


def test_finding_dropped_when_its_cell_did_not_break():
    # review.yml maps a cell to an issue, but the results decide: a cell that
    # completed shows no linked issue.
    review = {"findings": [{"journey": "obs", "subject": "yugabyte", "issue": "https://x/1"}]}
    cells = {("obs", PG): cell("obs", PG, COMPLETED), ("obs", "yugabyte"): cell("obs", "yugabyte", COMPLETED)}
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, cells, review)
    assert page["findings"] == []


def ocell(jid, sid, outputs_per_run):
    """A cell whose runs all completed; each run maps model -> equal to the reference build."""
    runs = [RunResult(step_outcomes=["passed"], ending="completed",
                      outputs={m: {"equal": eq, "difference": None if eq else f"{m} row 1 differs"}
                               for m, eq in o.items()})
            for o in outputs_per_run]
    return CellResult(journey=jid, subject=sid, reference=PG, runs=runs)


CONTROL = [{"a": True, "b": True}] * 5


def _cell(page, sid):
    return next(c for c in page["matrix"] if c["subject"] == sid)


def test_control_cell_counts_its_stable_models():
    page = build_page(report([PG]), [jny("j")], SUBJECTS, {("j", PG): ocell("j", PG, CONTROL)}, review={})
    assert (_cell(page, PG)["label"], _cell(page, PG)["tone"]) == ("control · 2 models", "pass")


def test_same_output_as_the_control():
    cells = {("j", PG): ocell("j", PG, CONTROL), ("j", "yugabyte"): ocell("j", "yugabyte", CONTROL)}
    yb = _cell(build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={}), "yugabyte")
    assert (yb["label"], yb["tone"], yb["aggregate"]) == ("completed · same output", "pass", "passed")


def test_models_that_differ_from_the_control():
    cells = {("j", PG): ocell("j", PG, CONTROL),
             ("j", "yugabyte"): ocell("j", "yugabyte", [{"a": True, "b": False}] * 5)}
    yb = _cell(build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={}), "yugabyte")
    assert (yb["label"], yb["tone"], yb["aggregate"]) == ("completed · 1 of 2 models differ", "warn", "wrong result")
    assert yb["models_differ"] == ["b"]
    assert yb["differences"] == {"b": "b row 1 differs"}  # why, from the comparison


def test_models_that_differ_in_some_runs_say_how_many():
    runs = [{"a": True, "b": False}] * 2 + [{"a": True, "b": True}] * 3
    cells = {("j", PG): ocell("j", PG, CONTROL), ("j", "yugabyte"): ocell("j", "yugabyte", runs)}
    yb = _cell(build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={}), "yugabyte")
    assert yb["label"] == "completed · 1 of 2 models differ (2/5 runs)"


def test_a_missing_model_counts_as_different():
    cells = {("j", PG): ocell("j", PG, CONTROL), ("j", "yugabyte"): ocell("j", "yugabyte", [{"a": True}] * 5)}
    yb = _cell(build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={}), "yugabyte")
    assert yb["models_differ"] == ["b"]


def test_models_that_change_between_control_runs_are_not_compared():
    control = [{"a": True, "s": i % 2 == 0} for i in range(5)]  # s differs between PostgreSQL builds
    cells = {("j", PG): ocell("j", PG, control),
             ("j", "yugabyte"): ocell("j", "yugabyte", [{"a": True, "s": False}] * 5)}
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    assert _cell(page, "yugabyte")["label"] == "completed · same output"
    assert page["journeys"][0]["outputs"] == (
        "Outputs compared with Local PostgreSQL: 1 model. "
        "1 changes between Local PostgreSQL runs and is not compared: s.")


def test_nothing_compared_never_claims_same_output():
    # No outputs compared: the cell says completed, not "same output".
    cells = {("j", PG): cell("j", PG, COMPLETED), ("j", "yugabyte"): cell("j", "yugabyte", COMPLETED)}
    yb = _cell(build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={}), "yugabyte")
    assert yb["label"] == "completed"


def test_page_version_is_stamped():
    page = build_page(report([PG]), [jny("first-project")], SUBJECTS,
                      {("first-project", PG): cell("first-project", PG, COMPLETED)}, review={})
    assert page["page_version"] == PAGE_VERSION
    assert page["report_id"] == "dbt-postgres"
    assert page["answer_key"] == PG


def test_aggregate_distribution():
    endings = ["stopped at step 2"] * 4 + ["completed"]
    cells = {
        ("obs", PG): cell("obs", PG, COMPLETED),
        ("obs", "yugabyte"): cell("obs", "yugabyte", endings),
    }
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, cells, review={})
    yb = next(c for c in page["matrix"] if c["journey"] == "obs" and c["subject"] == "yugabyte")
    assert yb["aggregate"] == "stopped"
    assert yb["distribution"] == {"stopped": 4, "passed": 1}


def test_exempt_cell_has_reason():
    review = {"exemptions": [{"journey": "obs", "subject": "yugabyte", "reason": "credentialed, K=1 budget"}]}
    cells = {("obs", PG): cell("obs", PG, COMPLETED)}
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, cells, review)
    yb = next(c for c in page["matrix"] if c["journey"] == "obs" and c["subject"] == "yugabyte")
    assert yb["exempt_reason"] == "credentialed, K=1 budget"
    assert yb.get("aggregate") is None  # never a false "passed"


def test_finding_links_issue():
    issue = "https://github.com/yugabyte/yugabyte-db/issues/34630"
    review = {"findings": [{"journey": "obs", "subject": "yugabyte", "issue": issue, "note": "crash"}]}
    cells = {
        ("obs", PG): cell("obs", PG, COMPLETED),
        ("obs", "yugabyte"): cell("obs", "yugabyte", ["stopped at step 2"] * 5),
    }
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, cells, review)
    assert any(f["issue"] == issue for f in page["findings"])


def test_invalid_when_postgres_incomplete():
    # answer key did not complete the journey -> invalid, no product finding
    issue = "https://example/issue"
    review = {"findings": [{"journey": "obs", "subject": "yugabyte", "issue": issue}]}
    cells = {
        ("obs", PG): cell("obs", PG, ["stopped at step 1"] * 5),
        ("obs", "yugabyte"): cell("obs", "yugabyte", ["stopped at step 2"] * 5),
    }
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, cells, review)
    row = next(j for j in page["journeys"] if j["id"] == "obs")
    assert row["invalid"] is True
    assert page["findings"] == []  # suppressed for an invalid journey


def test_summary_counts_from_data():
    cells = {
        ("a", PG): cell("a", PG, COMPLETED), ("a", "yugabyte"): cell("a", "yugabyte", ["stopped at step 2"] * 5),
        ("b", PG): cell("b", PG, COMPLETED), ("b", "yugabyte"): cell("b", "yugabyte", COMPLETED),
    }
    page = build_page(report([PG, "yugabyte"]), [jny("a"), jny("b")], SUBJECTS, cells, review={})
    assert page["summary"]["journeys_total"] == 2
    assert page["summary"]["by_subject"]["yugabyte"]["broke"] == 1
    assert page["summary"]["by_subject"][PG]["broke"] == 0


# --- CLI glue: load from disk, run a cell with a fake IO, then page it ---

J = """
    id: first-project
    name: A first dbt project
    source: https://x
    commit: abc
    phases:
      - id: load
        steps:
          - cmd: [dbt, seed]
            quote: "$ dbt seed"
            source: https://x/#run
            read: 2026-12-03
"""
S_PG = "id: postgres.local\nlabel: Local PostgreSQL\nadapter: dbt-postgres\nconnect: {via: compose, service: postgres_local}\n"
S_YB = "id: yugabyte\nlabel: YugabyteDB\nadapter: dbt-postgres\nconnect: {via: compose, service: yugabyte}\n"
R = "id: dbt-postgres\ntitle: dbt onboarding on Postgres-compatible databases\nanswer_key: postgres.local\nsubjects: [postgres.local, yugabyte]\n"


class _FakeIO:
    def fresh(self, s):
        pass

    def exec_step(self, s, step, i):
        return StepExec(exit_code=0)

    def fetch_table(self, s, n):
        raise AssertionError

    def reference_table(self, r, j, n):
        raise AssertionError


def test_cli_page_writes_page_json(tmp_path):
    root = tmp_path / "proj"
    for sub in ("journeys", "subjects", "reports"):
        os.makedirs(root / sub)
    (root / "journeys" / "first-project.yml").write_text(textwrap.dedent(J))
    (root / "subjects" / "postgres.local.yml").write_text(S_PG)
    (root / "subjects" / "yugabyte.yml").write_text(S_YB)
    (root / "reports" / "dbt-postgres.yml").write_text(R)
    results = str(tmp_path / "results")
    for sid in ("postgres.local", "yugabyte"):
        cli_run.main(["--journey", "first-project", "--subject", sid, "--reference",
                      "postgres.local", "--k", "1", "--root", str(root), "--out", results], io=_FakeIO())
    out = str(tmp_path / "site")
    rc = page_mod.main(["--report", "dbt-postgres", "--root", str(root), "--results", results, "--out", out])
    assert rc == 0
    doc = json.load(open(os.path.join(out, "page.json")))
    assert doc["page_version"] == PAGE_VERSION
    assert [s["id"] for s in doc["subjects"]] == ["postgres.local", "yugabyte"]
    assert len(doc["matrix"]) == 2


def test_cli_page_follows_manifest_journey_order(tmp_path):
    root = tmp_path / "proj"
    for sub in ("journeys", "subjects", "reports"):
        os.makedirs(root / sub)
    for jid in ("alpha", "zulu"):
        (root / "journeys" / f"{jid}.yml").write_text(textwrap.dedent(J).replace("first-project", jid))
    (root / "subjects" / "postgres.local.yml").write_text(S_PG)
    (root / "reports" / "dbt-postgres.yml").write_text(
        "id: dbt-postgres\ntitle: t\nanswer_key: postgres.local\n"
        "subjects: [postgres.local]\njourneys: [zulu, alpha]\n")
    out = str(tmp_path / "site")
    page_mod.main(["--report", "dbt-postgres", "--root", str(root),
                   "--results", str(tmp_path / "none"), "--out", out, "--partial"])
    doc = json.load(open(os.path.join(out, "page.json")))
    assert [j["id"] for j in doc["journeys"]] == ["zulu", "alpha"]


# --- what the reader is told: every cell that is not a plain pass explains itself ---

def test_a_stopped_cell_names_the_step_it_stopped_at():
    cells = {("obs", PG): cell("obs", PG, COMPLETED), ("obs", "yugabyte"): cell("obs", "yugabyte", ["stopped at step 1"] * 5)}
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, cells, review={})
    assert _cell(page, "yugabyte")["detail"].startswith("stopped at dbt run in 5 of 5 runs")
    assert any(n.startswith("YugabyteDB · Obs: stopped at dbt run in 5 of 5 runs") for n in page["notes"])


def test_differing_models_are_a_visible_note():
    cells = {("j", PG): ocell("j", PG, CONTROL), ("j", "yugabyte"): ocell("j", "yugabyte", [{"a": True, "b": False}] * 5)}
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    assert "YugabyteDB · J: b: b row 1 differs." in page["notes"]


def test_an_exemption_reason_is_a_visible_note():
    review = {"exemptions": [{"journey": "obs", "subject": "yugabyte", "reason": "credentialed, K=1 budget"}]}
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, {("obs", PG): cell("obs", PG, COMPLETED)}, review)
    assert "YugabyteDB · Obs: credentialed, K=1 budget." in page["notes"]


def test_an_undeclared_missing_cell_says_no_result_and_is_listed():
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, {("obs", PG): cell("obs", PG, COMPLETED)}, review={})
    yb = _cell(page, "yugabyte")
    assert (yb["label"], yb["tone"]) == ("no result", "missing")
    assert page["missing"] == [{"journey": "obs", "subject": "yugabyte"}]


def test_oracle_page_refuses_missing_cells_unless_partial(tmp_path):
    root = tmp_path / "proj"
    for sub in ("journeys", "subjects", "reports"):
        os.makedirs(root / sub)
    (root / "journeys" / "first-project.yml").write_text(textwrap.dedent(J))
    (root / "subjects" / "postgres.local.yml").write_text(S_PG)
    (root / "reports" / "dbt-postgres.yml").write_text(
        "id: dbt-postgres\ntitle: t\nanswer_key: postgres.local\nsubjects: [postgres.local]\n")
    args = ["--report", "dbt-postgres", "--root", str(root), "--results", str(tmp_path / "none"), "--out", str(tmp_path / "s")]
    assert page_mod.main(args) == 1
    assert page_mod.main(args + ["--partial"]) == 0


def _with_ref(c, ending):
    c.reference_ending = ending
    return c


def test_a_failed_reference_build_on_the_answer_key_invalidates_the_journey():
    cells = {("j", PG): _with_ref(ocell("j", PG, CONTROL), "stopped at step 2"),
             ("j", "yugabyte"): ocell("j", "yugabyte", CONTROL)}
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    assert page["journeys"][0]["invalid"] is True
    assert any("reference build stopped at step 2" in n for n in page["notes"])


def test_a_failed_reference_build_on_a_subject_is_not_compared():
    cells = {("j", PG): ocell("j", PG, CONTROL),
             ("j", "yugabyte"): _with_ref(ocell("j", "yugabyte", CONTROL), "stopped at step 2")}
    yb = _cell(build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={}), "yugabyte")
    assert yb["label"] == "completed · not compared"
    assert "reference build stopped at step 2" in yb["detail"]


def test_an_invalid_journey_never_colours_a_product_cell_as_a_break():
    cells = {("obs", PG): cell("obs", PG, ["stopped at step 1"] * 5),
             ("obs", "yugabyte"): cell("obs", "yugabyte", ["stopped at step 1"] * 5)}
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, cells, review={})
    assert _cell(page, "yugabyte")["tone"] == "exempt"


def test_page_carries_a_case_study_card_generated_from_the_results():
    cells = {("a", PG): cell("a", PG, COMPLETED * 5), ("a", "yugabyte"): cell("a", "yugabyte", ["stopped at step 1"] * 5)}
    page = build_page(report([PG, "yugabyte"]), [jny("a")], SUBJECTS, cells, review={})
    assert page["card"] == {
        "type": "Onboarding journeys",
        "title": "dbt onboarding on Postgres-compatible databases",
        "summary": "1 journey on 2 databases, 5 runs each on fresh state. Local PostgreSQL is the answer key. "
                   "1 of 1 journey stops on YugabyteDB.",
    }


def tcell(jid, sid, per_run):
    """A completed cell; per_run is {model: (equal, [type flags])} for every run."""
    runs = [RunResult(step_outcomes=["passed"], ending="completed",
                      outputs={m: {"equal": eq, "difference": None if eq else f"{m} row 1 differs", "types": t}
                               for m, (eq, t) in per_run.items()})
            for _ in range(5)]
    return CellResult(journey=jid, subject=sid, reference=PG, runs=runs)


def test_a_type_difference_with_the_same_values_is_flagged_not_failed():
    cells = {("j", PG): ocell("j", PG, CONTROL),
             ("j", "yugabyte"): tcell("j", "yugabyte", {"a": (True, []), "b": (True, ["amount: double precision vs int"])})}
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    yb = _cell(page, "yugabyte")
    assert (yb["aggregate"], yb["tone"]) == ("passed", "flag")
    assert yb["label"] == "completed · same values · int → double precision (1 of 2)"
    assert "types differ: b (amount: double precision vs int)" in yb["detail"]
    assert "1 of 1 journey returns the same values on YugabyteDB, but columns change from int to double precision." \
        in page["summary"]["lines"]
    assert not any("give different output" in line or "gives different output" in line for line in page["summary"]["lines"])


def test_a_value_difference_still_fails_and_names_its_types_too():
    cells = {("j", PG): ocell("j", PG, CONTROL),
             ("j", "yugabyte"): tcell("j", "yugabyte", {"a": (True, []), "b": (False, ["amount: double precision vs int"])})}
    yb = _cell(build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={}), "yugabyte")
    assert (yb["aggregate"], yb["tone"], yb["label"]) == ("wrong result", "warn", "completed · 1 of 2 models differ")
    assert "b: b row 1 differs" in yb["detail"] and "amount: double precision vs int" in yb["detail"]


def _face(c):
    return (c["headline"], c["sub"])


def test_each_cell_has_a_short_headline_and_a_subline():
    cells = {
        ("j", PG): ocell("j", PG, CONTROL),
        ("j", "yugabyte"): tcell("j", "yugabyte", {"a": (True, []), "b": (True, ["x: double precision vs int"])}),
    }
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    assert _face(_cell(page, PG)) == ("control", "2\u00a0models")
    assert _face(_cell(page, "yugabyte")) == ("same values", "int\u00a0→\u00a0double\u00a0precision (1\u00a0of\u00a02)")


def test_headlines_for_same_output_differ_and_stopped():
    same = {("j", PG): ocell("j", PG, CONTROL), ("j", "yugabyte"): ocell("j", "yugabyte", CONTROL)}
    assert _face(_cell(build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, same, review={}), "yugabyte")) == ("same output", "")
    differ = {("j", PG): ocell("j", PG, CONTROL),
              ("j", "yugabyte"): ocell("j", "yugabyte", [{"a": True, "b": False}] * 2 + [{"a": True, "b": True}] * 3)}
    assert _face(_cell(build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, differ, review={}), "yugabyte")) == \
        ("differs", "1\u00a0of\u00a02\u00a0models (2\u00a0of\u00a05\u00a0runs)")
    stopped = {("j", PG): cell("j", PG, COMPLETED), ("j", "yugabyte"): cell("j", "yugabyte", ["stopped at step 1"] * 4 + ["completed"])}
    assert _face(_cell(build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, stopped, review={}), "yugabyte")) == \
        ("stopped", "4\u00a0of\u00a05\u00a0runs")


def test_cells_with_no_result_or_not_run_have_headlines_too():
    review = {"exemptions": [{"journey": "j", "subject": "yugabyte", "reason": "r"}]}
    page = build_page(report([PG, "yugabyte", "pg_duckdb"]), [jny("j")],
                      dict(SUBJECTS, pg_duckdb=subj("pg_duckdb")), {("j", PG): cell("j", PG, COMPLETED)}, review)
    assert _face(_cell(page, "yugabyte")) == ("not run", "")
    assert _face(_cell(page, "pg_duckdb")) == ("no result", "")


def test_the_summary_is_source_target_journey_synopsis():
    cells = {
        ("j", PG): ocell("j", PG, CONTROL),
        ("j", "yugabyte"): tcell("j", "yugabyte", {"public.a": (True, []), "public.b": (True, ["x: double precision vs int"])}),
    }
    # tcell keys models as given; CONTROL uses a/b, so build a control with the same keys
    cells[("j", PG)] = tcell("j", PG, {"public.a": (True, []), "public.b": (True, [])})
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    assert page["synopsis"] == [{
        "source": "Local PostgreSQL", "target": "YugabyteDB", "journey": "J",
        "text": "Same values. Columns change from int to double precision in 1 table: b", "errors": [], "issue": None, "issue_label": None,
    }]


def test_the_summary_says_where_a_journey_stopped():
    cells = {("obs", PG): cell("obs", PG, COMPLETED),
             ("obs", "yugabyte"): cell("obs", "yugabyte", ["stopped at step 1"] * 5)}
    page = build_page(report([PG, "yugabyte"]), [jny("obs")], SUBJECTS, cells, review={})
    assert page["synopsis"] == [{
        "source": "Local PostgreSQL", "target": "YugabyteDB", "journey": "Obs",
        "text": "Stopped at dbt run in 5 of 5 runs, crash signals in 5 of 5 runs", "errors": [], "issue": None, "issue_label": None,
    }]


def test_a_plain_pass_is_not_in_the_summary():
    cells = {("j", PG): ocell("j", PG, CONTROL), ("j", "yugabyte"): ocell("j", "yugabyte", CONTROL)}
    assert build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})["synopsis"] == []


def test_a_cell_subline_breaks_only_between_phrases():
    """Each phrase holds together, so a narrow cell wraps between phrases, never inside one."""
    cells = {("j", PG): ocell("j", PG, CONTROL),
             ("j", "yugabyte"): tcell("j", "yugabyte", {"a": (True, ["x: double precision vs int"]), "b": (True, [])})}
    sub = _cell(build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={}), "yugabyte")["sub"]
    assert sub.split(" ") == ["int\u00a0→\u00a0double\u00a0precision", "(1\u00a0of\u00a02)"]


def stopped(jid, sid, per_run):
    """A stopped cell; per_run is [(crash_count, [errors])] for each run."""
    runs = [RunResult(step_outcomes=["stopped"], ending="stopped at step 1", crash_count=c, evidence={"errors": e})
            for c, e in per_run]
    return CellResult(journey=jid, subject=sid, reference=PG, runs=runs)


def test_the_summary_names_each_stop_error_with_its_run_count():
    cells = {("j", PG): cell("j", PG, COMPLETED),
             ("j", "yugabyte"): stopped("j", "yugabyte", [(0, ["Restart read required", "The catalog snapshot was invalidated"])] * 4
                                         + [(0, ["Restart read required"])])}
    row = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})["synopsis"][0]
    assert row["text"] == "Stopped at dbt run in 5 of 5 runs"
    assert row["errors"] == ["Restart read required (5 of 5 runs)", "The catalog snapshot was invalidated (4 of 5 runs)"]


def test_the_summary_counts_runs_with_crash_signals_and_defines_them():
    cells = {("j", PG): cell("j", PG, COMPLETED),
             ("j", "yugabyte"): stopped("j", "yugabyte", [(1, ["x"])] * 2 + [(0, ["x"])] * 3)}
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    assert page["synopsis"][0]["text"] == "Stopped at dbt run in 5 of 5 runs, crash signals in 2 of 5 runs"
    assert page["crash_note"].startswith("Crash signals are lines in dbt's output that say")


def test_no_crash_note_without_crash_signals():
    cells = {("j", PG): cell("j", PG, COMPLETED), ("j", "yugabyte"): stopped("j", "yugabyte", [(0, ["x"])] * 5)}
    assert build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})["crash_note"] == ""


def test_the_summary_links_the_issue_review_maps_to_the_cell():
    cells = {("j", PG): cell("j", PG, COMPLETED), ("j", "yugabyte"): stopped("j", "yugabyte", [(0, ["x"])] * 5)}
    review = {"findings": [{"journey": "j", "subject": "yugabyte",
                            "issue": "https://github.com/yugabyte/yugabyte-db/issues/27037"}]}
    row = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review=review)["synopsis"][0]
    assert (row["issue"], row["issue_label"]) == ("https://github.com/yugabyte/yugabyte-db/issues/27037", "yugabyte-db#27037")


def test_the_loader_reads_each_stopped_runs_error_from_its_log(tmp_path):
    """Runs come from a real ledger line, as oracle page loads them."""
    from journeys.page import attach_stop_errors
    from journeys.run import read_ledger
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "y.0.log").write_text("  Database Error in model a (a.sql)\n  Restart read required\n")
    rows = [
        {"journey": "j", "subject": "y", "reference": PG, "step_outcomes": ["stopped"], "ending": "stopped at step 1",
         "crash_count": 0, "evidence": {"0": {"log": "y.0.log"}}, "outputs": {}},
        {"journey": "j", "subject": "y", "reference": PG, "step_outcomes": ["passed"], "ending": "completed",
         "crash_count": 0, "evidence": {"0": {"log": "missing.log"}}, "outputs": {}},
    ]
    (tmp_path / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    cell = read_ledger(str(tmp_path / "runs.jsonl"))
    attach_stop_errors(str(tmp_path), {("j", "y"): cell})
    assert cell.runs[0].evidence["errors"] == ["Restart read required"]
    assert "errors" not in cell.runs[1].evidence


def test_a_page_built_from_ledger_and_logs_serializes(tmp_path):
    from journeys.page import attach_stop_errors
    from journeys.run import read_ledger
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "y.0.log").write_text("  Database Error in model a (a.sql)\n  Restart read required\n")
    row = {"journey": "j", "subject": "yugabyte", "reference": PG, "step_outcomes": ["stopped"],
           "ending": "stopped at step 1", "crash_count": 0, "evidence": {"0": {"log": "y.0.log"}}, "outputs": {}}
    (tmp_path / "runs.jsonl").write_text(json.dumps(row) + "\n")
    cells = {("j", PG): cell("j", PG, COMPLETED), ("j", "yugabyte"): read_ledger(str(tmp_path / "runs.jsonl"))}
    attach_stop_errors(str(tmp_path), cells)
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    json.dumps(page, sort_keys=True)  # oracle page writes it this way
    assert page["synopsis"][0]["errors"] == ["Restart read required (1 of 1 runs)"]


def test_the_issue_column_shows_only_when_a_row_links_an_issue():
    cells = {("j", PG): cell("j", PG, COMPLETED), ("j", "yugabyte"): cell("j", "yugabyte", ["stopped at step 1"])}
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    assert page["synopsis_has_issues"] is False
    review = {"findings": [{"journey": "j", "subject": "yugabyte", "issue": "https://github.com/o/r/issues/1"}]}
    assert build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review=review)["synopsis_has_issues"] is True


def test_the_walkthrough_says_which_columns_a_limited_step_runs_on():
    j = jny("j")
    j.phases[0].steps[0].only = ["yugabyte"]
    page = build_page(report([PG, "yugabyte"]), [j], SUBJECTS, {("j", PG): cell("j", PG, COMPLETED)}, review={})
    assert page["journeys"][0]["steps"][0]["only"] == "Only on YugabyteDB."


def test_a_report_can_name_what_its_columns_are():
    r = report([PG, "yugabyte"])
    r.subject_noun = "dbt setup"
    page = build_page(r, [jny("j")], SUBJECTS, {("j", PG): cell("j", PG, COMPLETED),
                                                ("j", "yugabyte"): cell("j", "yugabyte", COMPLETED)}, review={})
    assert page["lead"].startswith("1 journey on 2 dbt setups,")


def test_columns_are_databases_unless_the_report_says_otherwise():
    page = build_page(report([PG]), [jny("j")], SUBJECTS, {("j", PG): cell("j", PG, COMPLETED)}, review={})
    assert page["lead"].startswith("1 journey on 1 database,")


def test_the_page_names_each_database_version_tested():
    a = cell("j", PG, COMPLETED)
    a.server_version = "PostgreSQL 17.12"
    b = cell("j", "yugabyte", COMPLETED)
    b.server_version = "PostgreSQL 15.12-YB-2026.1.3.1"
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, {("j", PG): a, ("j", "yugabyte"): b}, review={})
    assert page["tested"] == ["Local PostgreSQL: PostgreSQL 17.12", "YugabyteDB: PostgreSQL 15.12-YB-2026.1.3.1"]


def test_a_single_type_change_is_named_in_the_cell_and_the_summary():
    cells = {("j", PG): tcell("j", PG, {"public.a": (True, []), "public.raw_a": (True, [])}),
             ("j", "yugabyte"): tcell("j", "yugabyte", {"public.a": (True, ["id: bigint vs int"]),
                                                        "public.raw_a": (True, ["id: bigint vs int", "n: bigint vs int"])})}
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    yb = _cell(page, "yugabyte")
    assert yb["type_changes"] == ["int → bigint"]
    assert _face(yb) == ("same values", "int → bigint (2 of 2)")
    assert yb["label"] == "completed · same values · int → bigint (2 of 2)"
    assert page["synopsis"][0]["text"] == "Same values. Columns change from int to bigint in 2 tables: a, raw_a"
    assert "1 of 1 journey returns the same values on YugabyteDB, but columns change from int to bigint." \
        in page["summary"]["lines"]


def test_the_synopsis_picks_out_the_seed_tables_a_type_change_starts_in():
    cells = {("j", PG): tcell("j", PG, {"public.a": (True, []), "public.raw_a": (True, []), "public.raw_b": (True, [])}),
             ("j", "yugabyte"): tcell("j", "yugabyte", {"public.a": (True, ["id: bigint vs int"]),
                                                        "public.raw_a": (True, ["id: bigint vs int"]),
                                                        "public.raw_b": (True, [])})}
    for r in cells[("j", "yugabyte")].runs:
        r.evidence = {"seeds": ["public.raw_a", "public.raw_b"]}
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    assert page["synopsis"][0]["text"] == \
        "Same values. Columns change from int to bigint in 1 of 2 seed tables (raw_a) and in 1 other table (a)"


def test_the_loader_reads_which_tables_each_run_seeded(tmp_path):
    from journeys.page import attach_seeds
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "s.log").write_text(" Succeeded seed  public.raw_a (table) [1 of 1 in 1s]\n")
    (tmp_path / "logs" / "r.log").write_text("Succeeded model public.a\n")
    c = cell("j", "yugabyte", COMPLETED)
    c.runs[0].evidence = {0: {"log": "s.log"}, 1: {"log": "r.log"}, 2: {"log": "missing.log"}}
    attach_seeds(str(tmp_path), {("j", "yugabyte"): c})
    assert c.runs[0].evidence["seeds"] == ["public.raw_a"]


def esubj(sid, label, outcome="stopped", why="v2 rejects v1 settings until dbt-autofix rewrites them"):
    s = subj(sid, label)
    s.expect = {"outcome": outcome, "why": why}
    return s


def test_a_column_that_is_expected_to_stop_says_so():
    subjects = dict(SUBJECTS, yugabyte=esubj("yugabyte", "dbt v2, before autofix"))
    cells = {("j", PG): cell("j", PG, COMPLETED), ("j", "yugabyte"): stopped("j", "yugabyte", [(0, [])] * 2)}
    page = build_page(report([PG, "yugabyte"]), [jny("j")], subjects, cells, review={})
    yb = _cell(page, "yugabyte")
    assert (yb["aggregate"], yb["tone"]) == ("stopped", "expected")
    assert page["subjects"][1] == {"id": "yugabyte", "label": "dbt v2, before autofix", "note": "expected to stop"}
    assert page["synopsis"][0]["text"] == \
        "Stopped at dbt run in 2 of 2 runs, as expected: v2 rejects v1 settings until dbt-autofix rewrites them"
    assert page["summary"]["lines"] == [
        "1 of 1 journey stops on dbt v2, before autofix, as expected: v2 rejects v1 settings until dbt-autofix rewrites them."]


def test_an_expected_stop_that_does_not_happen_is_not_marked_expected():
    subjects = dict(SUBJECTS, yugabyte=esubj("yugabyte", "dbt v2, before autofix"))
    cells = {("j", PG): cell("j", PG, COMPLETED), ("j", "yugabyte"): cell("j", "yugabyte", COMPLETED)}
    yb = _cell(build_page(report([PG, "yugabyte"]), [jny("j")], subjects, cells, review={}), "yugabyte")
    assert yb["tone"] == "pass"


def test_one_tested_line_when_every_column_ran_on_the_same_version():
    a, b = cell("j", PG, COMPLETED), cell("j", "yugabyte", COMPLETED)
    a.server_version = b.server_version = "PostgreSQL 8.0.2 on i686-pc-linux-gnu, Redshift 1.0.567997"
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, {("j", PG): a, ("j", "yugabyte"): b}, review={})
    assert page["tested"] == ["Redshift 1.0.567997 (every column)"]


def test_the_summary_names_the_journeys_that_stop_when_only_some_do():
    cells = {("a", PG): cell("a", PG, COMPLETED), ("b", PG): cell("b", PG, COMPLETED),
             ("a", "yugabyte"): cell("a", "yugabyte", COMPLETED),
             ("b", "yugabyte"): cell("b", "yugabyte", ["stopped at step 1"])}
    page = build_page(report([PG, "yugabyte"]), [jny("a"), jny("b")], SUBJECTS, cells, review={})
    assert page["summary"]["lines"] == ["1 of 2 journeys stops on YugabyteDB: B."]


def test_a_stop_inside_a_step_says_what_loaded_and_what_failed():
    cells = {("j", PG): cell("j", PG, COMPLETED), ("j", "yugabyte"): stopped("j", "yugabyte", [(0, ["e"])] * 2)}
    for r in cells[("j", "yugabyte")].runs:
        r.evidence.update({"seeds": ["public.raw_a", "public.raw_b"], "failed": ["hook elementary-on-run-end-0"]})
    page = build_page(report([PG, "yugabyte"]), [jny("j")], SUBJECTS, cells, review={})
    assert page["synopsis"][0]["text"] == \
        "Stopped at dbt run in 2 of 2 runs. The 2 seed tables loaded, then hook elementary-on-run-end-0 failed"
