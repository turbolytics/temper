package main

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

// review is a compatibility report's review.yml: written by hand, it picks,
// links and describes buckets, and it can't set a number. A published
// snapshot's review.yml holds WithheldCount in place of Withheld.
type review struct {
	Name          string                `yaml:"name"`
	Version       string                `yaml:"version"`
	ReportID      string                `yaml:"report_id"`
	Status        string                `yaml:"status"`
	Tested        string                `yaml:"tested"`
	Teaser        []string              `yaml:"teaser,omitempty"`
	Buckets       map[string]bucketNote `yaml:"buckets,omitempty"`
	Corrections   []string              `yaml:"corrections,omitempty"`
	HeldUp        string                `yaml:"held_up,omitempty"`
	Withheld      map[string]string     `yaml:"withheld,omitempty"`
	WithheldCount int                   `yaml:"withheld_count,omitempty"`
	Inherited     map[string]string     `yaml:"inherited,omitempty"`
	Review        reviewNote            `yaml:"review"`
	Discussion    string                `yaml:"discussion,omitempty"`
}

// bucketNote is review.yml's link and impact text for one bucket.
type bucketNote struct {
	Issue  string `yaml:"issue,omitempty"`
	Impact string `yaml:"impact,omitempty"`
}

// reviewNote says when and where the report was shared with the maintainers.
type reviewNote struct {
	Shared string `yaml:"shared"`
	Where  string `yaml:"where"`
}

// pubReport is one published compatibility report, ready for its page.
type pubReport struct {
	Subject, Name, Version, ReportID, Tested   string
	Slug                                       string // the page lives at compatibility/postgres-17/<Slug>/
	PostgresVersion, MethodVersion, MethodDate string
	Score, Coverage                            float64
	TestedFeatures, Claimed                    int
	Crashes, Silent                            int // confirmed crash and silent wrong-answer findings
	HeldUp                                     string
	Apps                                       []pubApp
	Confirmed, Intermittent                    []finding // rank order
	NotReproduced                              int
	Documented, Inherited                      []finding // every documented or inherited bucket, rank order
	NotCounted                                 []reportCount
	WithheldCount                              int
	Scope                                      []scopeItem
	Pins                                       []pubPin
	Shared, Where, Discussion                  string
	Corrected                                  bool // review.yml lists corrections from the maintainers
	all                                        []finding
	buckets                                    []byte // the snapshot's buckets.json, copied beside the page
}

// Cards are the confirmed findings shown in full; Rest go in a table.
func (r pubReport) Cards() []finding { return r.Confirmed[:min(len(r.Confirmed), cardCount)] }
func (r pubReport) Rest() []finding  { return r.Confirmed[min(len(r.Confirmed), cardCount):] }

const cardCount = 25

type pubApp struct {
	Name  string
	Share float64
}

type reportCount struct {
	Label string
	N     int
}

type scopeItem struct{ Members, Why, Cite string }

type pubPin struct{ Name, Image string }

// finding is one bucket as the page shows it.
type finding struct {
	Rank                        int
	ID, Type, Feature           string
	Statements, SuiteStatements int
	SQL, Postgres, Product      string
	Confirmed, Runs             int
	Documented                  bool
	Issue, Inherited            string
	Repro                       string
	ProductName                 string // the product, for "<product>: <its answer>"
}

var typeLabels = map[string]string{"crash": "Crash", "silent": "Silent wrong answer", "wrong_error": "Wrong error",
	"type": "Different type", "refused": "Refused"}

var outcomeLabels = map[string]string{"crash": "Outage", "silent": "Wrong or lost data", "wrong_error": "App error",
	"type": "App error", "refused": "Migration blocker"}

func (f finding) TypeLabel() string    { return typeLabels[f.Type] }
func (f finding) OutcomeLabel() string { return outcomeLabels[f.Type] }

// confirmRuns is how many rounds on fresh servers a confirmation takes.
const confirmRuns = 10

// ConfirmLabel says how often the finding reproduced on fresh servers.
func (f finding) ConfirmLabel() string {
	switch {
	case f.Runs == 0:
		return "Not yet confirmed"
	case f.Runs < confirmRuns:
		return fmt.Sprintf("Not yet confirmed (%d/%d so far)", f.Confirmed, f.Runs)
	case f.Confirmed == f.Runs:
		return fmt.Sprintf("Confirmed %d/%d", f.Confirmed, f.Runs)
	case f.Confirmed == 0:
		return "Didn't reproduce alone"
	}
	return fmt.Sprintf("Intermittent, %d/%d", f.Confirmed, f.Runs)
}

// safeSegment is what a report's name and version may hold: each becomes
// part of its page's path.
var safeSegment = regexp.MustCompile(`^[A-Za-z0-9._-]+$`)

// loadReports reads every snapshot under dir/postgres-17, in name order.
func loadReports(dir string) ([]pubReport, error) {
	entries, err := os.ReadDir(filepath.Join(dir, "postgres-17"))
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var out []pubReport
	seen := map[string]string{}
	for _, e := range entries {
		// A .old folder is a snapshot publish was replacing when it stopped.
		if !e.IsDir() || strings.HasPrefix(e.Name(), ".") || strings.HasSuffix(e.Name(), ".old") {
			continue
		}
		r, err := loadReportSnapshot(filepath.Join(dir, "postgres-17", e.Name()))
		if err != nil {
			return nil, err
		}
		if !safeSegment.MatchString(r.Name) || !safeSegment.MatchString(r.Version) {
			return nil, fmt.Errorf("%s: name %q and version %q must be letters, digits, dots, dashes or underscores: they name the page", e.Name(), r.Name, r.Version)
		}
		if prev, ok := seen[r.Slug]; ok {
			return nil, fmt.Errorf("%s and %s would both be the page %s", prev, e.Name(), r.Slug)
		}
		seen[r.Slug] = e.Name()
		out = append(out, r)
	}
	return out, nil
}

