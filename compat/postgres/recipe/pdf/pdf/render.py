"""Lay page.json out as the report PDF. It computes nothing: every count,
label and order comes from page.json, written by oracle page. Filters only
format numbers, as the site's do."""
from pathlib import Path

import jinja2
import weasyprint

TEMPLATES = Path(__file__).parent / "templates"
MODES = ("teaser", "full")
LETTER_WIDTH = 8.5 * 96  # CSS pixels


def _pct(x) -> str:
    return f"{float(x) * 100:.1f}%"


def _commas(n) -> str:
    return f"{int(n):,}"


def _plural(n, one: str, many: str) -> str:
    return one if int(n) == 1 else many


def _env() -> jinja2.Environment:
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATES), autoescape=True,
                             trim_blocks=True, lstrip_blocks=True)
    env.filters.update(pct=_pct, commas=_commas, plural=_plural)
    return env


def html(page: dict, mode: str) -> str:
    if mode not in MODES:
        raise ValueError(f"mode is teaser or full, not {mode!r}")
    return _env().get_template("report.html").render(page=page, full=mode == "full")


def _document(page: dict, mode: str):
    return weasyprint.HTML(string=html(page, mode), base_url=str(TEMPLATES) + "/").render()


def render(page: dict, mode: str) -> bytes:
    """The PDF's bytes. The same page.json renders the same bytes."""
    return _document(page, mode).write_pdf(pdf_identifier=b"temper-compat-report")


def page_width() -> float:
    return LETTER_WIDTH


def widest_box(page: dict, mode: str) -> float:
    """The right edge of the widest laid-out box, for the test that long
    statements wrap inside the page."""
    edge = 0.0
    for p in _document(page, mode).pages:
        stack = [p._page_box]
        while stack:
            box = stack.pop()
            if hasattr(box, "margin_width") and box.width is not None:
                edge = max(edge, box.position_x + box.margin_width())
            stack.extend(getattr(box, "children", []))
    return edge
