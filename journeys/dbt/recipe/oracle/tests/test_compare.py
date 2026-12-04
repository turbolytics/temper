from journeys.compare import Table, compare_tables


def tbl(columns, types, rows):
    return Table(columns=columns, types=types, rows=rows)


def test_numeric_scale_equal():
    p = tbl(["amount"], {"amount": "numeric"}, [{"amount": "1040"}])
    r = tbl(["amount"], {"amount": "numeric"}, [{"amount": "1040.0000"}])
    c = compare_tables(p, r, ["numeric_scale"])
    assert c.equal and c.rule_applied == "numeric_scale"


def test_type_alias_timestamp():
    p = tbl(["ts"], {"ts": "timestamptz"}, [{"ts": "2024-01-01 00:00:00"}])
    r = tbl(["ts"], {"ts": "timestamp"}, [{"ts": "2024-01-01 00:00:00"}])
    c = compare_tables(p, r, ["type_alias"])
    assert c.equal and c.rule_applied == "type_alias"


def test_row_order_multiset():
    p = tbl(["id"], {"id": "int"}, [{"id": "1"}, {"id": "2"}])
    r = tbl(["id"], {"id": "int"}, [{"id": "2"}, {"id": "1"}])
    assert compare_tables(p, r, ["row_order"]).equal
    # without the rule, order matters
    assert not compare_tables(p, r, []).equal


def test_uncovered_difference_is_unequal():
    # pg_duckdb #1098: force_execution computes money columns as float
    p = tbl(["total"], {"total": "numeric"}, [{"total": "61.00000000000001"}])
    r = tbl(["total"], {"total": "numeric"}, [{"total": "61.00"}])
    c = compare_tables(p, r, ["type_alias", "numeric_scale", "row_order"])
    assert not c.equal
    assert c.rule_applied is None
    assert "61.00000000000001" in c.difference


def test_rule_applied_names_every_rule_that_mattered():
    # reordered rows AND trailing-zero numeric: both rules are necessary.
    p = tbl(["n"], {"n": "numeric"}, [{"n": "1040"}, {"n": "7"}])
    r = tbl(["n"], {"n": "numeric"}, [{"n": "7.0"}, {"n": "1040.0000"}])
    c = compare_tables(p, r, ["type_alias", "numeric_scale", "row_order"])
    assert c.equal
    assert "numeric_scale" in c.rule_applied and "row_order" in c.rule_applied


def test_equal_without_rules_names_nothing():
    p = tbl(["id"], {"id": "int"}, [{"id": "1"}])
    r = tbl(["id"], {"id": "int"}, [{"id": "1"}])
    c = compare_tables(p, r, ["type_alias", "numeric_scale", "row_order"])
    assert c.equal and c.rule_applied is None


def test_column_mismatch_is_unequal():
    p = tbl(["a"], {"a": "int"}, [{"a": "1"}])
    r = tbl(["b"], {"b": "int"}, [{"b": "1"}])
    c = compare_tables(p, r, ["type_alias", "numeric_scale", "row_order"])
    assert not c.equal and c.difference


ALL = ["type_alias", "numeric_scale", "float_precision", "row_order"]


def test_float_noise_is_equivalent():
    p = tbl(["x"], {"x": "double precision"}, [{"x": "0.30000000000000004"}])
    r = tbl(["x"], {"x": "double precision"}, [{"x": "0.3"}])
    c = compare_tables(p, r, ALL)
    assert c.equal and c.rule_applied == "float_precision"


def test_numeric_is_never_float_tolerant():
    p = tbl(["x"], {"x": "numeric"}, [{"x": "61.00000000000001"}])
    r = tbl(["x"], {"x": "numeric"}, [{"x": "61.00"}])
    assert not compare_tables(p, r, ALL).equal


def test_money_computed_as_float_is_a_type_difference():
    p = tbl(["x"], {"x": "double precision"}, [{"x": "61"}])
    r = tbl(["x"], {"x": "numeric"}, [{"x": "61.00"}])
    c = compare_tables(p, r, ALL)
    assert not c.equal and "type" in c.difference