// loadReportSnapshot reads one published snapshot.
func loadReportSnapshot(dir string) (pubReport, error) {
	var rv review
	if err := readYAML(filepath.Join(dir, "review.yml"), &rv); err != nil {
		return pubReport{}, err
	}
	if rv.Status != "published" || len(rv.Withheld) > 0 {
		return pubReport{}, fmt.Errorf("%s isn't a published snapshot: write it with -publish-report", dir)
	}
	var rep struct {
		Subject string `json:"subject"`
		Method  struct{ Version, Date string }
		PG      string  `json:"postgres_version"`
		Score   float64 `json:"score"`
		Cov     struct {
			Tested, Claimed int
			Weighted        float64
		} `json:"coverage"`
		Counts map[string]int `json:"counts"`
		Apps   []struct {
			Name  string
			Share float64
		} `json:"apps"`
		Scope []scopeItem `json:"scope"`
		Pins  []pubPin    `json:"pins"`
	}
	if err := readJSON(filepath.Join(dir, "report.json"), &rep); err != nil {
		return pubReport{}, err
	}
	raw, err := os.ReadFile(filepath.Join(dir, "buckets.json"))
	if err != nil {
		return pubReport{}, err
	}
	var bf struct {
		Buckets []struct {
			ID, Type, Feature string
			Rank, Members     int
			AppMembers        int `json:"app_members"`
			Documented        bool
			Representative    struct{ SQL, Postgres, Product string }
		}
	}
	if err := json.Unmarshal(raw, &bf); err != nil {
		return pubReport{}, err
	}
	conf := map[string]struct{ Confirmed, Runs int }{}
	if err := readJSON(filepath.Join(dir, "confirm.json"), &conf); err != nil && !errors.Is(err, os.ErrNotExist) {
		return pubReport{}, err
	}
	r := pubReport{
		Subject: rep.Subject, Name: rv.Name, Version: rv.Version, ReportID: rv.ReportID, Tested: rv.Tested,
		Slug: rv.Name + "-" + rv.Version, PostgresVersion: rep.PG, MethodVersion: rep.Method.Version, MethodDate: rep.Method.Date,
		Score: rep.Score, Coverage: rep.Cov.Weighted, TestedFeatures: rep.Cov.Tested, Claimed: rep.Cov.Claimed,
		HeldUp: rv.HeldUp, WithheldCount: rv.WithheldCount, Scope: rep.Scope, Pins: rep.Pins,
		Shared: rv.Review.Shared, Where: rv.Review.Where, Discussion: rv.Discussion, Corrected: len(rv.Corrections) > 0,
		buckets: raw,
	}
	for _, a := range rep.Apps {
		r.Apps = append(r.Apps, pubApp{a.Name, a.Share})
	}
	for _, b := range bf.Buckets {
		c := conf[b.ID]
		f := finding{Rank: b.Rank, ID: b.ID, Type: b.Type, Feature: b.Feature, Statements: b.Members, SuiteStatements: b.AppMembers,
			SQL: b.Representative.SQL, Postgres: b.Representative.Postgres, Product: b.Representative.Product,
			Confirmed: c.Confirmed, Runs: c.Runs, Documented: b.Documented,
			Issue: rv.Buckets[b.ID].Issue, Inherited: rv.Inherited[b.ID],
			Repro: "oracle confirm " + rep.Subject + " --bucket " + b.ID, ProductName: rv.Name}
		r.all = append(r.all, f)
		switch {
		case c.Runs < confirmRuns: // not confirmed yet: on no list, in the download only
		case c.Confirmed == c.Runs:
			r.Confirmed = append(r.Confirmed, f)
			if f.Type == "crash" {
				r.Crashes++
			}
			if f.Type == "silent" {
				r.Silent++
			}
		case c.Confirmed > 0:
			r.Intermittent = append(r.Intermittent, f)
		default:
			r.NotReproduced++
		}
		if f.Documented {
			r.Documented = append(r.Documented, f)
		}
		if f.Inherited != "" {
			r.Inherited = append(r.Inherited, f)
		}
	}
	for _, xs := range [][]finding{r.all, r.Confirmed, r.Intermittent, r.Documented, r.Inherited} {
		sort.SliceStable(xs, func(i, j int) bool { return xs[i].Rank < xs[j].Rank })
	}
	r.NotCounted = []reportCount{{"Knock-ons", rep.Counts["drift"]}, {"Noise", rep.Counts["noise"]}, {"Row order", rep.Counts["order"]},
		{"Not claimed", rep.Counts["postgres_executed"]}, {"Didn't reproduce alone", r.NotReproduced}}
	return r, nil
}

// findingsCSV lists every bucket the snapshot holds.
func (r pubReport) findingsCSV() ([]byte, error) {
	var b bytes.Buffer
	w := csv.NewWriter(&b)
	w.Write([]string{"rank", "id", "type", "outcome", "feature", "statements", "test_suite_statements", "confirmed", "issue", "inherited"})
	for _, f := range r.all {
		w.Write([]string{strconv.Itoa(f.Rank), f.ID, f.Type, f.OutcomeLabel(), f.Feature, strconv.Itoa(f.Statements),
			strconv.Itoa(f.SuiteStatements), f.ConfirmLabel(), f.Issue, f.Inherited})
	}
	w.Flush()
	return b.Bytes(), w.Error()
}
