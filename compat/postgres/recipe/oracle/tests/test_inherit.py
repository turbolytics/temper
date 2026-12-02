"""oracle inherit: each issue group's statement rerun alone on the product's
base PostgreSQL; synthetic ledgers and a fake runner, so no database is needed."""
import json

import pytest

from compat import inherit
from tests.test_confirm import A, B, ERR, bucket, fake, line, setup


def test_a_group_the_base_fails_the_same_way_is_inherited(tmp_path):
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [bucket("b1", [0], 0, "SELECT 1")])
    seen = []

    def run(subject, *args, **kw):
        seen.append(subject)
        return fake(b=B)(subject, *args, **kw)

    out = inherit.check("s", "postgres15.base", ledger, reports, run=run, files=files)
    assert out["buckets"]["b1"]["status"] == "inherited"
    assert seen == ["postgres15.base"]  # the base ran it, not the product
    assert json.loads((reports / "inherit.json").read_text()) == out


def test_a_group_the_base_answers_like_postgres_17_is_the_products_own(tmp_path):
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [bucket("b1", [0], 0, "SELECT 1")])
    out = inherit.check("s", "postgres15.base", ledger, reports, run=fake(b=A), files=files)
    assert out["buckets"]["b1"]["status"] == "own"


def test_a_group_the_base_fails_differently_is_the_products_own(tmp_path):
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [bucket("b1", [0], 0, "SELECT 1")])
    out = inherit.check("s", "postgres15.base", ledger, reports, run=fake(b=ERR), files=files)
    assert out["buckets"]["b1"]["status"] == "own"


def test_a_check_that_cant_tell_is_unknown(tmp_path):
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [bucket("b1", [0], 0, "SELECT 1")])
    out = inherit.check("s", "postgres15.base", ledger, reports, run=fake(a2=B), files=files)
    assert out["buckets"]["b1"] == {"status": "unknown", "why": "PostgreSQL disagreed with itself", "statement": "f:1"}


def test_the_file_names_the_base(tmp_path):
    ledger, reports, files = setup(tmp_path, [line("SELECT 1")], [bucket("b1", [0], 0, "SELECT 1")])
    out = inherit.check("s", "postgres15.base", ledger, reports, run=fake(), files=files)
    assert (out["subject"], out["base"], out["postgres"]) == ("s", "postgres15.base", "15.12")


def test_a_subject_without_a_base_is_refused():
    with pytest.raises(SystemExit, match="no base"):
        inherit.base_of("pg_duckdb.release")
    assert inherit.base_of("yugabyte.release") == "postgres15.base"


def _crash(tmp_path):
    crash_line = dict(line("SELECT 1", outcome="crash"), b=None)
    return setup(tmp_path, [crash_line], [bucket("c1", [0], 0, "SELECT 1", type_="crash", signature="None / None: ")])


def test_a_crash_the_base_doesnt_repeat_is_the_products_own(tmp_path):
    ledger, reports, files = _crash(tmp_path)
    out = inherit.check("s", "postgres15.base", ledger, reports, run=fake(b=A), files=files)
    assert out["buckets"]["c1"]["status"] == "own"


def test_a_crash_the_base_repeats_is_inherited(tmp_path):
    from compat.confirm import DROPPED
    ledger, reports, files = _crash(tmp_path)
    out = inherit.check("s", "postgres15.base", ledger, reports, run=fake(b=None, error=DROPPED + " during the statement"), files=files)
    assert out["buckets"]["c1"]["status"] == "inherited"


def test_a_crash_check_that_never_reached_the_statement_is_unknown(tmp_path):
    from compat.confirm import DROPPED
    ledger, reports, files = _crash(tmp_path)
    out = inherit.check("s", "postgres15.base", ledger, reports, run=fake(a=None, b=None, error=DROPPED), files=files)
    assert out["buckets"]["c1"]["status"] == "unknown"
