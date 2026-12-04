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
    assert (pg["label"], pg["tone"]) == ("completed", "pass")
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
    assert page["summary"]["lines"] == ["1 of 2 journeys break on YugabyteDB."]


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
                   "--results", str(tmp_path / "none"), "--out", out])
    doc = json.load(open(os.path.join(out, "page.json")))
    assert [j["id"] for j in doc["journeys"]] == ["zulu", "alpha"]
