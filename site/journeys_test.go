package main

import (
	"encoding/json"
	"html"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"github.com/turbolytics/temper"
)

// journeysGolden holds the journeys page.json the oracle's tests produce, one
// subdirectory per report (dbt-postgres/).
const journeysGolden = "../journeys/dbt/recipe/oracle/tests/fixtures/pages"

const journeysReportPage = "journeys/dbt-postgres/index.html"

func buildJourneys(t *testing.T, dir string) string {
	t.Helper()
	out := t.TempDir()
	if err := Build(Options{Root: "..", Out: out, Journeys: dir}); err != nil {
		t.Fatal(err)
	}
	return out
}

// mutatedJourneys copies the golden page.json, applies mutate, and returns a
// journeys dir holding the result.
func mutatedJourneys(t *testing.T, mutate func(map[string]any)) string {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(journeysGolden, "dbt-postgres", "page.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v map[string]any
	if err := json.Unmarshal(b, &v); err != nil {
		t.Fatal(err)
	}
	mutate(v)
	dir := filepath.Join(t.TempDir(), "journeys")
	if err := os.MkdirAll(filepath.Join(dir, "dbt-postgres"), 0o755); err != nil {
		t.Fatal(err)
	}
	out, _ := json.Marshal(v)
	if err := os.WriteFile(filepath.Join(dir, "dbt-postgres", "page.json"), out, 0o644); err != nil {
		t.Fatal(err)
	}
	return dir
}

func TestJourneysMatrixRendersDistribution(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	page := read(t, filepath.Join(buildJourneys(t, journeysGolden), journeysReportPage))
	// YugabyteDB stopped 4 of 5 observability runs; pg_duckdb had a wrong result.
	for _, want := range []string{
		`<span class="cell-head">stopped</span><span class="cell-sub">` + "4\u00a0of\u00a05\u00a0runs</span>",
		`<span class="cell-head">differs</span><span class="cell-sub">` + "1\u00a0of\u00a04\u00a0models</span>",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("the matrix is missing %s", want)
		}
	}
}

func TestJourneysExemptCellRendersReason(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	reason := "credentialed, K=1 budget"
	dir := mutatedJourneys(t, func(v map[string]any) {
		for _, r := range v["rows"].([]any) {
			for _, c := range r.(map[string]any)["cells"].([]any) {
				cell := c.(map[string]any)
				if cell["journey"] == "observability" && cell["subject"] == "pg_clickhouse" {
					cell["label"], cell["headline"], cell["tone"], cell["exempt_reason"], cell["detail"] = "not run", "not run", "exempt", reason, reason
				}
			}
		}
	})
	page := read(t, filepath.Join(buildJourneys(t, dir), journeysReportPage))
	if !strings.Contains(page, reason) {
		t.Error("the exempt cell does not show its reason")
	}
	if !strings.Contains(page, `class="cell exempt"`) {
		t.Error("the exempt cell does not carry the pipeline's exempt tone")
	}
}

func TestJourneysStepShowsAttribution(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	page := read(t, filepath.Join(buildJourneys(t, journeysGolden), journeysReportPage))
	for _, want := range []string{"$ dbt run", "jaffle-shop-classic", "2026-12-03"} {
		if !strings.Contains(page, want) {
			t.Errorf("the step attribution is missing %q", want)
		}
	}
}

func TestJourneysWalkthroughIsATwoColumnTable(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	page := read(t, filepath.Join(buildJourneys(t, journeysGolden), journeysReportPage))
	for _, want := range []string{
		`<table class="journey-steps">`,
		"<th>Step</th><th>What it does</th>",
		"The very first thing a new dbt user runs.",          // the journey's why, from page.json
		"Loads the project&#39;s CSV files into raw tables.", // a step's does, from page.json
	} {
		if !strings.Contains(page, want) {
			t.Errorf("the walkthrough is missing %q", want)
		}
	}
}

// replaceStrings rewrites old to new in every string value of a decoded JSON tree.
func replaceStrings(v any, old, new string) any {
	switch x := v.(type) {
	case string:
		return strings.ReplaceAll(strings.ReplaceAll(x, old, new), strings.ToUpper(old[:1])+old[1:], new)
	case map[string]any:
		for k, e := range x {
			x[k] = replaceStrings(e, old, new)
		}
	case []any:
		for i, e := range x {
			x[i] = replaceStrings(e, old, new)
		}
	}
	return v
}

// reportBody is the report's own markup, without the site's header and footer.
func reportBody(t *testing.T, page string) string {
	t.Helper()
	start, end := strings.Index(page, `<div class="report">`), strings.Index(page, "<footer")
	if start < 0 || end < start {
		t.Fatal("no report body in the page")
	}
	return page[start:end]
}

func TestJourneysTemplateIsGeneric(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	// Rename the tool everywhere in the data. Any "dbt" left on the page was
	// written into the template, and the template must say nothing report-specific.
	dir := mutatedJourneys(t, func(v map[string]any) { replaceStrings(v, "dbt", "acme") })
	// The report id is renamed too, so the page lives at journeys/acme-postgres/.
	body := reportBody(t, read(t, filepath.Join(buildJourneys(t, dir), "journeys", "acme-postgres", "index.html")))
	if i := strings.Index(strings.ToLower(body), "dbt"); i >= 0 {
		t.Errorf("the template hard-codes report-specific text: ...%s...", body[max(0, i-60):min(len(body), i+40)])
	}
}

