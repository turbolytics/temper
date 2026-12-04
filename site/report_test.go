package main

import (
	"encoding/json"
	"fmt"
	"html"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"github.com/turbolytics/temper"
)

// goldenPages are the snapshots the results pipeline writes for two
// fictional products. The oracle's tests regenerate them and fail on any
// difference, so the site always tests against the pipeline's real output.
const goldenPages = "../compat/postgres/recipe/oracle/tests/fixtures/pages"

const acmePage = "compatibility/postgres-17/acmedb-2.0.1/index.html"
const zebraPage = "compatibility/postgres-17/zebradb-0.9/index.html"

// snapshots copies the golden pages, so a test may change them.
func snapshots(t *testing.T) string {
	t.Helper()
	dst := filepath.Join(t.TempDir(), "reports")
	err := filepath.Walk(goldenPages, func(path string, info os.FileInfo, err error) error {
		if err != nil {
			return err
		}
		rel, _ := filepath.Rel(goldenPages, path)
		if info.IsDir() {
			return os.MkdirAll(filepath.Join(dst, rel), 0o755)
		}
		b, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		return os.WriteFile(filepath.Join(dst, rel), b, 0o644)
	})
	if err != nil {
		t.Fatal(err)
	}
	return dst
}

func buildFrom(t *testing.T, reports string) string {
	t.Helper()
	out := t.TempDir()
	if err := Build(Options{Root: "..", Out: out, Reports: reports}); err != nil {
		t.Fatal(err)
	}
	return out
}

func buildReports(t *testing.T) string { return buildFrom(t, goldenPages) }

