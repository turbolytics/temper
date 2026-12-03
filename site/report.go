package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// pageVersion is the page.json format this site renders.
const pageVersion = 2

// pageData is a published compatibility report's page.json, exactly as the
// results pipeline wrote it (oracle page). The site renders it and computes
// nothing: every count, label, order and filter was decided by the pipeline.
type pageData struct {
	PageVersion     int    `json:"page_version"`
	Subject         string `json:"subject"`
	Name            string `json:"name"`
	Version         string `json:"version"`
	Slug            string `json:"slug"` // the page lives at compatibility/postgres-17/<Slug>/
	ReportID        string `json:"report_id"`
	Tested          string `json:"tested"`
	PostgresVersion string `json:"postgres_version"`
	Method          struct {
		Version string `json:"version"`
		Date    string `json:"date"`
	} `json:"method"`
	Header struct {
		Score          float64 `json:"score"`
		Coverage       float64 `json:"coverage"`
		TestedFeatures int     `json:"tested_features"`
		Claimed        int     `json:"claimed"`
		Crashes        int     `json:"crashes"`
		Silent         int     `json:"silent"`
		Withheld       int     `json:"withheld"`
	} `json:"header"`
	HeldUp string `json:"held_up"`
	Apps   []struct {
		Name  string  `json:"name"`
		Share float64 `json:"share"`
	} `json:"apps"`
	Columns []struct {
		ID   string `json:"id"`
		Name string `json:"name"`
	} `json:"columns"`
	// ScopeSteps, Surface and Buckets are the data page's three charts. The
	// pipeline computes every count and every bar's share.
	ScopeSteps []struct {
		N      int    `json:"n"`
		Title  string `json:"title"`
		Detail string `json:"detail"`
	} `json:"scope_steps"`
	Surface []struct {
		Label       string  `json:"label"`
		Match       int     `json:"match"`
		Differ      int     `json:"differ"`
		Issues      int     `json:"issues"`
		MatchShare  float64 `json:"match_share"`
		DifferShare float64 `json:"differ_share"`
	} `json:"surface"`
	Buckets []struct {
		Label   string  `json:"label"`
		Meaning string  `json:"meaning"`
		Tone    string  `json:"tone"`
		Issues  int     `json:"issues"`
		Share   float64 `json:"share"`
		Seen    []struct {
			Name   string `json:"name"`
			Issues int    `json:"issues"`
		} `json:"seen"`
		// Example is one finding of this kind, picked by the pipeline; nil when none is confirmed.
		Example *struct {
			Anchor        string `json:"anchor"`
			What          string `json:"what"`
			SQL           string `json:"sql"`
			PostgresShort string `json:"postgres_short"`
			ProductShort  string `json:"product_short"`
		} `json:"example"`
	} `json:"buckets"`
	Risks []riskRow `json:"risks"`
	// Causes and Tracker count the confirmed issues: by where they come from,
	// and by whether the product's issue tracker has them. An older snapshot
	// has neither, and the page hides the panel.
	Causes *struct {
		Own        int    `json:"own"`
		Inherited  int    `json:"inherited"`
		Expected   int    `json:"expected"`
		Documented int    `json:"documented"`
		Base       string `json:"base"`
	} `json:"causes"`
	Tracker *struct {
		Tracked      int `json:"tracked"`
		Untracked    int `json:"untracked"`
		OwnTracked   int `json:"own_tracked"`
		OwnUntracked int `json:"own_untracked"`
	} `json:"tracker"`
	Confirmed      int         `json:"confirmed"`
	MostlyTypeNote bool        `json:"mostly_type_note"`
	Biggest        []pageIssue `json:"biggest"`
	Types          []struct {
		Label    string `json:"label"`
		Meaning  string `json:"meaning"`
		Severity string `json:"severity"`
	} `json:"types"`
	Summary  pageSummary `json:"summary"`
	Findings []struct {
		Key    string      `json:"key"`
		Label  string      `json:"label"`
		Issues []pageIssue `json:"issues"`
	} `json:"findings"`
	Intermittent []pageIssue `json:"intermittent"`
	Unverified   []pageIssue `json:"unverified"`
	Documented   []pageIssue `json:"documented"`
	Inherited    []pageIssue `json:"inherited"`
	NotCounted   []struct {
		Label string `json:"label"`
		N     int    `json:"n"`
	} `json:"not_counted"`
	Scope []struct {
		Members string `json:"members"`
		Why     string `json:"why"`
		Cite    string `json:"cite"`
	} `json:"scope"`
	Pins []struct {
		Name  string `json:"name"`
		Image string `json:"image"`
	} `json:"pins"`
	Review struct {
		Shared     string `json:"shared"`
		Where      string `json:"where"`
		WhereLabel string `json:"where_label"`
		Until      string `json:"until"` // corrections welcome through this date; empty for no deadline
		Corrected  bool   `json:"corrected"`
	} `json:"review"`
	Discussion string `json:"discussion"`
	Card       struct {
		Type    string `json:"type"`
		Title   string `json:"title"`
		Summary string `json:"summary"`
	} `json:"card"`

	dir string // the snapshot folder, for copying its downloads
}

