package main

import (
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"github.com/turbolytics/temper"
)

// buildReports publishes the fixtures, after prepare may change their
// sources, and builds the site from the snapshots.
func buildReports(t *testing.T, prepare func(name, src string)) string {
	t.Helper()
	reports := filepath.Join(t.TempDir(), "reports")
	for _, name := range []string{"acmedb.release", "zebradb.release"} {
		src := fixture(t, name)
		if prepare != nil {
			prepare(name, src)
		}
		if err := publish(src, filepath.Join(reports, "postgres-17", name)); err != nil {
			t.Fatal(err)
		}
	}
	out := t.TempDir()
	if err := Build(Options{Root: "..", Out: out, Reports: reports}); err != nil {
		t.Fatal(err)
	}
	return out
}

const acmePage = "compatibility/postgres-17/acmedb-2.0.1/index.html"
const zebraPage = "compatibility/postgres-17/zebradb-0.9/index.html"

var rankAttr = regexp.MustCompile(`data-rank="(\d+)"`)

// section is the HTML between id="name" and the section's end.
func reportSection(t *testing.T, page, id string) string {
	t.Helper()
	i := strings.Index(page, `id="`+id+`"`)
	if i < 0 {
		t.Fatalf("no section %q", id)
	}
	rest := page[i:]
	if j := strings.Index(rest, "</section>"); j >= 0 {
		rest = rest[:j]
	}
	return rest
}

func ranks(html string) []string {
	var out []string
	for _, m := range rankAttr.FindAllStringSubmatch(html, -1) {
		out = append(out, m[1])
	}
	return out
}

func TestReportListsEveryConfirmedFindingInRankOrder(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t, nil), acmePage))
	// 3 is withheld, 5 intermittent, 6 didn't reproduce alone.
	if got := strings.Join(ranks(reportSection(t, page, "findings")), ","); got != "1,2,4" {
		t.Fatalf("confirmed findings on the page: %s, want 1,2,4", got)
	}
	for _, want := range []string{"Confirmed 10/10", "SELECT sum(x) FROM t", "oracle confirm acmedb.release --bucket aaaa000002",
		`href="https://github.com/example/acmedb/issues/2"`, `href="https://github.com/example/upstream/issues/1"`} {
		if !strings.Contains(page, want) {
			t.Errorf("page lacks %q", want)
		}
	}
}

func TestIntermittentFindingsOnlyInTheirSection(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t, nil), acmePage))
	if got := strings.Join(ranks(reportSection(t, page, "intermittent")), ","); got != "5" {
		t.Fatalf("intermittent section ranks: %s, want 5", got)
	}
	if strings.Count(page, `data-rank="5"`) != 1 || !strings.Contains(page, "Intermittent, 6/10") {
		t.Error("the intermittent finding appears outside its section, or without its count")
	}
}

func TestReportCountsMatchItsInputs(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t, nil), acmePage))
	for _, want := range []string{
		"Matches PostgreSQL on 90.0% of tested features · 300 features tested · 1 crash · 1 silent wrong answer",
		"acmedb 2.0.1", "Tested 2026-11-30",
		"1 finding withheld until the maintainers have handled it.",
		"Knock-ons</td><td>12", "Noise</td><td>7", "Row order</td><td>9", "Not claimed</td><td>400",
		"Didn&#39;t reproduce alone</td><td>1",
		"Django: 90.0%", "Method version 1.1",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("page lacks %q", want)
		}
	}
	if strings.Contains(page, "secret") {
		t.Error("the page names the withheld finding")
	}
}

var ctaBlock = regexp.MustCompile(`(?s)<aside class="cta">.*?</aside>`)

func TestCallToActionIsTheSameOnEveryReport(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	out := buildReports(t, nil)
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
	out := buildReports(t, nil)
	acme, zebra := read(t, filepath.Join(out, acmePage)), read(t, filepath.Join(out, zebraPage))
	if !strings.Contains(acme, "Shared with the maintainers on 2026-11-27 in") || strings.Contains(acme, "Their corrections are included.") {
		t.Error("acmedb's review note is wrong")
	}
	if !strings.Contains(zebra, "Their corrections are included.") {
		t.Error("zebradb's review note omits its corrections")
	}
}