// golden reads a golden page.json as the pipeline wrote it.
func golden(t *testing.T, name string) map[string]any {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(goldenPages, "postgres-17", name, "page.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v map[string]any
	if err := json.Unmarshal(b, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

func TestAnotherPageVersionIsRefused(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	reports := snapshots(t)
	p := filepath.Join(reports, "postgres-17", "acmedb.release", "page.json")
	b, _ := os.ReadFile(p)
	s := strings.Replace(string(b), `"page_version": 2`, `"page_version": 3`, 1)
	if s == string(b) {
		t.Fatal("fixture edit missed")
	}
	os.WriteFile(p, []byte(s), 0o644)
	if _, err := loadReports(reports); err == nil || !strings.Contains(err.Error(), "page_version") {
		t.Fatalf("a page.json from another version: %v", err)
	}
}

func TestTwoSnapshotsWithOnePageFail(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	reports := snapshots(t)
	src := filepath.Join(reports, "postgres-17", "acmedb.release")
	dst := filepath.Join(reports, "postgres-17", "acmedb.copy")
	os.MkdirAll(dst, 0o755)
	for _, f := range []string{"page.json", "findings.csv", "buckets.json"} {
		b, _ := os.ReadFile(filepath.Join(src, f))
		os.WriteFile(filepath.Join(dst, f), b, 0o644)
	}
	if _, err := loadReports(reports); err == nil || !strings.Contains(err.Error(), "acmedb-2.0.1") {
		t.Fatalf("two snapshots for one page: %v", err)
	}
}

func TestReportWithNothingConfirmedSaysSo(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	reports := snapshots(t)
	p := filepath.Join(reports, "postgres-17", "acmedb.release", "page.json")
	var v map[string]any
	b, _ := os.ReadFile(p)
	json.Unmarshal(b, &v)
	v["confirmed"] = 0
	for _, g := range v["findings"].([]any) {
		g.(map[string]any)["issues"] = []any{}
	}
	b, _ = json.Marshal(v)
	os.WriteFile(p, b, 0o644)
	page := read(t, filepath.Join(buildFrom(t, reports), acmePage))
	if !strings.Contains(page, "No finding is confirmed yet.") {
		t.Error("the page doesn't say that nothing is confirmed")
	}
}

var ctaBlock = regexp.MustCompile(`(?s)<aside class="cta">.*?</aside>`)

func TestCallToActionIsTheSameOnEveryReport(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	out := buildReports(t)
	a := ctaBlock.FindString(read(t, filepath.Join(out, acmePage)))
	z := ctaBlock.FindString(read(t, filepath.Join(out, zebraPage)))
	if a == "" || a != z {
		t.Fatalf("call to action differs or is missing:\n%s\n---\n%s", a, z)
	}
	for _, want := range []string{"Want this for your product?",
		"We run the same check privately on your versions and your customers' workloads, then rerun it on every release.",
		"Get in touch"} {
		if !strings.Contains(a, want) {
			t.Errorf("call to action lacks %q", want)
		}
	}
}

func TestAReportNeverSharedWithItsMaintainersSaysOnlyWhenItRan(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	reports := snapshots(t)
	p := filepath.Join(reports, "postgres-17", "zebradb.release", "page.json")
	b, err := os.ReadFile(p)
	if err != nil {
		t.Fatal(err)
	}
	var v map[string]any
	if err := json.Unmarshal(b, &v); err != nil {
		t.Fatal(err)
	}
	v["review"] = map[string]any{"shared": "", "where": "", "where_label": "", "until": "", "corrected": false}
	b, _ = json.Marshal(v)
	if err := os.WriteFile(p, b, 0o644); err != nil {
		t.Fatal(err)
	}
	zebra := read(t, filepath.Join(buildFrom(t, reports), zebraPage))
	want := `<p class="note" id="review">Tested on 2026-11-29 with method `
	if !strings.Contains(zebra, want) {
		t.Errorf("page lacks %q", want)
	}
	if !strings.Contains(zebra, `Corrections welcome: <a href="https://github.com/turbolytics/temper/issues">open an issue on GitHub</a>.</p>`) {
		t.Error("page doesn't say where to send a correction")
	}
	if strings.Contains(zebra, "shared with the maintainers") || strings.Contains(zebra, "Reply there") {
		t.Error("page claims a review that never happened")
	}
}

func TestReviewTimelineComesFromThePageFile(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	out := buildReports(t)
	acme, zebra := read(t, filepath.Join(out, acmePage)), read(t, filepath.Join(out, zebraPage))
	want := `Initial findings shared with the maintainers on 2026-11-27 (<a href="https://github.com/example/acmedb/discussions/1">Discussion #1</a>). Full rerun on 2026-11-30 with method `
	if !strings.Contains(acme, want) || !strings.Contains(acme, "Corrections welcome through 2026-12-04.") {
		t.Error("acmedb's review timeline is wrong")
	}
	if !strings.Contains(acme, "Corrections welcome through 2026-12-04. Reply there or open an issue.</p>") {
		t.Error("acmedb's timeline doesn't say where to reply")
	}
	if strings.Contains(acme, "Their corrections are included.") {
		t.Error("acmedb's timeline claims corrections it doesn't have")
	}
	if !strings.Contains(zebra, `(<a href="https://github.com/example/zebradb/issues/9">Issue #9</a>)`) ||
		!strings.Contains(zebra, "Corrections welcome.") || strings.Contains(zebra, "Corrections welcome through") {
		t.Error("zebradb's timeline should name its issue and set no deadline")
	}
	if !strings.Contains(zebra, "Their corrections are included.") {
		t.Error("zebradb's timeline omits its corrections")
	}
}

func TestDownloadsAreCopiedBesideThePage(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	dir := filepath.Dir(filepath.Join(buildReports(t), acmePage))
	for _, f := range []string{"findings.csv", "buckets.json"} {
		want, _ := os.ReadFile(filepath.Join(goldenPages, "postgres-17", "acmedb.release", f))
		got, err := os.ReadFile(filepath.Join(dir, f))
		if err != nil || string(got) != string(want) {
			t.Errorf("%s beside the page differs from the snapshot's: %v", f, err)
		}
	}
}

func TestSiteHasNoPublishingCode(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	if _, err := os.Stat("publish.go"); !os.IsNotExist(err) {
		t.Error("site/publish.go still exists: publishing belongs to the results pipeline")
	}
	if strings.Contains(read(t, "main.go"), "publish-report") {
		t.Error("site/main.go still has a publish flag")
	}
}

func TestCompatibilityIndexListsPublishedReports(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t), "compatibility/index.html"))
	// Each published report fills the one line every report opens with.
	for _, want := range []string{`href="postgres-17/zebradb-0.9/"`,
		`<a href="postgres-17/acmedb-2.0.1/">acmedb 2.0.1</a>: matches PostgreSQL on 90.0% of tested features · 300 features tested · `} {
		if !strings.Contains(page, want) {
			t.Errorf("index lacks %q", want)
		}
	}
	if strings.Contains(page, "__%") {
		t.Error("the index shows the blank line beside published reports")
	}
	// With no published report, the line is blank.
	out := t.TempDir()
	if err := Build(Options{Root: "..", Out: out, Reports: t.TempDir()}); err != nil {
		t.Fatal(err)
	}
	if blank := read(t, filepath.Join(out, "compatibility/index.html")); !strings.Contains(blank, "Matches PostgreSQL on __% of tested features · __ features tested · __ crashes<") {
		t.Error("with no published report, the index lacks the blank line")
	}
	if strings.Contains(page, "<h2") {
		t.Error("the published reports add a section to the one-screen Compatibility page")
	}
}

