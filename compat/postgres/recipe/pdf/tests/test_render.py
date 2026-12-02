"""The report PDF, rendered from page.json alone (the golden acmedb page)."""
import copy
import io
import json
import re
from pathlib import Path

import pytest
from pypdf import PdfReader

from pdf import render

PAGE = Path("/fixtures/pages/postgres-17/acmedb.release/page.json")


@pytest.fixture
def page():
    return json.loads(PAGE.read_text())


def text(pdf: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)


def test_full_report_sections_appear_in_order(page):
    t = text(render.render(page, "full")).lower()  # some headings are uppercased by style
    heads = ["results at a glance", "top findings", "every finding", "appendix", "method and reproduction"]
    at = [t.find(h) for h in heads]
    assert all(i >= 0 for i in at), dict(zip(heads, at))
    assert at == sorted(at)


def test_glance_shows_the_score_scope_and_causes(page):
    t = text(render.render(page, "teaser"))
    assert "90.0%" in t and "2,301" in t
    assert "Where the differences come from" in t and "inherited from PostgreSQL 15.12" in t


def test_teaser_stops_after_top_findings(page):
    t = text(render.render(page, "teaser"))
    assert "Top findings" in t and "Every finding" not in t


def test_renders_the_same_bytes_twice(page):
    assert render.render(page, "full") == render.render(page, "full")


def test_withheld_section_only_in_a_private_page(page):
    assert "Withheld from public pages" not in text(render.render(page, "full"))
    private = copy.deepcopy(page)
    issue = copy.deepcopy(page["findings"][0]["issues"][0])
    issue.update(withheld=True, withheld_why="security-related; the maintainers are fixing it")
    private["withheld"] = [issue]
    t = text(render.render(private, "full"))
    assert "Withheld from public pages" in t and "security-related" in t


def test_renders_an_empty_report(page):
    empty = copy.deepcopy(page)
    for key in ("biggest", "intermittent", "documented", "inherited", "expected", "withheld"):
        empty[key] = []
    empty["findings"] = [dict(g, issues=[]) for g in empty["findings"]]
    empty.pop("causes", None)
    empty.pop("tracker", None)
    t = text(render.render(empty, "full"))
    assert "Every finding" in t and "None" in t


def test_long_sql_wraps_inside_the_page(page):
    long = copy.deepcopy(page)
    issue = long["findings"][0]["issues"][0]
    issue["sql"] = "SELECT " + ", ".join(f"column_number_{i}" for i in range(300)) + " FROM t"
    issue["postgres"] = "x" * 1500
    width = render.widest_box(long, "full")
    assert width <= render.page_width() + 0.5


def test_the_bar_colours_match_the_site():
    css = Path("/pdf/pdf/templates/print.css").read_text()
    site = Path("/site-style.css").read_text()
    for name in ("ok", "bad"):
        print_colour = re.search(rf"--{name}:\s*(#[0-9a-fA-F]{{6}})", css).group(1)
        site_colour = re.search(rf"\.report \.{name} {{ background: (#[0-9a-fA-F]{{6}}); }}", site).group(1)
        assert print_colour.lower() == site_colour.lower(), name


def test_unverified_section_only_when_present(page):
    assert "Couldn't isolate" not in text(render.render(page, "full"))
    more = copy.deepcopy(page)
    issue = copy.deepcopy(page["findings"][0]["issues"][0])
    issue.update(feature_name="lonely_fn", confirmation="Couldn't isolate")
    more["unverified"] = [issue]
    t = text(render.render(more, "full"))
    assert "Couldn't isolate · 1" in t and "lonely_fn" in t and "They still count in the" in t
