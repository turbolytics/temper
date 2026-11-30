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
