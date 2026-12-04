package main

import (
	"encoding/json"
	"os"
	"path/filepath"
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
	if !strings.Contains(page, "stopped 4/5") {
		t.Errorf("the matrix does not show the YugabyteDB crash distribution:\n%s", page)
	}
	if !strings.Contains(page, "wrong result 5/5") && !strings.Contains(page, "wrong result") {
		t.Error("the matrix does not show the pg_duckdb wrong result")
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
					cell["label"], cell["tone"], cell["exempt_reason"] = "not run", "exempt", reason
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

func TestJourneysSummaryLinesComeFromThePipeline(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	page := read(t, filepath.Join(buildJourneys(t, journeysGolden), journeysReportPage))
	// Human labels, in the report's subject order, exactly as page.json writes them.
	for _, want := range []string{"1 of 2 journeys break on pg_duckdb.", "1 of 2 journeys break on YugabyteDB."} {
		if !strings.Contains(page, want) {
			t.Errorf("the summary line %q is missing", want)
		}
	}
	if strings.Index(page, "break on pg_duckdb") > strings.Index(page, "break on YugabyteDB") {
		t.Error("the summary lines are not in the report's subject order")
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

func TestJourneysSiteComputesNothing(t *testing.T) {
	temper.Covers(t, "site.journeys_published")
	dir := mutatedJourneys(t, func(v map[string]any) { v["page_version"] = "journeys-2" })
	if _, err := loadJourneysReports(dir); err == nil || !strings.Contains(err.Error(), "page_version") {
		t.Fatalf("a page.json from another version was accepted: %v", err)
	}
}
