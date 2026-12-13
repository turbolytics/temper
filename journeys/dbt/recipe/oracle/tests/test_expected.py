"""journeys.expected_answer_key: rows committed in a feature check's project."""
import pytest

from journeys.expected import expected_statuses, expected_tables
from journeys.runner_io import canonical_key


def write(tmp_path, name, text):
    d = tmp_path / "expected"
    d.mkdir(exist_ok=True)
    (d / name).write_text(text)


def test_expected_tables_read_csv_with_types(tmp_path):
    write(tmp_path, "datediff.csv", "a,b\n366,x\n")
    write(tmp_path, "types.yml", "datediff: {a: int, b: text}\n")
    assert expected_tables(str(tmp_path)) == {"public.datediff": {
        "columns": ["a", "b"], "types": {"a": "int", "b": "text"}, "rows": [{"a": "366", "b": "x"}]}}


def test_unquoted_empty_field_is_null_and_quoted_is_empty_string(tmp_path):
    write(tmp_path, "e.csv", 'a,b,c\n,"","say ""hi"", ok"\n')
    write(tmp_path, "types.yml", "e: {a: text, b: text, c: text}\n")
    assert expected_tables(str(tmp_path))["public.e"]["rows"] == [{"a": "None", "b": "", "c": 'say "hi", ok'}]


def test_a_column_without_a_type_is_an_error_naming_it(tmp_path):
    write(tmp_path, "m.csv", "a,b\n1,2\n")
    write(tmp_path, "types.yml", "m: {a: int}\n")
    with pytest.raises(ValueError, match="m.*b"):
        expected_tables(str(tmp_path))


def test_expected_keys_match_any_run_schema_and_case():
    assert canonical_key("J_ABC.DATEDIFF", "J_ABC", fold_case=True) == "public.datediff"
    assert canonical_key("j_abc.datediff", "j_abc") == "public.datediff"


def test_expected_statuses_are_keyed_like_test_nodes(tmp_path):
    write(tmp_path, "statuses.yml", "unique_orders_id: fail\nnot_null_orders_id: pass\n")
    assert expected_statuses(str(tmp_path)) == {"test:unique_orders_id": "fail", "test:not_null_orders_id": "pass"}


def test_no_statuses_file_means_no_expected_statuses(tmp_path):
    assert expected_statuses(str(tmp_path)) == {}