func TestReportWithNothingConfirmedSaysSo(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	out := buildReports(t, func(name, src string) {
		if name == "acmedb.release" {
			if err := os.Remove(filepath.Join(src, "confirm.json")); err != nil {
				t.Fatal(err)
			}
		}
	})
	page := read(t, filepath.Join(out, acmePage))
	if !strings.Contains(page, "No finding is confirmed yet.") || len(ranks(reportSection(t, page, "findings"))) != 0 {
		t.Error("an unconfirmed report lists findings as confirmed")
	}
}

func TestReportOffersEveryFindingForDownload(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	out := buildReports(t, nil)
	dir := filepath.Dir(filepath.Join(out, acmePage))
	csv := read(t, filepath.Join(dir, "findings.csv"))
	if !strings.HasPrefix(csv, "rank,id,type,outcome,feature,statements,test_suite_statements,confirmed,issue,inherited\n") {
		t.Fatalf("findings.csv header: %q", strings.SplitN(csv, "\n", 2)[0])
	}
	if strings.Contains(csv, "aaaa000003") || !strings.Contains(csv, "aaaa000005") {
		t.Error("findings.csv must list every bucket but the withheld one")
	}
	if _, err := os.Stat(filepath.Join(dir, "buckets.json")); err != nil {
		t.Error("buckets.json isn't beside the page")
	}
}

func TestCompatibilityIndexListsPublishedReports(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	page := read(t, filepath.Join(buildReports(t, nil), "compatibility/index.html"))
	for _, want := range []string{`href="postgres-17/acmedb-2.0.1/"`, `href="postgres-17/zebradb-0.9/"`} {
		if !strings.Contains(page, want) {
			t.Errorf("index lacks %q", want)
		}
	}
}

func TestGenericCompatibilityPagesNameNoPublishedProduct(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	out := buildReports(t, nil)
	for _, p := range []string{"compatibility/method/index.html", "compatibility/postgres-17/index.html"} {
		page := strings.ToLower(read(t, filepath.Join(out, p)))
		for _, name := range []string{"acmedb", "zebradb"} {
			if strings.Contains(page, name) {
				t.Errorf("%s names %s", p, name)
			}
		}
	}
}

func TestFindingsNeedTenRunsToCountAsConfirmed(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	out := buildReports(t, func(name, src string) {
		if name == "acmedb.release" {
			p := filepath.Join(src, "confirm.json")
			b, _ := os.ReadFile(p)
			s := strings.Replace(string(b), `"confirmed": 10,
  "runs": 10,
  "statement": "app:django:20"`, `"confirmed": 2,
  "runs": 2,
  "statement": "app:django:20"`, 1)
			if s == string(b) {
				t.Fatal("fixture edit missed")
			}
			os.WriteFile(p, []byte(s), 0o644)
		}
	})
	page := read(t, filepath.Join(out, acmePage))
	if got := strings.Join(ranks(reportSection(t, page, "findings")), ","); got != "1,4" {
		t.Fatalf("a 2/2 finding counts as confirmed: %s", got)
	}
}

func TestReportNamesMustBeSafePathSegments(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	reports := filepath.Join(t.TempDir(), "reports")
	src := fixture(t, "acmedb.release")
	edit(t, filepath.Join(src, "review.yml"), "name: acmedb", "name: acme db")
	if err := publish(src, filepath.Join(reports, "postgres-17", "acmedb.release")); err == nil {
		if _, err := loadReports(reports); err == nil {
			t.Fatal("a name with a space became a page path")
		}
	}
}

func TestTwoSnapshotsWithOnePageFail(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	reports := filepath.Join(t.TempDir(), "reports")
	for _, dir := range []string{"acmedb.release", "acmedb.copy"} {
		if err := publish(fixture(t, "acmedb.release"), filepath.Join(reports, "postgres-17", dir)); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := loadReports(reports); err == nil || !strings.Contains(err.Error(), "acmedb-2.0.1") {
		t.Fatalf("two snapshots for one page: %v", err)
	}
}

func TestALeftoverOldSnapshotIsNotAReport(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	reports := filepath.Join(t.TempDir(), "reports")
	for _, dir := range []string{"acmedb.release", "acmedb.release.old"} {
		if err := publish(fixture(t, "acmedb.release"), filepath.Join(reports, "postgres-17", dir)); err != nil {
			t.Fatal(err)
		}
	}
	rs, err := loadReports(reports)
	if err != nil || len(rs) != 1 {
		t.Fatalf("loaded %d reports, err %v", len(rs), err)
	}
}
