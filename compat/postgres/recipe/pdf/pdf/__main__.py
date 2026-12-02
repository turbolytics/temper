"""python -m pdf PAGE_DIR: write teaser.pdf and report.pdf beside PAGE_DIR/page.json."""
import json
import sys
from pathlib import Path

from pdf.render import render


def main(argv) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    d = Path(argv[0])
    page = json.loads((d / "page.json").read_text())
    for mode, name in (("teaser", "teaser.pdf"), ("full", "report.pdf")):
        (d / name).write_bytes(render(page, mode))
    print(f"{d}: teaser.pdf, report.pdf")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
