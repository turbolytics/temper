"""A reference built once and shared: oracle reference saves it, oracle cell
compares against the saved copy, and the runner's comparison reads it."""
import gzip
import json
import os

from journeys import cli_cell, cli_reference
from journeys.compare import Table
from journeys.run import StepExec, read_ledger
from journeys.runner_io import LocalRunnerIO
from journeys.subjects import Subject
from tests.test_cli_cell import SPEC

PG = Subject(id="postgres", adapter="dbt-postgres", label="pg", connect={"via": "compose", "service": "pg"},
             fresh={"new_database": True})
CUSTOMERS = {"columns": ["id", "name"], "types": {"id": "int", "name": "text"},
             "rows": [{"id": "1", "name": "a"}, {"id": "2", "name": "b"}]}


def io_with_tables(tables, tmp_path):
    io = LocalRunnerIO(subject=PG, reference=PG, project_dir=str(tmp_path), profiles_dir=str(tmp_path),
                       log_dir=str(tmp_path / "logs"))
    io._table = lambda subj, run, rel, cons=None: Table(**tables[rel])
    return io


def test_compare_outputs_reads_a_loaded_snapshot(tmp_path):
    io = io_with_tables({"public.customers": CUSTOMERS, "public.orders": CUSTOMERS}, tmp_path)
    io._db, io._built = "j_1", {"public.customers": "public.customers", "public.orders": "public.orders"}
    changed = dict(CUSTOMERS, rows=[{"id": "1", "name": "a"}])
    io.load_reference_snapshot({"public.customers": CUSTOMERS, "public.orders": changed,
                                "public.extra": CUSTOMERS})
    out = io.compare_outputs(PG)
    assert out["public.customers"]["equal"] is True
    assert out["public.orders"]["equal"] is False
    assert out["public.extra"]["difference"] == "not built on this database"


def test_an_empty_snapshot_means_nothing_to_compare_with(tmp_path):
    io = io_with_tables({"public.customers": CUSTOMERS}, tmp_path)
    io._db, io._built = "j_1", {"public.customers": "public.customers"}
    io.load_reference_snapshot({})
    assert io.compare_outputs(PG)["public.customers"]["difference"] == "not built on the reference"


def test_reference_snapshot_saves_every_table_the_reference_built(tmp_path):
    io = io_with_tables({"ref_1.customers": CUSTOMERS}, tmp_path)
    io._ref_db, io._ref_built = "ref_1", {"public.customers": "ref_1.customers"}
    snap = io.reference_snapshot()
    assert snap == {"public.customers": CUSTOMERS}
    json.dumps(snap)  # serializable


class RefIO:
    def __init__(self, ending="completed"):
        self.ending, self.loaded, self.built = ending, None, False

    def fresh(self, s):
        pass

    def exec_step(self, s, st, i):
        return StepExec(exit_code=0)

    def build_reference(self, journey):
        self.built = True
        self.steps = [s.cmd for p in journey.phases for s in p.steps]
        return self.ending

    def reference_snapshot(self):
        return {"public.customers": CUSTOMERS}

    def load_reference_snapshot(self, tables):
        self.loaded = tables


def write_spec(tmp_path, spec=SPEC):
    p = tmp_path / "cell.json"
    p.write_text(json.dumps(spec))
    return str(p)


def test_oracle_reference_builds_once_and_saves_the_snapshot(tmp_path):
    io = RefIO()
    assert cli_reference.main(["--spec", write_spec(tmp_path), "--out", str(tmp_path / "ref")], io=io) == 0
    with gzip.open(tmp_path / "ref" / "reference.json.gz", "rt") as fh:
        saved = json.load(fh)
    assert saved == {"ending": "completed", "tables": {"public.customers": CUSTOMERS}}
    assert io.steps == [["dbt", "debug"], ["dbt", "seed"], ["dbt", "run"]]


def test_a_stopped_reference_is_saved_with_its_ending(tmp_path):
    cli_reference.main(["--spec", write_spec(tmp_path), "--out", str(tmp_path / "ref")], io=RefIO("stopped at step 2"))
    with gzip.open(tmp_path / "ref" / "reference.json.gz", "rt") as fh:
        assert json.load(fh)["ending"] == "stopped at step 2"


