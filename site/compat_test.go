package main

import (
	"encoding/json"
	"html"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"github.com/turbolytics/temper"
	"github.com/turbolytics/temper/internal/load"
)

func TestCompatibilityPagesInNavAndSitemap(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	out := build(t, false)
	for _, p := range pages {
		if !strings.Contains(read(t, filepath.Join(out, p)), `compatibility/">Compatibility</a>`) {
			t.Errorf("%s has no Compatibility link", p)
		}
	}
	sm := read(t, filepath.Join(out, "sitemap.xml"))
	for _, u := range []string{"compatibility/", "compatibility/method/", "compatibility/postgres-17/"} {
		if !strings.Contains(sm, "https://temper.turbolytics.io/"+u+"</loc>") {
			t.Errorf("sitemap lacks %s", u)
		}
	}
}

// Every member of every list in compat/postgres appears on the inventory
// page, under a section that gives the list's size.
func TestInventoryListsEveryMember(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	p, errs := load.Load("../compat/postgres")
	if len(errs) != 0 {
		t.Fatal(errs)
	}
	page := read(t, filepath.Join(build(t, false), "compatibility", "postgres-17", "index.html"))
	total := 0
	for _, l := range p.Lattices {
		total += len(l.Members)
		sec := html.UnescapeString(section(t, page, l.ID))
		for _, m := range l.Members {
			if !strings.Contains(sec, "<code>"+m.Key+"</code>") {
				t.Errorf("%s/%s is missing", l.ID, m.Key)
			}
		}
		if !strings.Contains(sec, commas(len(l.Members))+" ") {
			t.Errorf("%s section does not give its size %d", l.ID, len(l.Members))
		}
	}
	if total < 2000 || !strings.Contains(page, commas(total)+" features") {
		t.Errorf("page does not give the total, %d features", total)
	}
}

// section is the inventory page's section for one list.
func section(t *testing.T, page, id string) string {
	t.Helper()
	start := strings.Index(page, `<section class="inventory-list" id="`+listAnchor(id)+`"`)
	if start < 0 {
		t.Fatalf("no section for %s", id)
	}
	rest := page[start:]
	if end := strings.Index(rest[1:], `<section class="inventory-list"`); end >= 0 {
		return rest[:end+1]
	}
	return rest
}

func TestInventoryLinksSourcesAtTheTag(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	page := read(t, filepath.Join(build(t, false), "compatibility", "postgres-17", "index.html"))
	for _, want := range []string{
		`href="https://github.com/postgres/postgres/blob/REL_17_12/doc/src/sgml/func.sgml#L1192"`,   // abs
		`href="https://github.com/postgres/postgres/blob/REL_17_12/doc/src/sgml/ref/abort.sgml"`,    // ABORT
		`href="https://github.com/postgres/postgres/blob/REL_17_12/src/backend/utils/errcodes.txt"`, // every SQLSTATE
		"REL_17_12",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("inventory page lacks %s", want)
		}
	}
}

// The inventory says which captured applications use a member.
func TestInventoryShowsApplicationUse(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	page := read(t, filepath.Join(build(t, false), "compatibility", "postgres-17", "index.html"))
	sec := section(t, page, "sql.command")
	row := sec[strings.Index(sec, "<code>SELECT</code>"):]
	row = row[:strings.Index(row, "</tr>")]
	for _, app := range []string{"Django", "psycopg", "pg_dump"} {
		if !strings.Contains(row, app) {
			t.Errorf("SELECT row does not name %s: %s", app, row)
		}
	}
}

func TestMethodPagePinsVersionsAndReproduces(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	page := read(t, filepath.Join(build(t, false), "compatibility", "method", "index.html"))
	for _, want := range []string{
		"postgres:17.12@sha256:87c8b42f423b45d5247e6aa8fdb2e7762fec164c68a50fe3eb07e7bfcaf4dbcf",
		"REL_17_12", "pglast", "7.25", "psycopg", "3.3.9", "Django", "6.1.3", "pg_dump",
		"make compat-postgres", `href="../postgres-17/"`,
		"github.com/turbolytics/temper/tree/main/compat/postgres",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("method page lacks %q", want)
		}
	}
}