func TestJourneysExternalLinksOpenInANewTab(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	body := reportBody(t, read(t, filepath.Join(buildJourneys(t, journeysGolden), journeysReportPage)))
	links := regexp.MustCompile(`<a href="https?://[^"]*"[^>]*>`).FindAllString(body, -1)
	if len(links) == 0 {
		t.Fatal("no external links in the report")
	}
	for _, a := range links {
		if !strings.Contains(a, `target="_blank"`) || !strings.Contains(a, `rel="noopener"`) {
			t.Errorf("an external link does not open in a new tab: %s", a)
		}
	}
}

func TestJourneysShowTheGeneratedOutputComparison(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	page := read(t, filepath.Join(buildJourneys(t, journeysGolden), journeysReportPage))
	for _, want := range []string{
		`<span class="cell-head">control</span><span class="cell-sub">` + "4\u00a0models</span>", // the answer key's own cell
		`<span class="cell-head">same output</span>`,                                             // a subject whose tables match
		"Outputs compared with Local PostgreSQL: 4 models.",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("the output comparison is missing %q", want)
		}
	}
}

func TestJourneysDescriptionIsTheReportsGeneratedLead(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	b, _ := os.ReadFile(filepath.Join(journeysGolden, "dbt-postgres", "page.json"))
	var v map[string]any
	json.Unmarshal(b, &v)
	page := read(t, filepath.Join(buildJourneys(t, journeysGolden), journeysReportPage))
	if want := `<meta name="description" content="` + html.EscapeString(v["lead"].(string)) + `">`; !strings.Contains(page, want) {
		t.Errorf("the page description is not the report's lead; want %s", want)
	}
}

func TestReportsPageListsEveryPublishedJourneysReport(t *testing.T) {
	temper.Covers(t, "site.reports")
	b, _ := os.ReadFile(filepath.Join(journeysGolden, "dbt-postgres", "page.json"))
	var v map[string]any
	json.Unmarshal(b, &v)
	card := v["card"].(map[string]any)
	page := read(t, filepath.Join(buildJourneys(t, journeysGolden), "reports", "index.html"))
	for _, want := range []string{
		html.EscapeString(card["type"].(string)),
		html.EscapeString(card["title"].(string)),
		html.EscapeString(card["summary"].(string)),
		`href="../journeys/dbt-postgres/"`,
	} {
		if !strings.Contains(page, want) {
			t.Errorf("the Reports page is missing %q", want)
		}
	}
}

func TestJourneysFlagTypeDifferencesApartFromDifferentOutput(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	dir := mutatedJourneys(t, func(v map[string]any) {
		for _, r := range v["rows"].([]any) {
			for _, c := range r.(map[string]any)["cells"].([]any) {
				cell := c.(map[string]any)
				if cell["journey"] == "first-project" && cell["subject"] == "pg_clickhouse" {
					cell["label"], cell["headline"], cell["sub"], cell["tone"] = "completed · same values · types differ (1 of 4)", "same values", "types differ · 1 of 4", "flag"
				}
			}
		}
	})
	body := reportBody(t, read(t, filepath.Join(buildJourneys(t, dir), journeysReportPage)))
	for _, want := range []string{`class="cell flag"`, `<span class="cell-sub">types differ · 1 of 4</span>`, "Same values, column types differ"} {
		if !strings.Contains(body, want) {
			t.Errorf("the report is missing %q", want)
		}
	}
}

func TestJourneysLegendKeepsEachSwatchWithItsWords(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	body := reportBody(t, read(t, filepath.Join(buildJourneys(t, journeysGolden), journeysReportPage)))
	// Each swatch and its words are one unit, so a line break never separates them.
	if n := strings.Count(body, `<span class="legend-item"><span class="swatch`); n != 6 {
		t.Errorf("want 6 legend items, each a swatch with its words; got %d", n)
	}
}

func TestJourneysSummaryIsSourceTargetJourneySynopsis(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	body := reportBody(t, read(t, filepath.Join(buildJourneys(t, journeysGolden), journeysReportPage)))
	for _, want := range []string{
		`<table class="journeys-summary">`,
		"<th>Source</th><th>Target</th><th>Journey</th><th>Synopsis</th><th>Issue</th>",
		"<td>Local PostgreSQL</td><td>YugabyteDB</td><td>Observability package</td><td>Stopped at dbt run in 4 of 5 runs, crash signals in 4 of 5 runs",
		"<td>Local PostgreSQL</td><td>pg_duckdb</td><td>Observability package</td><td>Output differs in 1 table: orders</td>",
	} {
		if !strings.Contains(body, want) {
			t.Errorf("the summary is missing %s", want)
		}
	}
	if strings.Contains(body, `class="journeys-notes"`) {
		t.Error("the long per-column notes are still on the page; the summary replaces them")
	}
}

