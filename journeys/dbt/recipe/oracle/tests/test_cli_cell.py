"""`oracle cell`: one execution from a platform cell spec, no files from the repo."""
import json
import os

import pytest

from journeys import cli_cell
from journeys.load import AttributionError
from journeys.run import StepExec, read_ledger


def step(cmd, phase="load", **kw):
    return {"phase": phase, "cmd": cmd, "quote": "$ " + " ".join(cmd), "source": "https://example/#s",
            "read": "2026-12-03", **kw}


def binding(role, component, version="", connect=None, kind="image"):
    return {"role": role, "component": component, "track": "t", "version": version, "image": "",
            "kind": kind, "image_repository": "", "connect": connect or {}, "secret_env": [], "host_env": ""}


PG = {"adapter": "dbt-postgres", "connect": {"via": "compose", "service": "postgres_local"},
      "fresh": {"new_database": True}}
DBT = {"bin": {"1": "dbt", "2": "/opt/dbt2/bin/dbt"}}

SPEC = {
    "scenario": "first-project", "target": "dbt", "variant": "postgres-17", "reference": True, "expected": "",
    "settings": {}, "k": 5,
    "implementation": {"slug": "dbt", "runner": "dbt", "revision": 1, "fingerprint": "f",
                       "source": "https://github.com/dbt-labs/jaffle-shop-classic", "source_commit": "fd7b",
                       "project": "", "steps": [step(["dbt", "debug"], "connect"), step(["dbt", "seed"]),
                                                step(["dbt", "run"], "build")]},
    "bindings": [binding("dbt", "dbt", "1.12.8", DBT, "runner-tool"), binding("warehouse", "postgres", connect=PG)],
    "reference_bindings": [binding("dbt", "dbt", "1.12.8", DBT, "runner-tool"),
                           binding("warehouse", "postgres", connect=PG)],
    "reference_settings": {},
}


def test_subject_from_bindings():
    s = cli_cell.subject_from(SPEC["bindings"], "postgres")
    assert (s.id, s.adapter, s.connect, s.fresh, s.dbt_bin) == (
        "postgres", "dbt-postgres", PG["connect"], {"new_database": True}, "dbt")


def test_dbt_v2_gets_its_own_binary():
    b = [binding("dbt", "dbt", "2.0.12", DBT, "runner-tool"), binding("warehouse", "redshift", connect=PG)]
    assert cli_cell.subject_from(b, "redshift").dbt_bin == "/opt/dbt2/bin/dbt"


DBT_IMAGE = "localhost:5000/temper-dbt-trino@sha256:" + "a" * 64


@pytest.mark.parametrize("component, version, connect", [
    ("dbt-trino", "1.12.1", {"python_dist": "dbt-trino"}),  # an adapter is the column
    ("dbt", "1.12.8", DBT),
    ("dbt", "2.0.12", DBT),  # not the runner image's /opt/dbt2
    ("dbt", "3.0.0", DBT),   # a version the runner image never had
])
def test_a_dbt_binding_with_an_image_runs_that_images_dbt(component, version, connect):
    b = {**binding("dbt", component, version, connect, "runner-tool"), "image": DBT_IMAGE}
    assert cli_cell.subject_from([b, binding("warehouse", "trino", connect=PG)], "trino").dbt_bin == "/opt/dbt/bin/dbt"


def test_a_hosted_warehouse_gets_its_host_and_secret_names_from_the_binding():
    cloud = {"adapter": "dbt-clickhouse", "connect": {"via": "hosted", "port": 8443, "secure": True},
             "fresh": {"new_database": True}}
    w = {**binding("warehouse", "clickhouse-cloud", connect=cloud, kind="hosted"),
         "secret_env": ["CH_CLOUD_PASSWORD"], "host_env": "CH_CLOUD_HOST"}
    s = cli_cell.subject_from([binding("dbt", "dbt", "1.12.8", DBT, "runner-tool"), w], "clickhouse-cloud")
    assert (s.connect["host_env"], s.connect["secret_env"], s.connect["secure"]) == \
        ("CH_CLOUD_HOST", "CH_CLOUD_PASSWORD", True)
    assert "host_env" not in cli_cell.subject_from(SPEC["bindings"], "postgres").connect


