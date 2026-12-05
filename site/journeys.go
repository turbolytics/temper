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
	PageVersion    string `json:"page_version"`
	ReportID       string `json:"report_id"`
	Title          string `json:"title"`
	AnswerKey      string `json:"answer_key"`
	AnswerKeyLabel string `json:"answer_key_label"`
	Method         string `json:"method"`
	Lead           string `json:"lead"` // generated from the results by oracle page
	// Card is the report's card on the Reports page, written by the pipeline.
	Card struct {
		Type    string `json:"type"`
		Title   string `json:"title"`
		Summary string `json:"summary"`
	} `json:"card"`
	Subjects []jSubject `json:"subjects"`
	Journeys []jJourney `json:"journeys"`
	Rows     []jRow     `json:"rows"`
	Findings []jFinding `json:"findings"`
	// Notes explain every cell that is not a plain pass (where it stopped,
	// which models differ and why, an exemption's reason), as visible text.
	Notes []string `json:"notes"`
	// Synopsis is the high-level summary: source, target, journey and one line.
	Synopsis []jSynopsis `json:"synopsis"`
	// SynopsisHasIssues: the Issue column shows only when a row links one.
	SynopsisHasIssues bool `json:"synopsis_has_issues"`
	// CrashNote defines "crash signals"; the pipeline writes it only when a cell has them.
	CrashNote string `json:"crash_note"`
	// Tested names each column's server version, as the server reported it.
	Tested  []string `json:"tested"`
	Summary struct {
		// Lines are the summary sentences, in the report's subject order.
		Lines []string `json:"lines"`
	} `json:"summary"`
}

// jRow is one matrix row as the pipeline wrote it: a journey and its cell per
// subject, already in the report's subject order.
type jRow struct {
	ID      string  `json:"id"`
	Name    string  `json:"name"`
	Invalid bool    `json:"invalid"`
	Cells   []jCell `json:"cells"`
}

type jSynopsis struct {
	Source  string `json:"source"`
	Target  string `json:"target"`
	Journey string `json:"journey"`
	Text    string `json:"text"`
	// Errors are the stop errors dbt printed, each with its run count.
	Errors     []string `json:"errors"`
	Issue      string   `json:"issue"`       // review.yml's issue for this cell, if any
	IssueLabel string   `json:"issue_label"` // e.g. "yugabyte-db#27037"
}

type jSubject struct {
	ID    string `json:"id"`
	Label string `json:"label"`
	Note  string `json:"note"` // e.g. "expected to stop", from the subject's declared expectation
}

type jStep struct {
	Phase     string   `json:"phase"`
	Cmd       string   `json:"cmd"`
	Does      string   `json:"does"`     // what the step does, in plain words
	Compared  string   `json:"compared"` // "Compared with <answer key>: <tables>.", from answer_key
	Quote     string   `json:"quote"`
	Source    string   `json:"source"`
	Read      string   `json:"read"`
	AnswerKey []string `json:"answer_key"`
	Only      string   `json:"only"` // "Only on <columns>." for a step limited to some subjects
}

type jPhase struct {
	ID    string  `json:"id"`
	Steps []jStep `json:"steps"`
}

type jJourney struct {
	ID      string   `json:"id"`
	Name    string   `json:"name"`
	Why     string   `json:"why"`     // why this journey matters to a new user
	Outputs string   `json:"outputs"` // generated: models compared with the answer key, and any excluded
	Source  string   `json:"source"`
	Invalid bool     `json:"invalid"`
	Phases  []jPhase `json:"phases"`
	Steps   []jStep  `json:"steps"` // every step in order: the walkthrough table
}

type jRun struct {
	Ending       string         `json:"ending"`
	CrashCount   int            `json:"crash_count"`
	StepOutcomes []string       `json:"step_outcomes"`
	Evidence     map[string]any `json:"evidence"`
}

type jCell struct {
	Journey      string `json:"journey"`
	Subject      string `json:"subject"`
	Label        string `json:"label"`    // the full sentence, e.g. "stopped 4/5"
	Headline     string `json:"headline"` // the cell's face: a short headline...
	Sub          string `json:"sub"`      // ...over one short line
	Tone         string `json:"tone"`     // pass, warn, fail or exempt: the colour class
	ExemptReason string `json:"exempt_reason"`
	Detail       string `json:"detail"` // why the cell reads as it does; also listed in Notes
	Runs         []jRun `json:"runs"`
}

// jFinding is a break mapped to an issue. Every field but Issue is generated
// from the results; review.yml contributes only the mapping.
type jFinding struct {
	Journey      string `json:"journey"`
	Subject      string `json:"subject"`
	JourneyName  string `json:"journey_name"`
	SubjectLabel string `json:"subject_label"`
	Issue        string `json:"issue"`
	Label        string `json:"label"`      // e.g. "stopped 5/5"
	StoppedAt    string `json:"stopped_at"` // the command where most stopped runs stopped
	CrashCounts  []int  `json:"crash_counts"`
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
