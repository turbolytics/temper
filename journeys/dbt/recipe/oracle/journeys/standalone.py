"""`oracle standalone` — turn one rendered report page into a single file to send.

A private report (one that is sent to a vendor, not published) is rendered by
the site builder from a private directory, then made self-contained here: the
stylesheet is inlined, links back into the site point at the public site, and
the page asks search engines not to index it.

    oracle standalone --page <built>/journeys/<id>/index.html --css <built>/style.css \
      --site-url https://temper.turbolytics.io/ --out <file>.html
"""
import argparse
import re


def standalone(html: str, css: str, site_url: str) -> str:
    site_url = site_url.rstrip("/") + "/"
    # A private report has no public address: never point search engines or
    # link previews at a page that is not published.
    html = re.sub(r'\s*<link rel="canonical"[^>]*>', "", html)
    html = re.sub(r'\s*<meta property="og:url"[^>]*>', "", html)
    html = re.sub(r'<link rel="stylesheet" href="[^"]*style\.css[^"]*">',
                  lambda _m: f"<style>{css}</style>", html, count=1)
    html = re.sub(r'((?:href|src|content)=")(?:\.\./)+', lambda m: m.group(1) + site_url, html)
    html = re.sub(r'((?:href|src)=")\./', lambda m: m.group(1) + site_url, html)
    return html.replace("<head>", '<head>\n<meta name="robots" content="noindex, nofollow">', 1)


def main(argv) -> int:
    ap = argparse.ArgumentParser(prog="oracle standalone")
    ap.add_argument("--page", required=True)
    ap.add_argument("--css", required=True)
    ap.add_argument("--site-url", default="https://temper.turbolytics.io/")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    with open(a.page) as fh, open(a.css) as cf:
        out = standalone(fh.read(), cf.read(), a.site_url)
    with open(a.out, "w") as fh:
        fh.write(out)
    return 0