// The compatibility pages describe the method and Postgres. They name no
// system under test: a system's results go public only after its
// maintainers have seen them. The one exception is the index's list of
// published reports, which names exactly the products that have one.
func TestCompatibilityPagesNameNoSystem(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	out := build(t, false)
	published, err := loadReports(filepath.Join("..", "site", "reports"))
	if err != nil {
		t.Fatal(err)
	}
	allowed := map[string]bool{}
	for _, r := range published {
		allowed[strings.ToLower(r.Name)] = true
	}
	for _, p := range []string{"compatibility/index.html", "compatibility/method/index.html", "compatibility/postgres-17/index.html"} {
		page := strings.ToLower(read(t, filepath.Join(out, p)))
		// Whole words: PostgreSQL's own MATERIALIZED VIEW is not Materialize.
		for _, name := range []string{"pg_duckdb", "duckdb", "motherduck", "doltgres", "dolthub", "cockroachdb", "yugabytedb", "neon", "supabase", "aurora", "alloydb", "risingwave", "materialize"} {
			if p == "compatibility/index.html" && allowed[name] {
				continue
			}
			if regexp.MustCompile(`\b` + name + `\b`).MatchString(page) {
				t.Errorf("%s names %s", p, name)
			}
		}
	}
}

// The inventory downloads as JSON: every member of every list, with its
// source, and the PostgreSQL tag it came from.
func TestInventoryDownloadsAsJSON(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	p, errs := load.Load("../compat/postgres")
	if len(errs) != 0 {
		t.Fatal(errs)
	}
	out := build(t, false)
	var doc struct {
		Postgres struct{ Tag, Image string }
		License  string
		Total    int
		Lists    []struct {
			ID       string
			Count    int
			Features []struct {
				Key       string   `json:"key"`
				Source    string   `json:"source"`
				SourceURL string   `json:"source_url"`
				UsedBy    []string `json:"used_by"`
			}
		}
	}
	raw := read(t, filepath.Join(out, "compatibility", "postgres-17", "inventory.json"))
	if err := json.Unmarshal([]byte(raw), &doc); err != nil {
		t.Fatal(err)
	}
	if doc.Postgres.Tag != "REL_17_12" || !strings.HasPrefix(doc.Postgres.Image, "postgres:17.12@sha256:") || !strings.Contains(doc.License, "PostgreSQL License") {
		t.Errorf("postgres = %+v, license = %q", doc.Postgres, doc.License)
	}
	got := map[string]bool{}
	total := 0
	for _, l := range doc.Lists {
		if l.Count != len(l.Features) {
			t.Errorf("%s: count %d, %d features", l.ID, l.Count, len(l.Features))
		}
		for _, f := range l.Features {
			got[l.ID+"/"+f.Key] = true
			if f.Source == "" {
				t.Errorf("%s/%s has no source", l.ID, f.Key)
			}
		}
		total += len(l.Features)
	}
	for _, l := range p.Lattices {
		for _, m := range l.Members {
			if !got[l.ID+"/"+m.Key] {
				t.Errorf("%s/%s missing from inventory.json", l.ID, m.Key)
			}
		}
	}
	if doc.Total != total {
		t.Errorf("total %d, want %d", doc.Total, total)
	}
	for _, page := range []string{"compatibility/method/index.html", "compatibility/postgres-17/index.html"} {
		if !strings.Contains(read(t, filepath.Join(out, page)), `inventory.json"`) {
			t.Errorf("%s does not link inventory.json", page)
		}
	}
}

// The method page carries the method's version and date, the publication
// rules, and the weights rule from corpus/apps.json among its limits.
func TestMethodPageVersionRulesAndWeights(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	out := build(t, false)
	page := html.UnescapeString(read(t, filepath.Join(out, "compatibility", "method", "index.html")))
	for _, want := range []string{
		"Method version 1.2.1", "2026-12-02",
		"we share them with the product's maintainers", "only with the vendor's approval",
		"counts once in the feature weights, however many statements it sent",
		"Every statement is replayed as SQL text. Each application's capture also keeps its wire recording, for a protocol replay later.",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("method page lacks %q", want)
		}
	}
	if strings.Contains(page, "node-postgres") || strings.Contains(page, "make up") {
		t.Error("method page still carries the old skew line")
	}
	// No fixed waiting period: results go out once the maintainers have seen
	// them and their corrections are in.
	if strings.Contains(page, "7 days") {
		t.Error("method page still sets a 7-day review period")
	}
	inv := read(t, filepath.Join(out, "compatibility", "postgres-17", "index.html"))
	if !strings.Contains(inv, "Method version 1.2.1") {
		t.Error("inventory page lacks the method version")
	}
	var doc struct {
		MethodVersion string `json:"method_version"`
		MethodDate    string `json:"method_date"`
	}
	if err := json.Unmarshal([]byte(read(t, filepath.Join(out, "compatibility", "postgres-17", "inventory.json"))), &doc); err != nil {
		t.Fatal(err)
	}
	if doc.MethodVersion != "1.2.1" || doc.MethodDate != "2026-12-02" {
		t.Errorf("inventory.json method = %q %q", doc.MethodVersion, doc.MethodDate)
	}
}

