package main

import (
	"bytes"
	"image/png"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"testing"

	"github.com/turbolytics/temper"
	"github.com/turbolytics/temper/findings"
)

var pages = []string{"index.html", "findings/index.html", "tutorial/index.html", "reports/index.html", "case-studies/feldera/index.html", "contact/index.html", "how-it-works/index.html", "pricing/index.html", "integrations/index.html",
	"compatibility/method/index.html", "compatibility/postgres-17/index.html"}

// build builds the real repository into a temp directory.
func build(t *testing.T, analytics bool) string {
	t.Helper()
	out := t.TempDir()
	if err := Build(Options{Root: "..", Out: out, Analytics: analytics}); err != nil {
		t.Fatal(err)
	}
	return out
}

func read(t *testing.T, path string) string {
	t.Helper()
	b, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

// fakeRoot is a repository with its own findings and config, and the real
// MATRIX.md. Its projects.csv gives every project 100 stars, and marks
// turbolytics projects as ours.
func fakeRoot(t *testing.T, csv, config string) string {
	t.Helper()
	root := t.TempDir()
	matrix, err := os.ReadFile("../MATRIX.md")
	if err != nil {
		t.Fatal(err)
	}
	rows, err := findings.Parse(strings.NewReader(csv))
	if err != nil {
		t.Fatal(err)
	}
	projects := "repo,stars,language,checked,ours\n"
	seen := map[string]bool{}
	var repos []string
	for _, f := range rows {
		if !seen[f.Repo] {
			seen[f.Repo] = true
			repos = append(repos, f.Repo)
		}
	}
	sort.Slice(repos, func(i, j int) bool { return strings.ToLower(repos[i]) < strings.ToLower(repos[j]) })
	for _, r := range repos {
		ours := "no"
		if strings.HasPrefix(r, "turbolytics/") {
			ours = "yes"
		}
		projects += r + ",100,Go,2026-11-17," + ours + "\n"
	}
	for _, path := range []string{"temper.yml", "temper/features.yml", "temper/invariants.yml", "temper/lattices/outcomes.yml", "temper/subjects/adapter.go.yml", "internal/matrix/matrix_test.go"} {
		data, err := os.ReadFile(filepath.Join("..", path))
		if err != nil {
			t.Fatal(err)
		}
		full := filepath.Join(root, path)
		if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(full, data, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	compat, err := filepath.Abs("../compat")
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(compat, filepath.Join(root, "compat")); err != nil {
		t.Fatal(err)
	}
	for path, data := range map[string]string{
		"MATRIX.md":             string(matrix),
		"findings/findings.csv": csv,
		"findings/projects.csv": projects,
		"site/config.json":      config,
	} {
		full := filepath.Join(root, path)
		if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(full, []byte(data), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	return root
}

const csvHeader = "repo,kind,number,url,summary,status,opened,updated,matrix_url,item\n"

func TestBuildWritesEveryPageWithFooter(t *testing.T) {
	temper.Covers(t, "site.findings")
	out := build(t, false)
	for _, p := range append(pages, "style.css", "favicon.svg") {
		if _, err := os.Stat(filepath.Join(out, p)); err != nil {
			t.Errorf("missing %s", p)
		}
	}
	for _, p := range pages {
		page := read(t, filepath.Join(out, p))
		for _, want := range []string{"Temper by Turbolytics", "https://turbolytics.io", "Integration monitoring for data systems.", `data-ph="cta-contact"`} {
			if !strings.Contains(page, want) {
				t.Errorf("%s: footer lacks %q", p, want)
			}
		}
	}
}

// A CDN in front of Pages caches style.css for hours. Each page links the
// stylesheet by a hash of its contents, so a changed stylesheet is a new URL
// and no cache can pair new HTML with old CSS.
func TestPagesLinkStylesheetByContentHash(t *testing.T) {
	temper.Covers(t, "site.findings")
	out := build(t, false)
	want := "style.css?v=" + contentHash([]byte(read(t, filepath.Join(out, "style.css"))))
	if !regexp.MustCompile(`^style\.css\?v=[0-9a-f]{12}$`).MatchString(want) {
		t.Fatalf("hash link %q is not 12 hex digits", want)
	}
	for _, p := range pages {
		if page := read(t, filepath.Join(out, p)); !strings.Contains(page, want+`"`) {
			t.Errorf("%s does not link %s", p, want)
		}
	}
}

func TestFindingsPageListsEveryURL(t *testing.T) {
	temper.Covers(t, "site.findings")
	rows, err := findings.Load("../findings/findings.csv")
	if err != nil {
		t.Fatal(err)
	}
	page := read(t, filepath.Join(build(t, false), "findings/index.html"))
	for _, f := range rows {
		if !strings.Contains(page, `href="`+f.URL+`"`) {
			t.Errorf("findings page lacks a link to %s", f.URL)
		}
		if f.MatrixURL != "" && !strings.Contains(page, `href="`+f.MatrixURL+`"`) {
			t.Errorf("findings page lacks the matrix link %s", f.MatrixURL)
		}
	}
}

func TestBuildIsDeterministic(t *testing.T) {
	temper.Covers(t, "site.findings")
	a, b := build(t, false), build(t, false)
	for _, p := range append(pages, "style.css", "favicon.svg") {
		if read(t, filepath.Join(a, p)) != read(t, filepath.Join(b, p)) {
			t.Errorf("%s differs between two builds", p)
		}
		if page := read(t, filepath.Join(a, p)); !strings.HasSuffix(page, "\n") || strings.Contains(page, "\r") {
			t.Errorf("%s must use \\n line endings and end with a newline", p)
		}
	}
}

// Pages serves the site under /temper/, and a local preview serves it at /.
// Only relative links work in both.
func TestLinksAreRelative(t *testing.T) {
	temper.Covers(t, "site.findings")
	out := build(t, false)
	abs := regexp.MustCompile(`(?:href|src)="/`)
	for _, p := range pages {
		if m := abs.FindString(read(t, filepath.Join(out, p))); m != "" {
			t.Errorf("%s has an absolute link: %s", p, m)
		}
	}
}

func TestSummaryRendersAsText(t *testing.T) {
	temper.Covers(t, "site.findings")
	row := `acme/db,issue,7,https://github.com/acme/db/issues/7,"Rows vanish <script>alert(1)</script> & more.",reported,,2026-11-17,,` + "\n"
	root := fakeRoot(t, csvHeader+row, `{"posthog_key": "", "posthog_host": ""}`)
	out := t.TempDir()
	if err := Build(Options{Root: root, Out: out}); err != nil {
		t.Fatal(err)
	}
	page := read(t, filepath.Join(out, "findings/index.html"))
	if strings.Contains(page, "<script>alert(1)") {
		t.Fatal("summary rendered as HTML")
	}
	if !strings.Contains(page, "&lt;script&gt;alert(1)&lt;/script&gt; &amp; more.") {
		t.Fatal("summary text missing or escaped differently")
	}
	if strings.Contains(page, `href=""`) {
		t.Fatal("a row with no matrix_url rendered an empty link")
	}
}

// A split issue shows one row per bug, each named by its item, each with its
// own status.
func TestSplitIssueNamesEachItem(t *testing.T) {
	temper.Covers(t, "site.findings")
	rows := "acme/db,issue,7,https://github.com/acme/db/issues/7,Reads lose a row.,fixed,,2026-11-18,,1\n" +
		"acme/db,issue,7,https://github.com/acme/db/issues/7,Counts are off by one.,reported,,2026-11-17,,2\n"
	root := fakeRoot(t, csvHeader+rows, `{"posthog_key": "", "posthog_host": ""}`)
	out := t.TempDir()
	if err := Build(Options{Root: root, Out: out}); err != nil {
		t.Fatal(err)
	}
	page := read(t, filepath.Join(out, "findings/index.html"))
	for _, want := range []string{"acme/db#7, item 1</a>", "acme/db#7, item 2</a>", "status-fixed", "status-reported"} {
		if !strings.Contains(page, want) {
			t.Errorf("the findings page lacks %q", want)
		}
	}
}

func TestAnalyticsOnlyWithKeyAndFlag(t *testing.T) {
	temper.Covers(t, "site.findings")
	row := "acme/db,issue,7,https://github.com/acme/db/issues/7,Rows vanish.,reported,,2026-11-17,,\n"
	withKey := fakeRoot(t, csvHeader+row, `{"posthog_key": "phc_test123", "posthog_host": "https://us.i.posthog.com"}`)
	noKey := fakeRoot(t, csvHeader+row, `{"posthog_key": "", "posthog_host": "https://us.i.posthog.com"}`)
	for _, tc := range []struct {
		name      string
		root      string
		analytics bool
		want      int
	}{
		{"key and analytics on", withKey, true, 1},
		{"-no-analytics", withKey, false, 0},
		{"empty key", noKey, true, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			out := t.TempDir()
			if err := Build(Options{Root: tc.root, Out: out, Analytics: tc.analytics}); err != nil {
				t.Fatal(err)
			}
			for _, p := range pages {
				page := read(t, filepath.Join(out, p))
				if got := strings.Count(page, "posthog.init("); got != tc.want {
					t.Errorf("%s: posthog.init appears %d times, want %d", p, got, tc.want)
				}
				if tc.want == 1 && !strings.Contains(page, "persistence") {
					t.Errorf("%s: snippet does not set persistence", p)
				}
				if tc.want == 1 && !strings.Contains(page, `"cookieless_mode":"always"`) {
					t.Errorf("%s: snippet does not turn on cookieless mode", p)
				}
				if tc.want == 1 && !strings.Contains(page, `"disable_session_recording":true`) {
					t.Errorf("%s: snippet does not turn off session recording", p)
				}
			}
		})
	}
}

func TestMarkdownRendersMatrixShape(t *testing.T) {
	temper.Covers(t, "site.findings")
	in := "<!-- hidden -->\n# Title\n\nA `code` and **bold** [link](https://x.test/a?b=1&c=2).\nSame paragraph.\n\n" +
		"| a | b |\n| --- | ---: |\n| `x` | ✅ |\n\n<b>raw</b> stays text\n\n- `a.b` — first\n- second\n"
	got := string(Markdown([]byte(in)))
	for _, want := range []string{
		"<h1>Title</h1>",
		"<p>A <code>code</code> and <strong>bold</strong> <a href=\"https://x.test/a?b=1&amp;c=2\">link</a>. Same paragraph.</p>",
		"<table>", "<th>a</th>", "<td><code>x</code></td>", "<td>✅</td>",
		"<p>&lt;b&gt;raw&lt;/b&gt; stays text</p>",
		"<ul>\n<li><code>a.b</code> — first</li>\n<li>second</li>\n</ul>",
	} {
		if !strings.Contains(got, want) {
			t.Errorf("markdown output lacks %q\n%s", want, got)
		}
	}
	if strings.Contains(got, "hidden") {
		t.Error("an HTML comment was rendered")
	}
	if bytes.Contains(Markdown([]byte(in)), []byte("<b>")) {
		t.Error("raw HTML passed through")
	}
}

// Matrix format 2 wraps code spans in bold and links, and anchors each
// promise with an <a id> tag that its row links to.
func TestMarkdownRendersMatrixFormat2(t *testing.T) {
	temper.Covers(t, "site.findings")
	in := "**14 features at `unit`.**\n\n" +
		"| Invariant | go |\n| --- | --- |\n| [`a.b_c`](#inv-a.b_c) | ✅ |\n\n" +
		"- <a id=\"inv-a.b_c\"></a>**`a.b_c`** · safety — Never <b>lies</b>.\n" +
		"- <a id=\"x\" onclick=\"y\"></a> stays text\n"
	got := string(Markdown([]byte(in)))
	for _, want := range []string{
		"<p><strong>14 features at <code>unit</code>.</strong></p>",
		`<td><a href="#inv-a.b_c"><code>a.b_c</code></a></td>`,
		`<li><a id="inv-a.b_c"></a><strong><code>a.b_c</code></strong> · safety — Never &lt;b&gt;lies&lt;/b&gt;.</li>`,
		`<li>&lt;a id=&#34;x&#34; onclick=&#34;y&#34;&gt;&lt;/a&gt; stays text</li>`,
	} {
		if !strings.Contains(got, want) {
			t.Errorf("markdown output lacks %q\n%s", want, got)
		}
	}
}

// The real MATRIX.md renders with no Markdown syntax left over.
func TestMarkdownRendersTheRealMatrix(t *testing.T) {
	temper.Covers(t, "site.findings")
	src, err := os.ReadFile(filepath.Join("..", "MATRIX.md"))
	if err != nil {
		t.Fatal(err)
	}
	got := string(Markdown(src))
	for _, leftover := range []string{"**", "](#", "&lt;a id"} {
		if strings.Contains(got, leftover) {
			t.Errorf("rendered MATRIX.md still contains %q", leftover)
		}
	}
}

// The breadth line counts other people's projects only. Our own project is
// listed, labeled, and left out of the totals.
func TestBreadthLeavesOutOurProjects(t *testing.T) {
	temper.Covers(t, "site.findings")
	rows := csvHeader +
		"acme/db,issue,7,https://github.com/acme/db/issues/7,A bug.,reported,,2026-11-17,,\n" +
		"beta/kv,fix-pr,3,https://github.com/beta/kv/pull/3,A fix.,open,,2026-11-17,,\n" +
		"turbolytics/sql-flow,temper-pr,4,https://github.com/turbolytics/sql-flow/pull/4,Adds Temper.,merged,,2026-11-17,,\n"
	root := fakeRoot(t, rows, `{"posthog_key": "", "posthog_host": ""}`)
	out := t.TempDir()
	if err := Build(Options{Root: root, Out: out}); err != nil {
		t.Fatal(err)
	}
	home := read(t, filepath.Join(out, "index.html"))
	if !strings.Contains(home, "checked 2 open-source projects with 200 GitHub stars") {
		t.Errorf("home breadth line is wrong:\n%s", home)
	}
	page := read(t, filepath.Join(out, "findings/index.html"))
	if !strings.Contains(page, "2 projects · 200 GitHub stars · 1 issue · 1 pull request") {
		t.Errorf("findings summary is wrong")
	}
	if !strings.Contains(page, "Our project") {
		t.Errorf("our project is not labeled")
	}
}

// The findings page features how many reported bugs maintainers fixed.
// Each item of a split issue counts on its own, as it does in the issue
// count.
func TestBreadthFeaturesFixedBugs(t *testing.T) {
	temper.Covers(t, "site.findings")
	rows := csvHeader +
		"acme/db,issue,7,https://github.com/acme/db/issues/7,A bug.,fixed,,2026-11-17,,\n" +
		"acme/db,issue,8,https://github.com/acme/db/issues/8,Bug one.,fixed,,2026-11-17,,1\n" +
		"acme/db,issue,8,https://github.com/acme/db/issues/8,Bug two.,reported,,2026-11-17,,2\n" +
		"beta/kv,fix-pr,3,https://github.com/beta/kv/pull/3,A fix.,merged,,2026-11-17,,\n"
	root := fakeRoot(t, rows, `{"posthog_key": "", "posthog_host": ""}`)
	out := t.TempDir()
	if err := Build(Options{Root: root, Out: out}); err != nil {
		t.Fatal(err)
	}
	page := read(t, filepath.Join(out, "findings/index.html"))
	if !strings.Contains(page, `3 issues · <strong class="fixed-count">2 fixed</strong> · 1 pull request`) {
		t.Errorf("findings summary does not feature the fixed count:\n%s", page)
	}

	// With nothing fixed, the summary leaves the count out.
	rows = csvHeader + "acme/db,issue,7,https://github.com/acme/db/issues/7,A bug.,reported,,2026-11-17,,\n"
	root = fakeRoot(t, rows, `{"posthog_key": "", "posthog_host": ""}`)
	if err := Build(Options{Root: root, Out: out}); err != nil {
		t.Fatal(err)
	}
	if page := read(t, filepath.Join(out, "findings/index.html")); strings.Contains(page, "fixed-count") {
		t.Errorf("a summary with no fixed bugs shows a fixed count")
	}
}

// A report counts on its own, never as an issue or a pull request.
func TestBreadthCountsReports(t *testing.T) {
	temper.Covers(t, "site.findings")
	rows := csvHeader +
		"acme/db,issue,7,https://github.com/acme/db/issues/7,A bug.,reported,,2026-11-17,,\n" +
		"beta/kv,report,9,https://github.com/beta/kv/discussions/9,Held up.,posted,,2026-11-20,,\n"
	root := fakeRoot(t, rows, `{"posthog_key": "", "posthog_host": ""}`)
	out := t.TempDir()
	if err := Build(Options{Root: root, Out: out}); err != nil {
		t.Fatal(err)
	}
	page := read(t, filepath.Join(out, "findings/index.html"))
	if !strings.Contains(page, "2 projects · 200 GitHub stars · 1 issue · 0 pull requests · 1 report") {
		t.Errorf("findings summary does not count the report")
	}
	if !strings.Contains(page, `<span class="kind">Report</span> <a data-ph="finding-report" href="https://github.com/beta/kv/discussions/9">`) {
		t.Errorf("report row is not labeled and linked")
	}
	home := read(t, filepath.Join(out, "index.html"))
	if !strings.Contains(home, "1 report: 1 posted") {
		t.Errorf("home page does not count the report")
	}
}

// The sidebar lists every project with its stars, sorted by stars, and each
// entry jumps to that project's section.
func TestFindingsSidebar(t *testing.T) {
	temper.Covers(t, "site.findings")
	page := read(t, filepath.Join(build(t, false), "findings/index.html"))
	projects, err := findings.LoadProjects("../findings/projects.csv")
	if err != nil {
		t.Fatal(err)
	}
	sort.SliceStable(projects, func(i, j int) bool {
		if projects[i].Ours != projects[j].Ours {
			return !projects[i].Ours
		}
		return projects[i].Stars > projects[j].Stars
	})
	last := -1
	for _, p := range projects {
		anchor := strings.ToLower(strings.ReplaceAll(p.Repo, "/", "-"))
		at := strings.Index(page, `href="#`+anchor+`"`)
		if at < 0 {
			t.Errorf("sidebar lacks %s", p.Repo)
			continue
		}
		if !strings.Contains(page, `id="`+anchor+`"`) {
			t.Errorf("no section with id %s", anchor)
		}
		if at < last {
			t.Errorf("%s is out of order in the sidebar (most stars first, ours last)", p.Repo)
		}
		last = at
	}
	if !strings.Contains(page, `class="sidebar"`) {
		t.Error("no sidebar")
	}
	if !strings.Contains(page, "10.0k") {
		t.Error("watermill's stars are not shown as 10.0k")
	}
}

func TestStarsFormat(t *testing.T) {
	temper.Covers(t, "site.findings")
	for n, want := range map[int]string{0: "0", 79: "79", 808: "808", 999: "999", 1000: "1.0k", 1171: "1.2k", 9966: "10.0k", 24781: "24.8k"} {
		if got := stars(n); got != want {
			t.Errorf("stars(%d) = %q, want %q", n, got, want)
		}
	}
}

// The I-beam in temper colors is the site's mark: in the header of every page,
// and as the browser-tab icon.
func TestEveryPageHasTheIBeam(t *testing.T) {
	temper.Covers(t, "site.findings")
	out := build(t, false)
	icon := read(t, filepath.Join(out, "favicon.svg"))
	if !strings.Contains(icon, "<svg") || !strings.Contains(icon, "#2F5A9E") {
		t.Fatalf("favicon.svg is not the I-beam in temper colors:\n%s", icon)
	}
	for _, p := range pages {
		page := read(t, filepath.Join(out, p))
		if !strings.Contains(page, `rel="icon"`) || !strings.Contains(page, `favicon.svg"`) {
			t.Errorf("%s does not link the favicon", p)
		}
		if !strings.Contains(page, `class="mark"`) {
			t.Errorf("%s has no I-beam in the header", p)
		}
	}
}

// Every page offers a way to reach Turbolytics. The home and findings pages
// also ask for it.
func TestContactOnEveryPage(t *testing.T) {
	temper.Covers(t, "site.contact")
	out := build(t, false)
	rel := map[string]string{"index.html": "./", "findings/index.html": "../", "tutorial/index.html": "../",
		"reports/index.html": "../", "case-studies/feldera/index.html": "../../", "contact/index.html": "../", "how-it-works/index.html": "../", "pricing/index.html": "../", "integrations/index.html": "../",
		"compatibility/method/index.html": "../../", "compatibility/postgres-17/index.html": "../../"}
	for _, p := range pages {
		page := read(t, filepath.Join(out, p))
		if !strings.Contains(page, `<a class="button nav-call" data-ph="nav-call" href="`+rel[p]+`contact/">Book a call</a>`) {
			t.Errorf("%s has no Book a call button in the header to the site's own contact page", p)
		}
		if strings.Contains(page, "https://turbolytics.io/contact") {
			t.Errorf("%s still sends visitors to turbolytics.io/contact", p)
		}
	}
	for _, p := range []string{"index.html", "findings/index.html"} {
		page := read(t, filepath.Join(out, p))
		if !strings.Contains(page, "Tell us the integrations your users depend on most") || !strings.Contains(page, `class="button"`) {
			t.Errorf("%s has no call to action", p)
		}
	}
}

// The How it works page says we run the environments and the customer gets
// the alerts, defines its terms, lists the onboarding steps, and says how a
// difference is judged. The old Capabilities address forwards to it.
func TestHowItWorksPage(t *testing.T) {
	temper.Covers(t, "site.how_it_works")
	out := build(t, false)
	page := read(t, filepath.Join(out, "how-it-works", "index.html"))
	for _, want := range []string{
		"We run the environments. You get the alerts.", `id="terms"`, "Any technology that runs in Docker can be a target.", "<strong>A target</strong> is", "<strong>A scenario</strong> is",
		"Within one week", "30 minutes", "Ongoing",
		"How we judge differences", "only when something changes", "What you get",
		`data-ph="how-pricing" href="../pricing/"`,
	} {
		if !strings.Contains(page, want) {
			t.Errorf("how it works page lacks %q", want)
		}
	}
	i := strings.Index(page, `<ol class="pipeline">`)
	if i < 0 {
		t.Fatal("how it works page draws no getting-started pipeline")
	}
	pipe := page[i : i+strings.Index(page[i:], "</ol>")]
	if n := strings.Count(pipe, `<li class="stage">`); n != 5 {
		t.Errorf("the pipeline has %d stages, want 5", n)
	}
	last := -1
	for _, stage := range []string{"Kickoff call", "Access", "Baseline matrix", "Walkthrough call", "Monitoring"} {
		at := strings.Index(pipe, `<h3>`+stage+`</h3>`)
		if at < last {
			t.Errorf("stage %q is missing or out of order", stage)
		}
		last = at
	}
	ex := strings.Index(page, `id="example"`)
	if ex < strings.Index(page, `id="terms"`) || ex > strings.Index(page, `<ol class="pipeline">`) {
		t.Error("the example does not sit between What you pick and Getting started")
	}
	for _, want := range []string{"Spring Boot", "Node.js", "Rails", "5 scenarios × 2 releases × 3 targets = 30 combinations",
		"Example only, not real results."} {
		if !strings.Contains(page[ex:], want) {
			t.Errorf("the example lacks %q", want)
		}
	}
	grid := page[strings.Index(page, `<table class="example-grid">`):]
	grid = grid[:strings.Index(grid, "</table>")]
	if n := strings.Count(grid, "<td class=\"cell-"); n != 30 {
		t.Errorf("the example grid has %d cells, want 30", n)
	}
	old := read(t, filepath.Join(out, "capabilities", "index.html"))
	if !strings.Contains(old, `<meta http-equiv="refresh" content="0; url=../how-it-works/">`) {
		t.Error("the old Capabilities address does not forward to How it works")
	}
}

// The Pricing page shows one plan with its scope in the buyer's terms, then
// cloud on request, custom scenarios and the design-partner offer.
func TestPricingPage(t *testing.T) {
	temper.Covers(t, "site.pricing")
	page := read(t, filepath.Join(build(t, false), "pricing", "index.html"))
	for _, want := range []string{
		"$2,500", "per month", "Your project on 3 targets, current and previous release, 5 scenarios, checked daily.",
		"Docker", "First matrix within one week", "Any target that runs in Docker", "Cancel anytime",
		"Snowflake, BigQuery, Databricks or Redshift", "one-time setup fee", "first three customers",
		`href="../how-it-works/#terms"`, `data-ph="pricing-call" href="../contact/"`,
	} {
		if !strings.Contains(page, want) {
			t.Errorf("pricing page lacks %q", want)
		}
	}
	if n := strings.Count(page, `class="plan"`); n != 1 {
		t.Errorf("pricing page shows %d plans, want 1", n)
	}
}

// The Integrations page speaks to any product: the ecosystems its users
// pair it with, databases first, given as examples and not a limit, each project linked to its own site and, where we
// already run it, to our report. Every application in the compatibility
// reports is listed, and cloud platforms are offered with the accounts
// managed by us.
func TestIntegrationsPage(t *testing.T) {
	temper.Covers(t, "site.integrations")
	out := build(t, false)
	page := read(t, filepath.Join(out, "integrations", "index.html"))
	inv, err := loadInventory("..")
	if err != nil {
		t.Fatal(err)
	}
	want := []string{
		"<h1>Every ecosystem your product connects to</h1>", "<h2>Ecosystems we watch</h2>", "These are examples, not a limit.",
		"<h3>Databases</h3>", `<a href="https://www.postgresql.org/">PostgreSQL</a>`, `<a href="https://www.yugabyte.com/">YugabyteDB</a>`,
		`<a href="https://www.mysql.com/">MySQL</a>`,
		"<h3>MVC web frameworks</h3>", "<h3>JavaScript web stack</h3>", "<h3>Data ecosystem</h3>", "<h3>Library ecosystem</h3>",
		`<a href="https://www.djangoproject.com/">Django</a>`, `<a href="https://spring.io/projects/spring-boot">Spring Boot</a>`,
		`<a href="https://rubyonrails.org/">Rails</a>`, `<a href="https://www.prisma.io/">Prisma</a>`, `<a href="https://www.getdbt.com/">dbt</a>`,
		`<a href="https://www.psycopg.org/">psycopg</a>`,
		`href="../journeys/dbt-postgres/"`, `href="../reports/"`, commas(inv.Total) + " PostgreSQL 17 features",
		"Don't see yours? If it runs in Docker, you can pick it.",
		"<h2>Cloud platforms</h2>", "Snowflake, BigQuery, Databricks and Redshift.", "We set them up on request and manage the accounts.",
		"You take on no test credentials and no cloud billing, just continuous compatibility.",
	}
	for _, a := range inv.Apps {
		want = append(want, ">"+a.Name+"</a>")
	}
	for _, w := range want {
		if !strings.Contains(page, w) {
			t.Errorf("integrations page lacks %q", w)
		}
	}
}

// The Contact page gives the two ways to reach us (a booked call and email),
// says what to send us, and leaves the offer to How it works and Pricing.
func TestContactPagePointsToTheOffer(t *testing.T) {
	temper.Covers(t, "site.contact")
	page := read(t, filepath.Join(build(t, false), "contact", "index.html"))
	for _, want := range []string{
		`href="https://calendly.com/turbolytics/turbolytics-io-intro"`, `href="mailto:danny@turbolytics.io"`,
		"What to send us", "three most used partner integrations", `data-ph="contact-how" href="../how-it-works/"`, `data-ph="contact-pricing" href="../pricing/"`, ">Book a call</a>",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("contact page lacks %q", want)
		}
	}
	for _, gone := range []string{`<article class="study">`, "Vendor evaluation", "PDF", "badge", "correctness tests"} {
		if strings.Contains(page, gone) {
			t.Errorf("contact page still has %q", gone)
		}
	}
}

// The home page shows every published report as a live example of what a
// customer's private matrix looks like.
func TestHomeShowsLiveExamples(t *testing.T) {
	temper.Covers(t, "site.live_examples")
	home := read(t, filepath.Join(buildJourneys(t, journeysGolden), "index.html"))
	for _, want := range []string{"<h2>Live examples</h2>", "what your private matrix looks like", `href="./journeys/dbt-postgres/"`, `href="./reports/"`} {
		if !strings.Contains(home, want) {
			t.Errorf("home page lacks %q", want)
		}
	}
}

// The matrix page says the rows are Temper's own specification, in place of
// the sentence every project's MATRIX.md opens with.
func TestMatrixPageNamesTemperSpecification(t *testing.T) {
	temper.Covers(t, "site.findings")
	page := read(t, filepath.Join(build(t, false), "tutorial/index.html"))
	if strings.Contains(page, "Each cell is one claim in <code>temper/</code> at one level.") {
		t.Error("the generic MATRIX.md sentence is still on the page")
	}
	want := `Each cell is one claim in Temper's own specification, declared in its <a href="https://github.com/turbolytics/temper/tree/main/temper"><code>temper/</code></a> directory, at one level.`
	if !strings.Contains(page, want) {
		t.Error("the matrix page lacks the specification sentence")
	}
}

// The tutorial quotes Temper's own files, read at build time, so it cannot
// drift from them.
func TestTutorialQuotesLiveFiles(t *testing.T) {
	temper.Covers(t, "site.findings")
	page := read(t, filepath.Join(build(t, false), "tutorial/index.html"))
	for _, want := range []string{
		"Validates declarations without running any test",          // temper/features.yml, cli.check
		"A skipped test never makes a cell covered, at any level.", // temper/invariants.yml
		"func TestBuild_SkipNeverCovers(t *testing.T) {",           // internal/matrix/matrix_test.go
		`temper.Covers(t, &#34;matrix.skip_never_covers&#34;, temper.Subject(&#34;cli&#34;))`,
		"- key: error", // temper/lattices/outcomes.yml
		"the built binary against fixture projects and examples/inventory", // temper.yml
	} {
		if !strings.Contains(page, want) {
			t.Errorf("tutorial lacks %q", want)
		}
	}
	for _, hl := range []string{
		`<span class="hl">temper.Covers(t, &#34;cli.matrix&#34;)</span>`,
		`<span class="hl">temper.Covers(t, &#34;matrix.skip_never_covers&#34;, temper.Subject(&#34;cli&#34;))</span>`,
	} {
		if !strings.Contains(page, hl) {
			t.Errorf("tutorial does not highlight %s", hl)
		}
	}
	for _, step := range []string{"Decide what counts as proof", "List what the system does", "Write what must never happen", "List every case", "Make each test state what it proves", "Run it, and read the result", "Hand it to an LLM"} {
		if !strings.Contains(page, step) {
			t.Errorf("tutorial lacks the step %q", step)
		}
	}
}

func TestSnippetsFailOnAMissingID(t *testing.T) {
	temper.Covers(t, "site.findings")
	if _, err := yamlEntry("..", "temper/features.yml", "no.such.feature"); err == nil {
		t.Error("a missing feature id should fail")
	}
	if _, err := goFunc("..", "internal/matrix/matrix_test.go", "TestNoSuchTest"); err == nil {
		t.Error("a missing test should fail")
	}
	got, err := yamlEntry("..", "temper/features.yml", "cli.check")
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasPrefix(got, "  - id: cli.check\n") || strings.Contains(got, "cli.matrix") {
		t.Errorf("yamlEntry returned the wrong block:\n%s", got)
	}
}

const siteURL = "https://temper.turbolytics.io/"

// Each page tells search engines and link previews what it is: its own
// description, one canonical address, and a 1200x630 preview image.
func TestPagesHaveSearchAndPreviewTags(t *testing.T) {
	temper.Covers(t, "site.findings")
	out := build(t, false)
	descriptions := map[string]bool{}
	for p, path := range map[string]string{"index.html": "", "findings/index.html": "findings/", "tutorial/index.html": "tutorial/"} {
		page := read(t, filepath.Join(out, p))
		m := regexp.MustCompile(`<meta name="description" content="([^"]+)">`).FindStringSubmatch(page)
		if m == nil {
			t.Errorf("%s has no description", p)
			continue
		}
		if descriptions[m[1]] {
			t.Errorf("%s repeats another page's description", p)
		}
		descriptions[m[1]] = true
		for _, want := range []string{
			`<link rel="canonical" href="` + siteURL + path + `">`,
			`<meta property="og:url" content="` + siteURL + path + `">`,
			`<meta property="og:image" content="` + siteURL + `og.png">`,
			`<meta property="og:title" content="`,
			`<meta name="twitter:card" content="summary_large_image">`,
		} {
			if !strings.Contains(page, want) {
				t.Errorf("%s lacks %s", p, want)
			}
		}
	}
	f, err := os.Open(filepath.Join(out, "og.png"))
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	cfg, err := png.DecodeConfig(f)
	if err != nil || cfg.Width != 1200 || cfg.Height != 630 {
		t.Fatalf("og.png must be a 1200x630 PNG, got %+v, %v", cfg, err)
	}
}

func TestSitemapListsEveryPage(t *testing.T) {
	temper.Covers(t, "site.findings")
	sitemap := read(t, filepath.Join(build(t, false), "sitemap.xml"))
	if !strings.HasPrefix(sitemap, `<?xml version="1.0" encoding="UTF-8"?>`) {
		t.Errorf("sitemap.xml has no XML declaration")
	}
	for _, path := range []string{"", "findings/", "tutorial/", "contact/"} {
		if !strings.Contains(sitemap, "<loc>"+siteURL+path+"</loc>") {
			t.Errorf("sitemap.xml lacks %s", siteURL+path)
		}
	}
}

func TestGoogleVerificationOnlyWithCode(t *testing.T) {
	temper.Covers(t, "site.findings")
	row := "acme/db,issue,7,https://github.com/acme/db/issues/7,Rows vanish.,reported,,2026-11-17,,\n"
	for _, tc := range []struct {
		config string
		want   int
	}{
		{`{"posthog_key": "", "posthog_host": "", "google_site_verification": "abc123"}`, 1},
		{`{"posthog_key": "", "posthog_host": ""}`, 0},
	} {
		out := t.TempDir()
		if err := Build(Options{Root: fakeRoot(t, csvHeader+row, tc.config), Out: out}); err != nil {
			t.Fatal(err)
		}
		page := read(t, filepath.Join(out, "index.html"))
		if got := strings.Count(page, `<meta name="google-site-verification" content="abc123">`); got != tc.want {
			t.Errorf("config %s: verification tag appears %d times, want %d", tc.config, got, tc.want)
		}
	}
}

// The header answers a buyer's questions in order: how it works, what I can
// pick, what it looks like, what it costs, and how to talk to you. The
// footer repeats it and adds Findings.
func TestNavAnswersABuyersQuestions(t *testing.T) {
	temper.Covers(t, "site.nav")
	out := build(t, false)
	for _, p := range pages {
		rel := strings.Repeat("../", strings.Count(p, "/"))
		if rel == "" {
			rel = "./"
		}
		page := read(t, filepath.Join(out, p))
		nav := page[strings.Index(page, "<nav>"):]
		nav = nav[:strings.Index(nav, "</nav>")+len("</nav>")]
		want := "<nav>\n" +
			`<a href="` + rel + `how-it-works/">How it works</a>` + "\n" +
			`<a href="` + rel + `integrations/">Integrations</a>` + "\n" +
			`<a href="` + rel + `reports/">Reports</a>` + "\n" +
			`<a href="` + rel + `pricing/">Pricing</a>` + "\n" +
			`<a class="button nav-call" data-ph="nav-call" href="` + rel + `contact/">Book a call</a>` + "\n</nav>"
		if nav != want {
			t.Errorf("%s: header nav is\n%s\nwant\n%s", p, nav, want)
		}
		footer := page[strings.Index(page, "<footer>"):]
		for _, link := range []string{
			`<li><a href="` + rel + `how-it-works/">How it works</a></li>`,
			`<li><a href="` + rel + `integrations/">Integrations</a></li>`,
			`<li><a href="` + rel + `reports/">Reports</a></li>`,
			`<li><a href="` + rel + `pricing/">Pricing</a></li>`,
			`<li><a href="` + rel + `findings/">Findings</a></li>`,
			`<li><a data-ph="cta-contact" href="` + rel + `contact/">Book a call</a></li>`,
		} {
			if !strings.Contains(footer, link) {
				t.Errorf("%s: footer lacks %s", p, link)
			}
		}
		if strings.Contains(nav, ">Findings</a>") {
			t.Errorf("%s still names Findings in the header", p)
		}
		for _, gone := range []string{">Case Studies</a>", ">Compatibility</a>", ">Contact</a>", ">Capabilities</a>", ">What we test</a>"} {
			if strings.Contains(nav, gone) || strings.Contains(footer, gone) {
				t.Errorf("%s still names %s in the header or footer", p, gone)
			}
		}
	}
}

// Case studies live on the Findings page, and the old Case Studies address
// forwards to Reports, where the published reports now are.
func TestCaseStudiesLiveOnTheFindingsPage(t *testing.T) {
	temper.Covers(t, "site.case_studies")
	out := build(t, false)
	findingsPage := read(t, filepath.Join(out, "findings/index.html"))
	i := strings.Index(findingsPage, `id="case-studies"`)
	if i < 0 {
		t.Fatal("the findings page has no Case studies section")
	}
	studies := findingsPage[i:]
	studies = studies[:strings.Index(studies, "</section>")]
	for _, want := range []string{`<p class="study-type">Correctness check</p>`, `href="../case-studies/feldera/"`} {
		if !strings.Contains(studies, want) {
			t.Errorf("the findings page's Case studies section lacks %s", want)
		}
	}
	if j := strings.Index(findingsPage, `class="findings-layout"`); j < i {
		t.Error("the Case studies section comes after the findings list")
	}
	old := read(t, filepath.Join(out, "case-studies/index.html"))
	for _, want := range []string{`<meta http-equiv="refresh" content="0; url=../reports/">`, `<link rel="canonical" href="` + siteURL + `reports/">`, `<a href="../reports/">`} {
		if !strings.Contains(old, want) {
			t.Errorf("the old Case Studies page does not forward to Reports: lacks %s", want)
		}
	}
	study := read(t, filepath.Join(out, "case-studies/feldera/index.html"))
	for _, want := range []string{
		"https://github.com/feldera/feldera/discussions/8029",
		"https://github.com/feldera/feldera/issues/8032",
		"https://github.com/feldera/feldera/issues/8033",
		"https://github.com/feldera/feldera/pull/8034",
		"https://github.com/turbolytics/feldera/blob/68df7b19a17083e9729ab46ca55da15ff1016e9e/MATRIX.md",
	} {
		if !strings.Contains(study, `href="`+want+`"`) {
			t.Errorf("the Feldera case study does not link %s", want)
		}
	}
	findingsPage = read(t, filepath.Join(out, "findings/index.html"))
	section := findingsPage[strings.Index(findingsPage, `id="feldera-feldera"`):]
	section = section[:strings.Index(section, "</section>")]
	if !strings.Contains(section, `href="../case-studies/feldera/"`) {
		t.Error("the findings page's Feldera section does not link its case study")
	}
}

// The home page sells integration monitoring: its hero never says test, it
// offers pricing and a call, and it leads its results with the featured
// integration findings from findings.csv, Arroyo's Kafka data loss first,
// with their live status. The
// correctness audits stay on Findings, and Feldera is called an audit. It never opens with the tool: no install command and no declaration
// walkthrough.
func TestHomeLeadsWithResults(t *testing.T) {
	temper.Covers(t, "site.home")
	rows := csvHeader +
		"ArroyoSystems/arroyo,issue,1229,https://github.com/ArroyoSystems/arroyo/issues/1229,Kafka messages lost.,reported,,2026-11-19,,\n" +
		"ClickHouse/ClickHouse,issue,135840,https://github.com/ClickHouse/ClickHouse/issues/135840,A stale read.,reported,,2026-11-30,,\n" +
		"ClickHouse/pg_clickhouse,issue,491,https://github.com/ClickHouse/pg_clickhouse/issues/491,Wrong rows.,reported,,2026-12-02,,\n" +
		"duckdb/duckdb,issue,29610,https://github.com/duckdb/duckdb/issues/29610,An interval lands early.,fixed,,2026-12-04,,\n" +
		"zeta/db,issue,1,https://github.com/zeta/db/issues/1,Not featured.,reported,,2026-11-18,,\n"
	out := t.TempDir()
	if err := Build(Options{Root: fakeRoot(t, rows, `{"posthog_key": "", "posthog_host": ""}`), Out: out}); err != nil {
		t.Fatal(err)
	}
	home := read(t, filepath.Join(out, "index.html"))
	for _, want := range []string{"<p class=\"eyebrow\">Integration monitoring for data systems</p>", "<strong>We continuously verify that your key integrations work.</strong>", "<strong>Get notified when your ecosystem is unhealthy.</strong>", "<h1>Know when the ecosystem breaks your integrations, before your users do.</h1>",
		"Nobody checks the connections.", "<h2>How it works</h2>", "<strong>Pick your top 3 integrations.</strong> Start with the partner integrations most of your users rely on.", "Anything that runs in Docker works.", `<a data-ph="home-how" href="./how-it-works/">How it works</a>`, "picks Spring Boot, Node.js and Rails, and the 5 most important scenarios for their users.", "What your team stops maintaining", "We set them up on request and manage the accounts.", "Why your CI doesn",
		`data-ph="home-pricing" href="./pricing/"`, `data-ph="home-call" href="./contact/"`, `data-ph="home-findings" href="./findings/"`,
		`href="https://github.com/ClickHouse/pg_clickhouse/issues/491">ClickHouse/pg_clickhouse</a> <span class="status status-reported">reported</span>`,
		`<span class="status status-fixed">fixed</span>`, "An interval lands early.", "Wrong rows.", "Audit: <a", "Our checks found these where data systems connect:"} {
		if !strings.Contains(home, want) {
			t.Errorf("home page lacks %q", want)
		}
	}
	how, grid, team := strings.Index(home, "<h2>How it works</h2>"), strings.Index(home, `<table class="example-grid">`), strings.Index(home, "What your team stops maintaining")
	if grid < how || grid > team {
		t.Error("the home page does not show the example grid under How it works")
	} else if n := strings.Count(home[grid:team], "<td class=\"cell-"); n != 30 {
		t.Errorf("the home page's example grid has %d cells, want 30", n)
	}
	for _, want := range []string{"Example only, not real results.", `href="./how-it-works/#example"`} {
		if !strings.Contains(home[how:team], want) {
			t.Errorf("the home page's How it works lacks %q", want)
		}
	}
	if k, a, b, c := strings.Index(home, "Kafka messages lost."), strings.Index(home, "An interval lands early."), strings.Index(home, "Wrong rows."), strings.Index(home, "open-source projects with"); k < 0 || k > a || a > b || b > c {
		t.Errorf("featured integration findings should come first, Arroyo leading, before the audit counts")
	}
	hero := home[strings.Index(home, `<section class="hero">`):strings.Index(home, "<h2>How it works</h2>")]
	if strings.Contains(strings.ToLower(hero), "test") {
		t.Errorf("the hero says test: the offer is monitoring, not testing")
	}
	for _, bad := range []string{"Not featured.", "A stale read.", "Case study", "brew install", "go install", "features.yml", "temper run", "LLM"} {
		if strings.Contains(home, bad) {
			t.Errorf("home page has %q", bad)
		}
	}
	if strings.Contains(hero, "Temper") {
		t.Errorf("the hero names the tool")
	}
}

// Sales pages write the word out: "reproduction", never "repro".
func TestSalesPagesSayReproduction(t *testing.T) {
	temper.Covers(t, "site.home")
	out := build(t, false)
	short := regexp.MustCompile(`\brepros?\b`)
	for _, p := range []string{"index.html", "how-it-works/index.html", "pricing/index.html", "integrations/index.html", "contact/index.html"} {
		page := read(t, filepath.Join(out, p))
		if m := short.FindString(page); m != "" {
			t.Errorf("%s says %q, want reproduction", p, m)
		}
	}
}
