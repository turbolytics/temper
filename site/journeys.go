package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// journeysPageVersion is the journeys page.json format this site renders.
const journeysPageVersion = "journeys-1"

// journeysPage is a published onboarding-journeys report's page.json, exactly
// as the results pipeline wrote it (oracle page). The site renders it and
// computes nothing: every count, label and outcome was decided by the pipeline.
type journeysPage struct {
	PageVersion string     `json:"page_version"`
	ReportID    string     `json:"report_id"`
	Title       string     `json:"title"`
	AnswerKey   string     `json:"answer_key"`
	Method      string     `json:"method"`
	Review      string     `json:"review"`
	Subjects    []jSubject `json:"subjects"`
	Journeys    []jJourney `json:"journeys"`
	Matrix      []jCell    `json:"matrix"`
	Findings    []jFinding `json:"findings"`
	Summary     struct {
		JourneysTotal int `json:"journeys_total"`
		BySubject     map[string]struct {
			Broke int `json:"broke"`
		} `json:"by_subject"`
	} `json:"summary"`
}

type jSubject struct {
	ID    string `json:"id"`
	Label string `json:"label"`
}

type jStep struct {
	Quote     string   `json:"quote"`
	Source    string   `json:"source"`
	Read      string   `json:"read"`
	Cmd       string   `json:"cmd"`
	AnswerKey []string `json:"answer_key"`
}

type jPhase struct {
	ID    string  `json:"id"`
	Steps []jStep `json:"steps"`
}

type jJourney struct {
	ID      string   `json:"id"`
	Name    string   `json:"name"`
	Source  string   `json:"source"`
	Invalid bool     `json:"invalid"`
	Phases  []jPhase `json:"phases"`
}

type jRun struct {
	Ending       string         `json:"ending"`
	CrashCount   int            `json:"crash_count"`
	StepOutcomes []string       `json:"step_outcomes"`
	Evidence     map[string]any `json:"evidence"`
}

type jCell struct {
	Journey      string         `json:"journey"`
	Subject      string         `json:"subject"`
	Aggregate    string         `json:"aggregate"`
	Distribution map[string]int `json:"distribution"`
	TotalRuns    int            `json:"total_runs"`
	CrashCounts  []int          `json:"crash_counts"`
	ExemptReason string         `json:"exempt_reason"`
	Runs         []jRun         `json:"runs"`
}

type jFinding struct {
	Journey     string `json:"journey"`
	Subject     string `json:"subject"`
	Issue       string `json:"issue"`
	Note        string `json:"note"`
	Aggregate   string `json:"aggregate"`
	CrashCounts []int  `json:"crash_counts"`
}

// Label is the cell's text, decided by the pipeline's data, not by the site.
func (c jCell) Label() string {
	if c.ExemptReason != "" {
		return "not run"
	}
	switch c.Aggregate {
	case "passed":
		return "completed"
	case "wrong result":
		return fmt.Sprintf("wrong result %d/%d", c.Distribution["wrong result"], c.TotalRuns)
	case "stopped":
		return fmt.Sprintf("stopped %d/%d", c.Distribution["stopped"], c.TotalRuns)
	}
	return ""
}

// Tone drives the cell's colour class.
func (c jCell) Tone() string {
	if c.ExemptReason != "" {
		return "exempt"
	}
	switch c.Aggregate {
	case "passed":
		return "pass"
	case "wrong result":
		return "warn"
	case "stopped":
		return "fail"
	}
	return ""
}

// jRow is one matrix row: a journey and its cell per subject, in subject order.
type jRow struct {
	Journey jJourney
	Cells   []jCell
}

// Rows pairs each journey with its cells in the report's subject order, so the
// template renders the matrix without composite-key lookups.
func (p journeysPage) Rows() []jRow {
	by := map[string]jCell{}
	for _, c := range p.Matrix {
		by[c.Journey+"\x00"+c.Subject] = c
	}
	var rows []jRow
	for _, j := range p.Journeys {
		row := jRow{Journey: j}
		for _, s := range p.Subjects {
			row.Cells = append(row.Cells, by[j.ID+"\x00"+s.ID])
		}
		rows = append(rows, row)
	}
	return rows
}

// loadJourneysReports reads every published report's page.json under dir, one
// subdirectory per report, in name order.
func loadJourneysReports(dir string) ([]journeysPage, error) {
	entries, err := os.ReadDir(dir)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var out []journeysPage
	seen := map[string]bool{}
	for _, e := range entries {
		if !e.IsDir() || strings.HasPrefix(e.Name(), ".") {
			continue
		}
		path := filepath.Join(dir, e.Name(), "page.json")
		b, err := os.ReadFile(path)
		if errors.Is(err, os.ErrNotExist) {
			continue
		}
		if err != nil {
			return nil, err
		}
		var p journeysPage
		if err := json.Unmarshal(b, &p); err != nil {
			return nil, fmt.Errorf("%s: %w", path, err)
		}
		if p.PageVersion != journeysPageVersion {
			return nil, fmt.Errorf("%s has page_version %q, and this site renders %q: rewrite it with oracle page", path, p.PageVersion, journeysPageVersion)
		}
		if seen[p.ReportID] {
			return nil, fmt.Errorf("two reports both call themselves %q", p.ReportID)
		}
		seen[p.ReportID] = true
		out = append(out, p)
	}
	return out, nil
}
