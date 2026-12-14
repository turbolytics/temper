import textwrap

import pytest

from journeys.load import AttributionError, load_journey


def write(tmp_path, body):
    p = tmp_path / "j.yml"
    p.write_text(textwrap.dedent(body))
    return str(p)


VALID = """
    id: first-project
    name: A first dbt project
    source: https://github.com/dbt-labs/jaffle-shop-classic
    commit: fd7bfacae4f497ff044a6a0275268676bf1b64c3
    phases:
      - id: connect
        steps:
          - cmd: [dbt, debug]
            quote: "$ dbt debug"
            source: https://example/#run
            read: 2026-12-03
      - id: load
        steps:
          - cmd: [dbt, seed]
            quote: "$ dbt seed"
            source: https://example/#run
            read: 2026-12-03
      - id: build
        steps:
          - cmd: [dbt, run]
            quote: "$ dbt run"
            source: https://example/#run
            read: 2026-12-03
            answer_key: [customers, orders]
"""


def test_loads_phases_and_steps_in_order(tmp_path):
    j = load_journey(write(tmp_path, VALID))
    assert j.id == "first-project"
    assert j.source == "https://github.com/dbt-labs/jaffle-shop-classic"
    assert j.commit == "fd7bfacae4f497ff044a6a0275268676bf1b64c3"
    assert [p.id for p in j.phases] == ["connect", "load", "build"]
    assert j.phases[0].steps[0].cmd == ["dbt", "debug"]
    assert j.phases[2].steps[0].cmd == ["dbt", "run"]


def test_step_without_quote_is_rejected(tmp_path):
    body = VALID.replace('            quote: "$ dbt debug"\n', "")
    with pytest.raises(AttributionError):
        load_journey(write(tmp_path, body))


def test_step_without_source_is_rejected(tmp_path):
    body = VALID.replace("            source: https://example/#run\n", "", 1)
    with pytest.raises(AttributionError):
        load_journey(write(tmp_path, body))


def test_step_without_read_is_rejected(tmp_path):
    body = VALID.replace("            read: 2026-12-03\n", "", 1)
    with pytest.raises(AttributionError):
        load_journey(write(tmp_path, body))


def test_answer_key_optional(tmp_path):
    j = load_journey(write(tmp_path, VALID))
    assert j.phases[0].steps[0].answer_key is None
    assert j.phases[2].steps[0].answer_key == ["customers", "orders"]


def test_why_and_does_optional(tmp_path):
    j = load_journey(write(tmp_path, VALID))
    assert j.why is None and j.phases[0].steps[0].does is None
    body = VALID.replace(
        '            quote: "$ dbt debug"\n',
        '            quote: "$ dbt debug"\n            does: Checks the connection.\n',
    ) + "    why: The first thing a new user runs.\n"
    j2 = load_journey(write(tmp_path, body))
    assert j2.why == "The first thing a new user runs."
    assert j2.phases[0].steps[0].does == "Checks the connection."


def test_project_optional(tmp_path):
    j = load_journey(write(tmp_path, VALID))
    assert j.project is None
    j2 = load_journey(write(tmp_path, VALID + "    project: jaffle-elementary\n"))
    assert j2.project == "jaffle-elementary"


def test_a_step_can_be_limited_to_some_subjects(tmp_path):
    from journeys.load import applies
    from journeys.subjects import Subject
    body = VALID.replace('''          - cmd: [dbt, seed]
            quote: "$ dbt seed"''', '''          - cmd: [dbt-autofix, deprecations]
            quote: "dbt-autofix deprecations"
            only: [redshift.dbt2.autofix]''')
    j = load_journey(write(tmp_path, body))
    st = j.phases[1].steps[0]
    assert st.only == ["redshift.dbt2.autofix"]
    assert applies(st, Subject(id="redshift.dbt2.autofix", adapter="a", label="l"))
    assert not applies(st, Subject(id="redshift.dbt1", adapter="a", label="l"))
    assert applies(j.phases[0].steps[0], Subject(id="redshift.dbt1", adapter="a", label="l"))  # no only: every subject


# -- journeys.parts ---------------------------------------------------------------
def test_load_reads_keep_going_part_and_expect():
    from journeys.load import _step

    st = _step("p", {"cmd": ["dbt", "run-operation", "v"], "quote": "q", "source": "s", "read": "r",
                     "keep_going": True, "part": "unique enforced", "expect": "fails"})
    assert (st.keep_going, st.part, st.expect) == (True, "unique enforced", "fails")


def test_load_rejects_expect_without_part_and_unknown_expect():
    import pytest

    from journeys.load import _step

    base = {"cmd": ["dbt", "run"], "quote": "q", "source": "s", "read": "r"}
    with pytest.raises(ValueError, match="part"):
        _step("p", {**base, "expect": "fails"})
    with pytest.raises(ValueError, match="succeeds or fails"):
        _step("p", {**base, "part": "x", "expect": "maybe"})


def test_a_journey_names_its_answer_key(tmp_path):
    from journeys.load import load_journey

    (tmp_path / "a.yml").write_text("id: j\nsource: s\ncommit: c\nphases: []\nanswer_key: expected\n")
    (tmp_path / "b.yml").write_text("id: j\nsource: s\ncommit: c\nphases: []\n")
    assert load_journey(str(tmp_path / "a.yml")).answer_key == "expected"
    assert load_journey(str(tmp_path / "b.yml")).answer_key == "reference"


def test_load_reads_needs_and_rejects_it_without_part():
    import pytest

    from journeys.load import _step

    base = {"cmd": ["dbt", "run-operation", "v"], "quote": "q", "source": "s", "read": "r"}
    assert _step("p", {**base, "part": "u", "expect": "fails", "needs": "build"}).needs == "build"
    with pytest.raises(ValueError, match="needs"):
        _step("p", {**base, "needs": "build"})


def test_expect_error_needs_a_part_that_expects_to_fail():
    import pytest

    from journeys.load import _step

    base = {"cmd": ["dbt", "run-operation", "v"], "quote": "q", "source": "s", "read": "r"}
    assert _step("p", {**base, "part": "u", "expect": "fails", "expect_error": "(?i)violat"}).expect_error == "(?i)violat"
    with pytest.raises(ValueError, match="expect_error"):
        _step("p", {**base, "part": "u", "expect": "succeeds", "expect_error": "x"})
