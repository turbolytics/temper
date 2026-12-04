from journeys import normalize


def test_type_alias_collapses_timestamp_variants():
    assert normalize.canon_type("timestamptz") == normalize.canon_type("timestamp")
    assert normalize.canon_type("timestamp with time zone") == normalize.canon_type(
        "timestamp without time zone"
    )


def test_type_alias_does_not_collapse_unrelated_types():
    assert normalize.canon_type("numeric") != normalize.canon_type("text")


def test_numeric_scale_strips_trailing_zeros():
    assert normalize.canon_numeric("1040") == normalize.canon_numeric("1040.0000")


def test_numeric_scale_keeps_a_real_difference():
    assert normalize.canon_numeric("61.00000000000001") != normalize.canon_numeric(
        "61.00"
    )


def test_float_precision_rounds_to_12_significant_digits():
    assert normalize.canon_float("0.30000000000000004") == normalize.canon_float("0.3")
    assert normalize.canon_float("61.00000000000001") == normalize.canon_float("61")


def test_float_precision_keeps_a_real_difference():
    assert normalize.canon_float("61.01") != normalize.canon_float("61.00")


def test_rule_names_are_the_four_documented():
    assert set(normalize.RULE_NAMES) == {"type_alias", "numeric_scale", "float_precision", "row_order"}
    for name in normalize.RULE_NAMES:
        assert normalize.DOC.get(name)