// riskRow is one customer outcome across the columns.
type riskRow struct {
	Key        string     `json:"key"`
	Label      string     `json:"label"`
	Meaning    string     `json:"meaning"`
	Issues     int        `json:"issues"`
	Statements int        `json:"statements"`
	Cells      []riskCell `json:"cells"`  // in column order
	Shares     []*float64 `json:"shares"` // in test-application order; nil without a statement count
}

type riskCell struct {
	Issues     int  `json:"issues"`
	Statements int  `json:"statements"`
	MostlyType bool `json:"mostly_type"`
	Parts      []struct {
		Label      string `json:"label"`
		Statements int    `json:"statements"`
	} `json:"parts"`
	Largest []struct {
		Label      string `json:"label"`
		Statements int    `json:"statements"`
	} `json:"largest"`
}

type pageSummary struct {
	Lost        float64 `json:"lost"`
	LostByGroup []struct {
		Group string  `json:"group"`
		Lost  float64 `json:"lost"`
	} `json:"lost_by_group"`
	TopFailing []struct {
		Feature string  `json:"feature"`
		Lost    float64 `json:"lost"`
		Reason  string  `json:"reason"`
	} `json:"top_failing"`
	Unscored struct {
		Buckets    int `json:"buckets"`
		Statements int `json:"statements"`
		Largest    []struct {
			Feature      string `json:"feature"`
			OutcomeLabel string `json:"outcome_label"`
			Statements   int    `json:"statements"`
		} `json:"largest"`
	} `json:"unscored"`
}

// pageIssue is one finding group as the page shows it.
type pageIssue struct {
	Anchor          string   `json:"anchor"`
	Rank            int      `json:"rank"`
	TypeLabel       string   `json:"type_label"`
	OutcomeLabel    string   `json:"outcome_label"`
	Feature         string   `json:"feature"`
	FeatureName     string   `json:"feature_name"`
	Kind            string   `json:"kind"`
	What            string   `json:"what"`
	PostgresShort   string   `json:"postgres_short"`
	ProductShort    string   `json:"product_short"`
	Statements      int      `json:"statements"`
	SuiteStatements int      `json:"suite_statements"`
	Columns         []string `json:"columns"`
	SQL             string   `json:"sql"`
	Postgres        string   `json:"postgres"`
	Product         string   `json:"product"`
	Confirmation    string   `json:"confirmation"`
	Repro           string   `json:"repro"`
	Issue           string   `json:"issue"`
	Inherited       string   `json:"inherited"`
	InheritedFrom   string   `json:"inherited_from"` // "PostgreSQL 15.12": oracle inherit found the base release fails the same way
	Impact          string   `json:"impact"`
}

// loadReports reads every snapshot's page.json under dir/postgres-17, in
// name order.
func loadReports(dir string) ([]pageData, error) {
	entries, err := os.ReadDir(filepath.Join(dir, "postgres-17"))
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var out []pageData
	seen := map[string]string{}
	for _, e := range entries {
		// A dot or .old folder is a snapshot the pipeline was replacing when it stopped.
		if !e.IsDir() || strings.HasPrefix(e.Name(), ".") || strings.HasSuffix(e.Name(), ".old") {
			continue
		}
		snap := filepath.Join(dir, "postgres-17", e.Name())
		path := filepath.Join(snap, "page.json")
		b, err := os.ReadFile(path)
		if err != nil {
			return nil, err
		}
		var p pageData
		if err := json.Unmarshal(b, &p); err != nil {
			return nil, fmt.Errorf("%s: %w", path, err)
		}
		if p.PageVersion != pageVersion {
			return nil, fmt.Errorf("%s has page_version %d, and this site renders %d: rewrite it with oracle page", path, p.PageVersion, pageVersion)
		}
		if prev, ok := seen[p.Slug]; ok {
			return nil, fmt.Errorf("%s and %s would both be the page %s", prev, e.Name(), p.Slug)
		}
		seen[p.Slug] = e.Name()
		p.dir = snap
		out = append(out, p)
	}
	return out, nil
}