func TestGenericCompatibilityPagesNameNoPublishedProduct(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	out := buildReports(t)
	for _, p := range []string{"compatibility/method/index.html", "compatibility/postgres-17/index.html"} {
		page := strings.ToLower(read(t, filepath.Join(out, p)))
		for _, name := range []string{"acmedb", "zebradb"} {
			if strings.Contains(page, name) {
				t.Errorf("%s names %s", p, name)
			}
		}
	}
}

func TestCaseStudyCardsShowTheirType(t *testing.T) {
	temper.Covers(t, "site.case_studies")
	page := read(t, filepath.Join(build(t, false), "findings/index.html"))
	if !strings.Contains(page, `<p class="study-type">Correctness check</p>`) {
		t.Error("the Feldera card doesn't say it's a correctness check")
	}
	if strings.Contains(page, "is published with the project&#39;s approval") || strings.Contains(page, "is published with the project's approval") {
		t.Error("the intro still claims every case study has the project's approval")
	}
}

func TestReportsPageListsEveryPublishedCompatibilityReport(t *testing.T) {
	temper.Covers(t, "site.reports")
	out := buildReports(t)
	page := read(t, filepath.Join(out, "reports/index.html"))
	for _, want := range []string{`href="../compatibility/method/"`, `href="../compatibility/"`} {
		if !strings.Contains(page, want) {
			t.Errorf("reports page lacks %q", want)
		}
	}
	if strings.Contains(page, `href="../case-studies/feldera/"`) {
		t.Error("the reports page lists a case study; case studies belong on Findings")
	}
	if !strings.Contains(read(t, filepath.Join(out, "capabilities/index.html")), `data-ph="capabilities-reports" href="../reports/"`) {
		t.Error("the capabilities page's reports button does not open the Reports page")
	}
	card := golden(t, "acmedb.release")["card"].(map[string]any)
	for _, want := range []string{`<p class="study-type">` + card["type"].(string) + `</p>`, `href="../compatibility/postgres-17/acmedb-2.0.1/"`,
		card["title"].(string), card["summary"].(string)} {
		if !strings.Contains(page, want) {
			t.Errorf("reports page lacks %q", want)
		}
	}
}

func TestDataPagePanelsComeInOrder(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t), acmePage))
	last := -1
	for _, h := range []string{"The scope", "Top findings", "How acmedb sits in that surface", "What a difference means for your app", "All findings", "The fine print"} {
		i := strings.Index(page, ">"+h)
		if i < 0 {
			t.Fatalf("page lacks the panel %q", h)
		}
		if i < last {
			t.Errorf("%q comes too early", h)
		}
		last = i
	}
	for _, want := range []string{`<div class="pct">90.0%</div>`, "acmedb 2.0.1", "Tested 2026-11-30",
		"<b>2,301</b><strong>PostgreSQL 17 features</strong>", "<b>300</b><strong>features we could compare</strong>",
		"<b>278</b><strong>give PostgreSQL&#39;s answer</strong><span>22 differ.",
		"Wrong data, silently", "The query succeeds and returns different values.", "Totals come out one too high.",
		"Knock-ons</td><td>12", "Didn&#39;t reproduce alone</td><td>1", "Method version 1.1",
		"1 finding withheld until the maintainers have handled it."} {
		if !strings.Contains(page, want) {
			t.Errorf("page lacks %q", want)
		}
	}
}

func TestEachDifferenceShowsAnExampleFromTheResults(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t), acmePage))
	start, end := strings.Index(page, ">What a difference means for your app"), strings.Index(page, ">All findings")
	if start < 0 || end < start {
		t.Fatal("page lacks the difference panel or the findings table")
	}
	panel := page[start:end]
	for _, want := range []string{
		`<a href="#aaaa000002">Example</a>: Totals come out one too high.`, `<pre class="ex-sql"><code>SELECT sum(x) FROM t</code></pre>`,
		`<div class="ex-side"><p class="ex-who">PostgreSQL</p><pre>10</pre></div><div class="ex-side"><p class="ex-who">acmedb</p><pre>11</pre></div>`,
		`<a href="#aaaa000001">Example</a>: Crash`, "<pre>The server crashed.</pre>", `<a href="#aaaa000004">Example</a>`} {
		if !strings.Contains(panel, want) {
			t.Errorf("difference panel lacks %q", want)
		}
	}
	if n := strings.Count(panel, `class="example"`); n != 3 {
		t.Errorf("difference panel shows %d examples, want 3: the row with no confirmed finding shows none", n)
	}
	// The bars stay together: every example comes after the last bar.
	if strings.LastIndex(panel, `class="bucket"`) > strings.Index(panel, ">What each looks like") {
		t.Error("an example sits between the bars, or the examples lack their heading")
	}
	if !strings.Contains(panel, `<span class="swatch bad"></span>Wrong data, silently`) {
		t.Error("an example lacks its row's label and color")
	}
	if !strings.Contains(page, "<b>800</b><strong>features acmedb is responsible for</strong><span>These features are covered by acmedb&#39;s documentation.</span>") {
		t.Error("scope step lacks its new title")
	}
}