def test_the_binary_is_the_closest_match_exact_version_then_minor_then_major():
    bins = {"bin": {"1": "dbt", "2": "/opt/dbt2/bin/dbt", "2.1": "/opt/dbt21/bin/dbt", "2.1.0a3": "/opt/a3/bin/dbt"}}
    pick = lambda v: cli_cell.subject_from([binding("dbt", "dbt", v, bins, "runner-tool"),
                                            binding("warehouse", "pg", connect=PG)], "pg").dbt_bin
    # 2.1.0b1 is the 2.1 line's beta; 2.0.12 stays on the 2.0 binary.
    assert [pick(v) for v in ("2.1.0b1", "2.0.12", "2.1.0a3", "1.12.8")] == \
        ["/opt/dbt21/bin/dbt", "/opt/dbt2/bin/dbt", "/opt/a3/bin/dbt", "dbt"]


def test_a_dbt_version_with_no_binary_is_an_error():
    b = [binding("dbt", "dbt", "3.0.0", DBT, "runner-tool"), binding("warehouse", "pg", connect=PG)]
    with pytest.raises(ValueError, match="3"):
        cli_cell.subject_from(b, "pg")


def test_journey_from_spec_groups_steps_into_phases_in_order():
    j = cli_cell.journey_from(SPEC)
    assert (j.id, j.source, j.commit, j.project) == ("first-project", SPEC["implementation"]["source"], "fd7b", None)
    assert [(p.id, [s.cmd for s in p.steps]) for p in j.phases] == [
        ("connect", [["dbt", "debug"]]), ("load", [["dbt", "seed"]]), ("build", [["dbt", "run"]])]


def test_a_step_without_attribution_is_refused():
    bad = json.loads(json.dumps(SPEC))
    del bad["implementation"]["steps"][0]["quote"]
    with pytest.raises(AttributionError):
        cli_cell.journey_from(bad)


def test_the_project_dir_comes_from_the_spec():
    spec = json.loads(json.dumps(SPEC))
    spec["implementation"]["project"] = "jaffle-elementary"
    assert cli_cell.journey_from(spec).project == "jaffle-elementary"


class FakeIO:
    def __init__(self):
        self.steps = []

    def fresh(self, s):
        pass

    def exec_step(self, s, st, i):
        self.steps.append(st.cmd)
        return StepExec(exit_code=0)

    def build_reference(self, journey):
        return "completed"


def test_main_runs_one_execution_and_writes_one_ledger_row(tmp_path):
    spec_path = tmp_path / "cell.json"
    spec_path.write_text(json.dumps(SPEC))
    out = tmp_path / "out"
    io = FakeIO()
    assert cli_cell.main(["--spec", str(spec_path), "--out", str(out)], io=io) == 0
    assert io.steps == [["dbt", "debug"], ["dbt", "seed"], ["dbt", "run"]]  # once, not K times
    cell = read_ledger(os.path.join(out, "ledger.jsonl"))
    assert len(cell.runs) == 1
    assert cell.runs[0].ending == "completed"
    assert cell.reference_ending == "completed"
    assert (cell.journey, cell.subject) == ("first-project", "postgres")


def test_every_oracle_command_creates_a_missing_home_first(tmp_path, monkeypatch):
    """dbt v2's Snowflake driver crashes when HOME doesn't exist, and the platform's
    read-only runner sets HOME to a folder on a tmpfs that nobody created."""
    from journeys import __main__ as oracle
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    assert oracle.main(["no-such-command"]) == 2
    assert home.is_dir()


# -- journeys.expected_answer_key ---------------------------------------------------
class SnapshotIO(FakeIO):
    def __init__(self):
        super().__init__()
        self.built_reference = False
        self.snapshot_keys = None

    def build_reference(self, journey):
        self.built_reference = True
        return "completed"

    def load_reference_snapshot(self, tables, only_listed=False):
        self.snapshot_keys = set(tables)


def test_cell_with_expected_answer_key_builds_no_reference(tmp_path, monkeypatch):
    project = tmp_path / "proj"
    (project / "expected").mkdir(parents=True)
    (project / "expected" / "datediff.csv").write_text("d\n366\n")
    (project / "expected" / "types.yml").write_text("datediff: {d: int}\n")
    monkeypatch.setattr(cli_cell, "project_dir_for", lambda journey: str(project))
    spec = {**SPEC, "reference_bindings": [],
            "implementation": {**SPEC["implementation"], "answer_key": "expected", "project": "features/macros"}}
    spec_path = tmp_path / "cell.json"
    spec_path.write_text(json.dumps(spec))
    io = SnapshotIO()
    assert cli_cell.main(["--spec", str(spec_path), "--out", str(tmp_path / "out")], io=io) == 0
    assert io.built_reference is False and io.snapshot_keys == {"public.datediff"}
    assert read_ledger(os.path.join(tmp_path / "out", "ledger.jsonl")).reference_ending == "expected rows"