// The method page states the score, the scope and fairness the
// way the harness computes them, and reads the control run from METHOD.
func TestMethodPageMatchesTheHarness(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	page := html.UnescapeString(read(t, filepath.Join(build(t, false), "compatibility", "method", "index.html")))
	for _, want := range []string{
		// The score: five lists, tested features only, coverage beside it.
		"scores five lists, less what your product doesn't claim:",
		"<li>SQL commands</li>", "<li>Query syntax</li>", "<li>Functions</li>", "<li>Operators</li>", "<li>Data types</li>",
		"The score always appears with its coverage and the counts of crashes and silent wrong answers.",
		// The method in a few lines: a rounded test count, a second PostgreSQL
		// server as the control, noise dropped, clean against itself.
		"We run over 60,000 compatibility tests.", "your product and to PostgreSQL 17.12",
		"a second PostgreSQL server", "When the two disagree, the test isn't deterministic, so we drop it.",
		"The tests are tested.", "PostgreSQL against PostgreSQL",
		"so every difference in your report comes from your product.",
		// The outcomes live in the harness's README, one link away.
		"compat/postgres#outcomes",
		// Scope and fairness.
		"public documentation", "claiming less",
		"We'll never change our answers based on payment.", "anyone can download and run, whether open source or source-available",
		"dispute",
		// A sample finding.
		"Illustrative",
		"What a paid report includes",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("method page lacks %q", want)
		}
	}
	if strings.Contains(page, "<h2>Outcomes</h2>") {
		t.Error("the method page still lists the outcomes; they live in compat/postgres/README.md")
	}
	// The harness's README lists the outcomes, grouped as the score treats them.
	readme := read(t, "../compat/postgres/README.md")
	for _, want := range []string{
		"## Outcomes",
		"Lowers the score", "Counts as a pass", "Removed before scoring",
		"0A000", "not supported, unsupported or not implemented",
		"Crashes and silent wrong answers are the most serious outcomes",
		"Different column name", "?column?",
	} {
		if !strings.Contains(readme, want) {
			t.Errorf("compat/postgres/README.md lacks %q", want)
		}
	}
}

// The method page leads with what a report gives a technical leader, then
// the method in one paragraph, a sample finding, independence, what a paid
// report includes and its limits. Reference material comes last.
func TestMethodPageLeadsWithTheValue(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	page := html.UnescapeString(read(t, filepath.Join(build(t, false), "compatibility", "method", "index.html")))
	for _, want := range []string{
		"<h1>What a compatibility report gives you</h1>",
		"as an independent third party",
		"Bugs found before your customers find them.",
		"Your bug surface area.",
		"A claim you can back up.",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("method page lacks %q", want)
		}
	}
	last := -1
	for _, h := range []string{"What you get", "How it works", "What a finding looks like", "Independent by design", "What a paid report includes", "Limits", "Pinned versions", "Reproduce it"} {
		i := strings.Index(page, "<h2>"+h+"</h2>")
		if i < 0 {
			t.Fatalf("method page has no %q section", h)
		}
		if i < last {
			t.Errorf("%q comes too early", h)
		}
		last = i
	}
	// The method is one paragraph, not a section per mechanism.
	for _, gone := range []string{"From statements to features", "How a statement is compared", "Checking the harness", "<h2>Glossary</h2>", "<h2>The corpus</h2>"} {
		if strings.Contains(page, gone) {
			t.Errorf("method page still carries %q", gone)
		}
	}
	if strings.Contains(page, "<h1>PostgreSQL compatibility, tested</h1>") {
		t.Error("the method page repeats the short page's headline")
	}
}