var widthAttr = regexp.MustCompile(`style="width:([0-9.]+%)"`)

func TestBarsUseThePipelinesShares(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t), acmePage))
	g := golden(t, "acmedb.release")
	var want []string
	for _, r := range g["surface"].([]any) {
		m := r.(map[string]any)
		want = append(want, fmt.Sprintf("%.1f%%", m["match_share"].(float64)*100), fmt.Sprintf("%.1f%%", m["differ_share"].(float64)*100))
	}
	for _, b := range g["buckets"].([]any) {
		want = append(want, fmt.Sprintf("%.1f%%", b.(map[string]any)["share"].(float64)*100))
	}
	var got []string
	for _, m := range widthAttr.FindAllStringSubmatch(page, -1) {
		got = append(got, m[1])
	}
	if strings.Join(got, " ") != strings.Join(want, " ") || len(want) == 0 {
		t.Fatalf("bar widths %v, page.json gives %v", got, want)
	}
}

var rowAnchor = regexp.MustCompile(`<tr id="([a-z0-9]+)">`)

func TestFindingsAreOneSearchableTable(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t), acmePage))
	var got []string
	for _, m := range rowAnchor.FindAllStringSubmatch(page, -1) {
		got = append(got, m[1])
	}
	// by outcome (data, outage, app), as page.json lists them; 3 is withheld, 5 and 6 unconfirmed
	if strings.Join(got, ",") != "aaaa000002,aaaa000001,aaaa000004" {
		t.Fatalf("findings rows: %v", got)
	}
	for _, want := range []string{"<code>sum</code>", "<code>boom</code>", "<td>function</td>", "<td>operator</td>",
		`href="https://github.com/example/acmedb/issues/2"`, "Intermittent, 6/10"} {
		if !strings.Contains(page, want) {
			t.Errorf("page lacks %q", want)
		}
	}
	if strings.Contains(page, "aaaa000003") || strings.Contains(page, "secret") {
		t.Error("the page names the withheld finding")
	}
}

// An issue the product's base PostgreSQL release fails the same way says so,
// from page.json's inherited_from, in the findings and the Inherited list.
func TestInheritedFromTheBaseReleaseIsShown(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	out := buildReports(t)
	acme := html.UnescapeString(read(t, filepath.Join(out, acmePage)))
	if !strings.Contains(acme, "inherited from PostgreSQL 15.12") {
		t.Error("the findings don't say an issue is inherited from PostgreSQL 15.12")
	}
	if !strings.Contains(acme, "</code>: PostgreSQL 15.12</li>") {
		t.Error("the Inherited list doesn't name the base release")
	}
}

// The page leaves out where the differences come from and the tracker count:
// readers found the panel hard to follow. The PDF still has it.
func TestPageLeavesOutTheCausesPanel(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	acme := html.UnescapeString(regexp.MustCompile(`<[^>]+>`).ReplaceAllString(read(t, filepath.Join(buildReports(t), acmePage)), ""))
	for _, gone := range []string{"Where the differences come from", "acmedb's issue tracker"} {
		if strings.Contains(acme, gone) {
			t.Errorf("the page still shows %q", gone)
		}
	}
}

// Differences the isolated check couldn't run alone are listed apart from the
// findings, from page.json's unverified, and only when there are some.
func TestReportListsUnverifiedApart(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	if strings.Contains(html.UnescapeString(read(t, filepath.Join(buildReports(t), acmePage))), "Couldn't isolate") {
		t.Error("a page with no unverified differences shows the section")
	}
	reports := snapshots(t)
	p := filepath.Join(reports, "postgres-17", "acmedb.release", "page.json")
	var v map[string]any
	b, _ := os.ReadFile(p)
	json.Unmarshal(b, &v)
	v["unverified"] = []any{map[string]any{"anchor": "aaaa000009", "feature_name": "lonely_fn",
		"what": "Silent wrong answer", "statements": 4, "confirmation": "Couldn't isolate"}}
	b, _ = json.Marshal(v)
	os.WriteFile(p, b, 0o644)
	page := html.UnescapeString(read(t, filepath.Join(buildFrom(t, reports), acmePage)))
	for _, want := range []string{"Couldn't isolate · 1", "<code>lonely_fn</code>", "They still count in the score."} {
		if !strings.Contains(page, want) {
			t.Errorf("page lacks %q", want)
		}
	}
}
