from journeys.standalone import standalone

PAGE = """<!doctype html><html><head><title>T</title>
<link rel="stylesheet" href="../../style.css?v=abc123">
<link rel="icon" href="../../favicon.svg"></head>
<body><a href="../../findings/">Findings</a> <a href="#matrix">Matrix</a>
<a href="https://github.com/x" target="_blank">x</a></body></html>"""


def test_inlines_the_stylesheet():
    out = standalone(PAGE, "body{color:red}", "https://temper.turbolytics.io/")
    assert "<style>body{color:red}</style>" in out
    assert "style.css" not in out


def test_site_links_point_at_the_public_site():
    out = standalone(PAGE, "", "https://temper.turbolytics.io/")
    assert 'href="https://temper.turbolytics.io/findings/"' in out
    assert 'href="https://temper.turbolytics.io/favicon.svg"' in out
    assert 'href="#matrix"' in out and 'href="https://github.com/x"' in out


def test_a_private_report_is_not_indexed():
    out = standalone(PAGE, "", "https://temper.turbolytics.io/")
    assert '<meta name="robots" content="noindex, nofollow">' in out


def test_a_private_report_claims_no_public_address():
    page = PAGE.replace("<title>T</title>", '<title>T</title>\\n<link rel="canonical" href="https://temper.turbolytics.io/journeys/dbt-motherduck/">\\n<meta property="og:url" content="https://temper.turbolytics.io/journeys/dbt-motherduck/">')
    out = standalone(page, "", "https://temper.turbolytics.io/")
    assert 'rel="canonical"' not in out
    assert 'og:url' not in out
