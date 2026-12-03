"""The subjects' services: one list feeds the scenario and the confirmation rounds."""
import yaml

from compat.subjects import SCENARIO_HEAD, SUBJECTS, services


def test_services_match_the_scenario():
    assert services("pg_duckdb.release") == ["reference", "pg_duckdb_a", "pg_duckdb_a2", "pg_duckdb"]
    topology = yaml.safe_load(SCENARIO_HEAD.split("covers:")[0] + "\n")[0]["subjects"]
    for s in SUBJECTS:
        assert list(topology[s]) == services(s)
        assert all(n == 1 for n in topology[s].values())


def test_services_cli_prints_them(capsys):
    from compat.subjects import main
    assert main(["--services", "doltgres.release"]) == 0
    assert capsys.readouterr().out.strip() == "reference doltgres_ref_a doltgres_ref_a2 doltgres"


def test_base_services_cli_prints_the_base_releases_servers(capsys):
    from compat.subjects import main
    assert main(["--base-services", "yugabyte.release"]) == 0
    assert capsys.readouterr().out.split() == ["reference", "reference_a2", "pg15"]


def test_scenario_runs_pass2_between_replay_and_checks():
    from compat.inventory import load
    from pathlib import Path
    from compat.subjects import scenario
    events = yaml.safe_load(scenario(load(Path("/lattices"))))[0]["events"]
    kinds = [next(iter(e)) for e in events]
    assert kinds[:4] == ["up", "run", "down", "host"]
    assert events[1]["run"] == ["oracle", "replay", "{subject}"]
    # A host step runs in the directory temper was started from: make starts it at the repository root.
    assert events[3]["host"] == ["sh", "compat/postgres/recipe/isolate.sh", "{subject}"]
    assert all(k == "check" for k in kinds[4:])
    down = events[2]["down"]
    assert "reference" not in down  # the checks name types on it
    for s in SUBJECTS:
        assert set(services(s)) - {"reference"} <= set(down)
