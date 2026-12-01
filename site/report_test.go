package main

import (
	"encoding/json"
	"fmt"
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

func TestPageSectionsComeInTeaserOrder(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t), acmePage))
	last := -1
	for _, h := range []string{"Where the risk is", "Biggest risks", "How the risk is distributed", "Where the score was lost", "All findings", "Not counted", "Method and reproduction"} {
		i := strings.Index(page, ">"+h+"<")
		if i < 0 {
			t.Fatalf("page lacks the heading %q", h)
		}
		if i < last {
			t.Errorf("%q comes too early", h)
		}
		last = i
	}
}

var cellAttr = regexp.MustCompile(`data-cell="([^"]*)"`)

func TestGridShowsPageJSONsCells(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t), acmePage))
	var want []string
	for _, r := range golden(t, "acmedb.release")["risks"].([]any) {
		for _, c := range r.(map[string]any)["cells"].([]any) {
			cm := c.(map[string]any)
			want = append(want, fmt.Sprintf("%v/%v", cm["issues"], cm["statements"]))
		}
	}
	var got []string
	for _, m := range cellAttr.FindAllStringSubmatch(page, -1) {
		got = append(got, m[1])
	}
	if strings.Join(got, " ") != strings.Join(want, " ") || len(want) == 0 {
		t.Fatalf("grid cells %v, page.json has %v", got, want)
	}
}

func TestEveryListedIssueHasItsAnchor(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t), acmePage))
	for _, id := range []string{"aaaa000001", "aaaa000002", "aaaa000004"} {
		if strings.Count(page, `id="`+id+`"`) != 1 {
			t.Errorf("issue %s has no anchor, or more than one", id)
		}
	}
	for _, want := range []string{"SELECT sum(x) FROM t", "oracle confirm acmedb.release --bucket aaaa000002", "Confirmed 10/10",
		`href="https://github.com/example/acmedb/issues/2"`, `href="https://github.com/example/upstream/issues/1"`,
		"Totals come out one too high.", "Intermittent, 6/10", "1 finding withheld until the maintainers have handled it."} {
		if !strings.Contains(page, want) {
			t.Errorf("page lacks %q", want)
		}
	}
	if strings.Contains(page, "aaaa000003") || strings.Contains(page, "secret") {
		t.Error("the page names the withheld finding")
	}
}

func TestHeaderShowsPageJSONsNumbers(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t), acmePage))
	for _, want := range []string{
		"Matches PostgreSQL on 90.0% of tested features · 300 features tested · 1 crash · 1 silent wrong answer",
		"acmedb 2.0.1", "Tested 2026-11-30", "Django: 90.0%", "Method version 1.1",
		"Knock-ons</td><td>12", "Not claimed</td><td>400", "Didn&#39;t reproduce alone</td><td>1",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("page lacks %q", want)
		}
	}
}

func TestAnotherPageVersionIsRefused(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	reports := snapshots(t)
	p := filepath.Join(reports, "postgres-17", "acmedb.release", "page.json")
	b, _ := os.ReadFile(p)
	s := strings.Replace(string(b), `"page_version": 1`, `"page_version": 2`, 1)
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
	if !strings.Contains(read(t, filepath.Join(out, acmePage)), `Maintainers: corrections welcome. Reply on <a href="https://github.com/example/acmedb/discussions/1">`) {
		t.Error("the maintainers' line is missing")
	}
}

func TestReviewNoteMentionsCorrectionsOnlyWhenThereAreSome(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	out := buildReports(t)
	acme, zebra := read(t, filepath.Join(out, acmePage)), read(t, filepath.Join(out, zebraPage))
	if !strings.Contains(acme, "Shared with the maintainers on 2026-11-27 in") || strings.Contains(acme, "Their corrections are included.") {
		t.Error("acmedb's review note is wrong")
	}
	if !strings.Contains(zebra, "Their corrections are included.") {
		t.Error("zebradb's review note omits its corrections")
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
	for _, want := range []string{`href="postgres-17/acmedb-2.0.1/"`, `href="postgres-17/zebradb-0.9/"`} {
		if !strings.Contains(page, want) {
			t.Errorf("index lacks %q", want)
		}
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
	page := read(t, filepath.Join(build(t, false), "case-studies/index.html"))
	if !strings.Contains(page, `<p class="study-type">Correctness check</p>`) {
		t.Error("the Feldera card doesn't say it's a correctness check")
	}
	if strings.Contains(page, "is published with the project&#39;s approval") || strings.Contains(page, "is published with the project's approval") {
		t.Error("the intro still claims every case study has the project's approval")
	}
}

func TestPublishedReportsAreCompatibilityCaseStudies(t *testing.T) {
	temper.Covers(t, "site.case_studies")
	page := read(t, filepath.Join(buildReports(t), "case-studies/index.html"))
	card := golden(t, "acmedb.release")["card"].(map[string]any)
	for _, want := range []string{`<p class="study-type">` + card["type"].(string) + `</p>`, `href="../compatibility/postgres-17/acmedb-2.0.1/"`,
		card["title"].(string), card["summary"].(string)} {
		if !strings.Contains(page, want) {
			t.Errorf("case studies page lacks %q", want)
		}
	}
}

func TestGridCellsReadAsStatementsAndTheirIssues(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t), acmePage))
	for _, want := range []string{
		"<strong>1 issue</strong><br><span class=\"note\">from 1 statement</span>",
		"how many of that source&#39;s statements differed from PostgreSQL, and how many distinct issues caused them",
		"One issue can show up in several columns, and it counts in each.",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("page lacks %q", want)
		}
	}
}