func TestJourneysSummaryShowsErrorsIssuesAndDefinesCrashSignals(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	dir := mutatedJourneys(t, func(v map[string]any) {
		v["crash_note"] = "Crash signals are lines in dbt's output that say the database dropped the connection."
		for _, s := range v["synopsis"].([]any) {
			row := s.(map[string]any)
			if row["target"] == "YugabyteDB" {
				row["errors"] = []any{"Restart read required (5 of 5 runs)"}
				row["issue"], row["issue_label"] = "https://github.com/yugabyte/yugabyte-db/issues/27037", "yugabyte-db#27037"
			}
		}
	})
	body := reportBody(t, read(t, filepath.Join(buildJourneys(t, dir), journeysReportPage)))
	for _, want := range []string{
		"<th>Synopsis</th><th>Issue</th>",
		`<span class="synopsis-error">Restart read required (5 of 5 runs)</span>`,
		`<a href="https://github.com/yugabyte/yugabyte-db/issues/27037" target="_blank" rel="noopener">yugabyte-db#27037</a>`,
		`<p class="crash-note">Crash signals are lines in dbt&#39;s output`,
	} {
		if !strings.Contains(body, want) {
			t.Errorf("the summary is missing %s", want)
		}
	}
}

func TestJourneysWalkthroughNamesTheColumnsALimitedStepRunsOn(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	dir := mutatedJourneys(t, func(v map[string]any) {
		j := v["journeys"].([]any)[0].(map[string]any)
		j["steps"].([]any)[0].(map[string]any)["only"] = "Only on dbt v2 after dbt-autofix."
	})
	body := reportBody(t, read(t, filepath.Join(buildJourneys(t, dir), journeysReportPage)))
	if !strings.Contains(body, `<span class="only">Only on dbt v2 after dbt-autofix.</span>`) {
		t.Error("the walkthrough does not say which columns a limited step runs on")
	}
}

func TestJourneysNameTheVersionsTested(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	dir := mutatedJourneys(t, func(v map[string]any) {
		v["tested"] = []any{"Redshift · dbt v1 (1.12.8): Redshift 1.0.567997"}
	})
	body := reportBody(t, read(t, filepath.Join(buildJourneys(t, dir), journeysReportPage)))
	if !strings.Contains(body, `<p class="note tested">Tested on: Redshift · dbt v1 (1.12.8): Redshift 1.0.567997</p>`) {
		t.Error("the report does not name the server versions tested")
	}
}

func TestJourneysSiteComputesNothing(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	dir := mutatedJourneys(t, func(v map[string]any) { v["page_version"] = "journeys-2" })
	if _, err := loadJourneysReports(dir); err == nil || !strings.Contains(err.Error(), "page_version") {
		t.Fatalf("a page.json from another version was accepted: %v", err)
	}
}

func TestJourneysLeadWithTheGeneratedSummaryLines(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	dir := mutatedJourneys(t, func(v map[string]any) {
		v["summary"].(map[string]any)["lines"] = []any{"1 of 5 journeys stops on dbt v2: Elementary."}
	})
	body := reportBody(t, read(t, filepath.Join(buildJourneys(t, dir), journeysReportPage)))
	if !strings.Contains(body, `<ul class="journeys-key"><li>1 of 5 journeys stops on dbt v2: Elementary.</li></ul>`) {
		t.Error("the report does not lead with its summary lines")
	}
}

func TestJourneysColumnSaysWhatItIsExpectedToDo(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	dir := mutatedJourneys(t, func(v map[string]any) {
		v["subjects"].([]any)[1].(map[string]any)["note"] = "expected to stop"
	})
	body := reportBody(t, read(t, filepath.Join(buildJourneys(t, dir), journeysReportPage)))
	if !strings.Contains(body, `<span class="col-note">expected to stop</span></th>`) {
		t.Error("the column header does not say what the column is expected to do")
	}
	if !strings.Contains(body, `<span class="swatch expected"></span>Stopped, as the column expects`) {
		t.Error("the legend does not explain the expected tone")
	}
}

func TestJourneysIssueColumnOnlyWhenARowLinksOne(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	dir := mutatedJourneys(t, func(v map[string]any) {
		v["synopsis_has_issues"] = false
		for _, s := range v["synopsis"].([]any) {
			s.(map[string]any)["issue"] = nil
		}
	})
	body := reportBody(t, read(t, filepath.Join(buildJourneys(t, dir), journeysReportPage)))
	if strings.Contains(body, "<th>Issue</th>") {
		t.Error("an empty Issue column is still shown")
	}
	if !strings.Contains(body, "<th>Synopsis</th></tr>") {
		t.Error("the summary table lost its Synopsis column")
	}
}

func TestIntegrationsLinkSeveralDbtReportsOnce(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	page := read(t, filepath.Join(build(t, false), "integrations", "index.html"))
	want := `<a href="https://www.getdbt.com/">dbt</a>: <a href="../reports/">our reports</a></li>`
	if !strings.Contains(page, want) {
		t.Errorf("the dbt line does not link the reports once; want %s", want)
	}
}