def test_oracle_cell_compares_with_a_saved_reference_without_building_one(tmp_path):
    os.makedirs(tmp_path / "ref")
    with gzip.open(tmp_path / "ref" / "reference.json.gz", "wt") as fh:
        json.dump({"ending": "completed", "tables": {"public.customers": CUSTOMERS}}, fh)
    io = RefIO()
    out = tmp_path / "out"
    cli_cell.main(["--spec", write_spec(tmp_path), "--out", str(out),
                   "--reference-snapshot", str(tmp_path / "ref" / "reference.json.gz")], io=io)
    assert io.built is False
    assert io.loaded == {"public.customers": CUSTOMERS}
    assert read_ledger(os.path.join(out, "ledger.jsonl")).reference_ending == "completed"


def test_oracle_cell_without_a_reference_records_why(tmp_path):
    io = RefIO()
    out = tmp_path / "out"
    cli_cell.main(["--spec", write_spec(tmp_path), "--out", str(out),
                   "--reference-ending", "reference build failed: postgres never became healthy"], io=io)
    assert io.built is False
    assert io.loaded == {}
    assert read_ledger(os.path.join(out, "ledger.jsonl")).reference_ending.startswith("reference build failed")


# -- goldens: a build compared with tables a person approved ------------------
def write_golden(tmp_path, tables):
    p = tmp_path / "golden.json.gz"
    with gzip.open(p, "wt") as fh:
        json.dump({"ending": "completed", "tables": tables}, fh)
    return str(p)


def run_reference_with_golden(tmp_path, golden_tables):
    out = tmp_path / "ref"
    assert cli_reference.main(["--spec", write_spec(tmp_path), "--out", str(out),
                               "--golden", write_golden(tmp_path, golden_tables)], io=RefIO()) == 0
    with open(out / "golden.json") as fh:
        return json.load(fh)["outputs"]


def test_reference_compares_its_build_with_a_golden(tmp_path):
    assert run_reference_with_golden(tmp_path, {"public.customers": CUSTOMERS})["public.customers"]["equal"] is True
    changed = dict(CUSTOMERS, rows=[{"id": "1", "name": "a"}, {"id": "2", "name": "z"}])
    out = run_reference_with_golden(tmp_path, {"public.customers": changed})["public.customers"]
    assert out["equal"] is False and out["difference"]


def test_a_table_on_one_side_only_is_reported(tmp_path):
    out = run_reference_with_golden(tmp_path, {"public.orders": CUSTOMERS})
    assert out["public.customers"]["difference"] == "not in the golden"
    assert out["public.orders"]["difference"] == "not built on this database"


def test_without_a_golden_no_golden_json_is_written(tmp_path):
    cli_reference.main(["--spec", write_spec(tmp_path), "--out", str(tmp_path / "ref")], io=RefIO())
    assert not (tmp_path / "ref" / "golden.json").exists()


def test_compare_snapshots_is_plain_data():
    from journeys.compare import compare_snapshots
    out = compare_snapshots({"public.customers": CUSTOMERS}, {"public.customers": CUSTOMERS})
    assert out == {"public.customers": {"equal": True, "difference": None, "rule": None, "types": []}}


def test_a_reference_that_fails_to_log_in_saves_no_account_identifier(tmp_path, monkeypatch):
    """snowflake-connector's login errors carry the account's URL, in any case: the saved reference must not."""
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "acme-x1")
    spec = json.loads(json.dumps(SPEC))
    wh = next(b for b in spec["bindings"] if b["role"] != "dbt")
    wh["host_env"] = "SNOWFLAKE_ACCOUNT"

    class FailingIO(RefIO):
        def build_reference(self, journey):
            raise RuntimeError("250001: Could not connect to https://ACME-X1.snowflakecomputing.com:443/session")

    cli_reference.main(["--spec", write_spec(tmp_path, spec), "--out", str(tmp_path / "ref")], io=FailingIO())
    with gzip.open(tmp_path / "ref" / "reference.json.gz", "rt") as fh:
        text = fh.read()
    assert "acme-x1" not in text.lower()
    assert json.loads(text)["ending"].startswith("stopped: 250001: Could not connect")