// The Compatibility page is one screen for a buyer: a headline, one
// sentence, three points and a button that opens an email asking for the
// product, the Postgres version it targets and a reply address. The method
// lives on its own page, for the engineer the buyer forwards it to.
func TestCompatibilityPageIsOneScreenForABuyer(t *testing.T) {
	temper.Covers(t, "site.compatibility_offer")
	out := build(t, false)
	page := html.UnescapeString(read(t, filepath.Join(out, "compatibility", "index.html")))
	for _, want := range []string{
		"<h1>PostgreSQL compatibility, tested</h1>",
		"We run tens of thousands of real PostgreSQL statements on your product and on PostgreSQL 17, and compare every answer.",
		// The headline every report opens with, blank until a published
		// report can fill it.
		"Every report opens with one line:",
		"Matches PostgreSQL on __% of tested features · __ features tested · __ crashes · __ silent wrong answers",
		"Real workloads.", "2,301 PostgreSQL 17 features, exercised by PostgreSQL's own tests and by Hibernate ORM, Django, psycopg, Prisma and pg_dump.",
		"Every finding reproduces.", "Run against PostgreSQL itself, the harness finds no differences.",
		"Fair by design.", "You review results first. Payment never changes them.",
		"Get a compatibility report →",
		`<a href="method/">How the method works</a>`, `<a href="postgres-17/">PostgreSQL 17 inventory</a>`,
	} {
		if !strings.Contains(page, want) {
			t.Errorf("compatibility page lacks %q", want)
		}
	}
	// The button opens an email that asks for the three things.
	m := regexp.MustCompile(`<a class="button" data-ph="cta-compatibility" href="(mailto:[^"]+)"`).FindStringSubmatch(page)
	if m == nil {
		t.Fatal("the button is not a mailto link")
	}
	u, err := url.Parse(m[1])
	if err != nil {
		t.Fatal(err)
	}
	body := u.Query().Get("body")
	for _, want := range []string{"Product:", "Postgres version you target:", "Email:"} {
		if !strings.Contains(body, want) {
			t.Errorf("the email body lacks %q: %q", want, body)
		}
	}
	if u.Query().Get("subject") == "" {
		t.Error("the email has no subject")
	}
	// The method stays off this page.
	for _, gone := range []string{`id="fairness"`, "Lowers the score", "Pinned versions"} {
		if strings.Contains(page, gone) {
			t.Errorf("compatibility page still carries the method: %q", gone)
		}
	}
	if n := strings.Count(page, "<h2"); n > 0 {
		t.Errorf("compatibility page has %d sections; it is one screen", n)
	}
	// The method page and the inventory lead back to each other and to the offer.
	method := read(t, filepath.Join(out, "compatibility", "method", "index.html"))
	if !strings.Contains(method, `href="`+m[1]+`"`) && !strings.Contains(html.UnescapeString(method), `href="`+m[1]+`"`) {
		t.Error("the method page's button does not open the same email")
	}
	inv := read(t, filepath.Join(out, "compatibility", "postgres-17", "index.html"))
	if !strings.Contains(inv, `href="../method/"`) {
		t.Error("the inventory page does not link the method page")
	}
}

// How it works shows one test going to the product and to PostgreSQL, and
// the answers being compared, as a diagram a screen reader can name.
func TestMethodPageDiagramsOneTest(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	page := html.UnescapeString(read(t, filepath.Join(build(t, false), "compatibility", "method", "index.html")))
	for _, want := range []string{
		`<figure class="flow">`, `role="img"`,
		"One test goes to your product and to PostgreSQL 17.12, and the answers are compared.",
		">Your product<", ">system under test<", ">PostgreSQL 17.12<", ">Compare<",
		">rows · column types · error codes<", ">Same answer<", ">Different answer<",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("method page lacks %q", want)
		}
	}
}

// over rounds a count down for prose, so "52,296" reads "over 50,000".
func TestOverRoundsDown(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	for n, want := range map[int]string{52296: "over 50,000", 50000: "50,000", 9876: "over 9,000", 400: "400"} {
		if got := over(n); got != want {
			t.Errorf("over(%d) = %q, want %q", n, got, want)
		}
	}
}

// The pipeline names the test applications in corpus/apps.json; the site
// renders those names and computes nothing.
func TestMethodPageNamesAppsFromAppsFile(t *testing.T) {
	temper.Covers(t, "site.compatibility")
	raw, err := os.ReadFile(filepath.Join("..", "compat", "postgres", "corpus", "apps.json"))
	if err != nil {
		t.Fatal(err)
	}
	var f struct {
		Names       string `json:"names"`
		WeightsNote string `json:"weights_note"`
	}
	if err := json.Unmarshal(raw, &f); err != nil {
		t.Fatal(err)
	}
	out := build(t, false)
	page := html.UnescapeString(read(t, filepath.Join(out, "compatibility", "method", "index.html")))
	for _, want := range []string{f.Names, f.WeightsNote} {
		if want == "" || !strings.Contains(page, want) {
			t.Errorf("method page lacks %q from apps.json", want)
		}
	}
}
