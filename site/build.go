package main

import (
	"bytes"
	"crypto/sha256"
	"embed"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"html/template"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"

	"github.com/turbolytics/temper/findings"
)

//go:embed templates/*.html style.css posthog.js favicon.svg og.png
var assets embed.FS

// Options says where to read the repository and where to write the site.
type Options struct {
	Root      string // the repository root
	Out       string // the output directory
	Analytics bool   // write the PostHog snippet when a key is configured
	// Reports holds the published compatibility report snapshots, as
	// postgres-17/<subject>/. Empty means site/reports under Root.
	Reports string
	// Journeys holds the published onboarding-journeys reports, one
	// subdirectory per report. Empty means site/journeys under Root.
	Journeys string
}

// config is site/config.json. The PostHog project key is public by design.
type config struct {
	PostHogKey         string `json:"posthog_key"`
	PostHogHost        string `json:"posthog_host"`
	SiteURL            string `json:"site_url"`                 // where the site is served, ending in /
	GoogleVerification string `json:"google_site_verification"` // the Search Console HTML tag's code, or empty
}

// DefaultSiteURL is where GitHub Pages serves the site when the config does
// not say.
const DefaultSiteURL = "https://temper.turbolytics.io/"

// page is what every template sees.
type page struct {
	Title       string
	Description string // the line search results show under the title
	Canonical   string // this page's one absolute address
	SiteURL     string
	GoogleCode  string
	Base        string // the relative path back to the site root: "./" or "../"
	CSS         string // style.css with a content hash, so caches never serve a stale copy
	Snippet     template.HTML
	Home        home
	Projects    []project
	MatrixDoc   template.HTML
	Snippets    map[string]string // the tutorial's quotes from Temper's own files
	TestHTML    template.HTML     // the tutorial's test, with its temper calls highlighted
	CaseStudies []caseStudy
	Inventory   inventory // the compatibility pages' PostgreSQL inventory and pins
	// ReportRequest is the compatibility button's email: it asks for the
	// product, the Postgres version it targets and a reply address.
	ReportRequest  template.URL
	Reports        []pageData  // every published compatibility report, for the index
	CaseStudyCards []studyCard // the Findings page's case studies
	ReportCards    []studyCard // the Reports and home pages: every published report
	// JourneysReports are the published onboarding-journeys reports, for the
	// Integrations page.
	JourneysReports []journeysPage
	Report          pageData     // the report a compat-report.html page shows
	JourneysReport  journeysPage // the report a journeys-report.html page shows
}

// reportRequest is a mailto with its subject and body already filled in.
// Spaces are %20, never +, so every mail client shows them as spaces.
const reportRequest = "mailto:danny@turbolytics.io?subject=Compatibility%20report%20request" +
	"&body=Product%3A%20%0APostgres%20version%20you%20target%3A%20%0AEmail%3A%20%0A"

// caseStudy is an audit written up with the project's approval. Each one has
// its own template, case-<Slug>.html, and is linked from the Findings page,
// the home page and the project's findings.
type caseStudy struct {
	Slug    string // the page lives at case-studies/<Slug>/
	Repo    string // the findings.csv repo it belongs to
	Title   string
	Summary string // one or two sentences for the index and the home page
	Type    string // what kind of work it was, such as "Correctness check"
}

// studyCard is one card: a case study on the Findings page, or a published
// report on the Reports page.
type studyCard struct {
	Type, Title, Summary, Href, LinkText string
}

var caseStudies = []caseStudy{
	{
		Slug:    "feldera",
		Type:    "Correctness check",
		Repo:    "feldera/feldera",
		Title:   "Feldera's incremental views under an outside audit",
		Summary: "Feldera's incremental views matched a full recompute under churn, at 1, 4 and 8 workers, for all 29 SQL types. The audit found one bug, and the team fixed it in two days. A second report turned out to be designed behavior.",
	},
}

// home is the breadth of the findings. It counts other people's projects
// only, never ours.
type home struct {
	Issues, Projects, PRs, Reports      int
	Fixed                               int    // issue rows maintainers fixed
	Stars                               string // combined GitHub stars, formatted
	HasOurs                             bool   // the findings include a Turbolytics project
	IssueStatus, PRStatus, ReportStatus []count
	Featured                            []item // the findings the home page shows, in featured order
}

// featured lists the integration findings the home page leads its results
// with, by URL: where one data system meets another. The correctness audits
// stay on the Findings page. A URL that is not in findings.csv shows nothing.
var featured = []string{
	"https://github.com/ArroyoSystems/arroyo/issues/1229",
	"https://github.com/duckdb/duckdb/issues/29610",
	"https://github.com/ClickHouse/pg_clickhouse/issues/491",
}

type count struct {
	Status string
	N      int
}

type project struct {
	Repo      string
	Name      string // the part after the slash
	URL       string
	Anchor    string // the section id, such as threedotslabs-watermill
	Stars     string // formatted, such as 10.0k
	stars     int
	Language  string
	Ours      bool
	Items     []item
	CaseStudy string // the case study's path from the site root, or empty
}

type item struct {
	findings.Finding
	Label string // Issue, Fix PR, Test PR or Temper PR
	Ref   string // owner/name#N
	PH    string // the data-ph tag for the link
}

// Build writes index.html, findings/index.html, tutorial/index.html,
// style.css and favicon.svg into opts.Out.
func Build(opts Options) error {
	rows, err := findings.Load(filepath.Join(opts.Root, "findings", "findings.csv"))
	if err != nil {
		return err
	}
	projects, err := findings.LoadProjects(filepath.Join(opts.Root, "findings", "projects.csv"))
	if err != nil {
		return err
	}
	if err := findings.CheckProjects(rows, projects); err != nil {
		return err
	}
	grouped := group(rows, projects)
	matrix, err := os.ReadFile(filepath.Join(opts.Root, "MATRIX.md"))
	if err != nil {
		return err
	}
	cfg, err := readConfig(filepath.Join(opts.Root, "site", "config.json"))
	if err != nil {
		return err
	}
	snippet, err := posthogSnippet(cfg, opts.Analytics)
	if err != nil {
		return err
	}

	css, err := assets.ReadFile("style.css")
	if err != nil {
		return err
	}
	for i := range grouped {
		for _, c := range caseStudies {
			if strings.EqualFold(grouped[i].Repo, c.Repo) {
				grouped[i].CaseStudy = "case-studies/" + c.Slug + "/"
			}
		}
	}
	inv, err := loadInventory(opts.Root)
	if err != nil {
		return err
	}
	h := summarize(grouped)
	reportsDir := opts.Reports
	if reportsDir == "" {
		reportsDir = filepath.Join(opts.Root, "site", "reports")
	}
	reports, err := loadReports(reportsDir)
	if err != nil {
		return err
	}
	journeysDir := opts.Journeys
	if journeysDir == "" {
		journeysDir = filepath.Join(opts.Root, "site", "journeys")
	}
	journeysReports, err := loadJourneysReports(journeysDir)
	if err != nil {
		return err
	}
	base := page{Inventory: inv, CaseStudies: caseStudies, Snippet: snippet, Home: h, SiteURL: cfg.SiteURL, GoogleCode: cfg.GoogleVerification,
		CSS: "style.css?v=" + contentHash(css), ReportRequest: reportRequest, Reports: reports,
		CaseStudyCards: caseStudyCards(caseStudies), ReportCards: reportCards(reports, journeysReports),
		JourneysReports: journeysReports}
	out := []struct {
		path, tmpl, title, rel, url, description string
	}{
		{"index.html", "index.html", "Temper by Turbolytics", "./", "",
			"Integration monitoring for data systems. We watch every release of the tools your users connect and alert you with a reproduction when something breaks, before your users find it."},
		{"findings/index.html", "findings.html", "Findings · Temper by Turbolytics", "../", "findings/",
			fmt.Sprintf("Bugs Temper helped find in %d open-source projects with %s GitHub stars. Each finding links to the issue, the fix and a Temper matrix.", h.Projects, h.Stars)},
		{"tutorial/index.html", "tutorial.html", "Design with Temper · Temper by Turbolytics", "../", "tutorial/",
			"A seven-step tutorial that designs Temper itself with Temper: levels, features, invariants, complete lists of cases, tests and the matrix."},
		{"reports/index.html", "reports.html", "Reports · Temper by Turbolytics", "../", "reports/",
			"Published compatibility and onboarding journey reports. Each one tests a product the way its users would and shows every difference with a way to reproduce it."},
		{"how-it-works/index.html", "how-it-works.html", "How it works · Temper by Turbolytics", "../", "how-it-works/",
			"You pick the three integrations your users depend on most. We run them in Docker every day and on every release, and alert you with a reproduction when a result changes."},
		{"pricing/index.html", "pricing.html", "Pricing · Temper by Turbolytics", "../", "pricing/",
			"Integration monitoring for data systems: $2,500 a month for your project on 3 targets, current and previous release, 5 scenarios, checked daily."},
		{"integrations/index.html", "integrations.html", "Integrations · Temper by Turbolytics", "../", "integrations/",
			"The databases, web frameworks, data tools and libraries your product connects to, linked to our reports. Anything that runs in Docker can be picked."},
		{"contact/index.html", "contact.html", "Contact · Temper by Turbolytics", "../", "contact/",
			"Book a call or email Turbolytics about compatibility, correctness and onboarding journey tests for your data system."},
		{"compatibility/method/index.html", "compat-method.html", "Compatibility method · Temper by Turbolytics", "../../", "compatibility/method/",
			"How a compatibility matrix tests a Postgres-compatible claim: the PostgreSQL 17 inventory, the corpus, how answers are compared and what counts as a pass."},
		{"compatibility/postgres-17/index.html", "compat-postgres-17.html", "PostgreSQL 17 feature inventory · Temper by Turbolytics", "../../", "compatibility/postgres-17/",
			fmt.Sprintf("Every PostgreSQL 17 feature a compatibility matrix checks: %s commands, functions, operators, types, settings, error codes and catalogs, each linked to its source.", commas(inv.Total))},
	}
	for _, c := range caseStudies {
		out = append(out, struct{ path, tmpl, title, rel, url, description string }{
			"case-studies/" + c.Slug + "/index.html", "case-" + c.Slug + ".html", c.Title + " · Temper by Turbolytics",
			"../../", "case-studies/" + c.Slug + "/", c.Summary})
	}
	byPath := map[string]pageData{}
	for _, r := range reports {
		path := "compatibility/postgres-17/" + r.Slug + "/"
		byPath[path+"index.html"] = r
		out = append(out, struct{ path, tmpl, title, rel, url, description string }{
			path + "index.html", "compat-report.html",
			r.Name + " " + r.Version + " PostgreSQL 17 compatibility report · Temper by Turbolytics", "../../../", path,
			fmt.Sprintf("Every confirmed difference between %s %s and PostgreSQL %s, ranked by how much it affects users, with a command to reproduce each one.",
				r.Name, r.Version, r.PostgresVersion)})
		// The downloads are the pipeline's files, copied byte for byte.
		for _, name := range []string{"findings.csv", "buckets.json"} {
			data, err := os.ReadFile(filepath.Join(r.dir, name))
			if err != nil {
				return err
			}
			if err := os.MkdirAll(filepath.Join(opts.Out, path), 0o755); err != nil {
				return err
			}
			if err := os.WriteFile(filepath.Join(opts.Out, path, name), data, 0o644); err != nil {
				return err
			}
		}
	}
	byPathJ := map[string]journeysPage{}
	for _, r := range journeysReports {
		path := "journeys/" + r.ReportID + "/"
		byPathJ[path+"index.html"] = r
		out = append(out, struct{ path, tmpl, title, rel, url, description string }{
			path + "index.html", "journeys-report.html",
			r.Title + " · Temper by Turbolytics", "../../", path,
			r.Lead}) // the description is the report's own generated lead, never site copy
	}
	for _, o := range out {
		p := base
		p.Title, p.Base = o.title, o.rel
		p.Description, p.Canonical = o.description, cfg.SiteURL+o.url
		switch o.tmpl {
		case "findings.html":
			p.Projects = grouped
		case "compat-report.html":
			p.Report = byPath[o.path]
		case "journeys-report.html":
			p.JourneysReport = byPathJ[o.path]
		case "tutorial.html":
			doc, err := matrixDoc(matrix)
			if err != nil {
				return err
			}
			p.MatrixDoc = doc
			if p.Snippets, err = tutorialSnippets(opts.Root); err != nil {
				return err
			}
			p.TestHTML = highlightTemper(p.Snippets["test"])
		}
		t, err := template.New("base.html").Funcs(funcs).ParseFS(assets, "templates/base.html", "templates/"+o.tmpl)
		if err != nil {
			return err
		}
		var buf bytes.Buffer
		if err := t.ExecuteTemplate(&buf, "base", p); err != nil {
			return fmt.Errorf("%s: %w", o.path, err)
		}
		if err := write(filepath.Join(opts.Out, o.path), buf.Bytes()); err != nil {
			return err
		}
	}
	invJSON, err := inv.JSON()
	if err != nil {
		return err
	}
	if err := write(filepath.Join(opts.Out, "compatibility", "postgres-17", "inventory.json"), invJSON); err != nil {
		return err
	}
	for _, name := range []string{"style.css", "favicon.svg"} {
		data, err := assets.ReadFile(name)
		if err != nil {
			return err
		}
		if err := write(filepath.Join(opts.Out, name), data); err != nil {
			return err
		}
	}
	// The preview image is binary, so it is copied byte for byte.
	img, err := assets.ReadFile("og.png")
	if err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(opts.Out, "og.png"), img, 0o644); err != nil {
		return err
	}
	// The Case Studies index held the published reports, so its address
	// forwards to the Reports page.
	if err := write(filepath.Join(opts.Out, "case-studies", "index.html"), movedPage("../reports/", cfg.SiteURL+"reports/")); err != nil {
		return err
	}
	// The Compatibility page was folded into Reports.
	if err := write(filepath.Join(opts.Out, "compatibility", "index.html"), movedPage("../reports/", cfg.SiteURL+"reports/")); err != nil {
		return err
	}
	// The Capabilities page became How it works.
	if err := write(filepath.Join(opts.Out, "capabilities", "index.html"), movedPage("../how-it-works/", cfg.SiteURL+"how-it-works/")); err != nil {
		return err
	}
	var sm strings.Builder
	sm.WriteString(`<?xml version="1.0" encoding="UTF-8"?>` + "\n")
	sm.WriteString(`<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">` + "\n")
	for _, o := range out {
		sm.WriteString("  <url><loc>" + cfg.SiteURL + o.url + "</loc></url>\n")
	}
	sm.WriteString("</urlset>\n")
	return write(filepath.Join(opts.Out, "sitemap.xml"), []byte(sm.String()))
}

func readConfig(path string) (config, error) {
	var cfg config
	data, err := os.ReadFile(path)
	if err != nil {
		return cfg, err
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&cfg); err != nil {
		return cfg, fmt.Errorf("%s: %w", path, err)
	}
	if cfg.SiteURL == "" {
		cfg.SiteURL = DefaultSiteURL
	}
	if !strings.HasPrefix(cfg.SiteURL, "https://") || !strings.HasSuffix(cfg.SiteURL, "/") {
		return cfg, fmt.Errorf("%s: site_url must start with https:// and end with /", path)
	}
	if cfg.PostHogKey != "" && !strings.HasPrefix(cfg.PostHogKey, "phc_") {
		return cfg, fmt.Errorf("%s: posthog_key must be a public project key (phc_...), never a personal API key", path)
	}
	return cfg, nil
}

// posthogSnippet is PostHog's loader and an init call, or nothing when
// analytics is off or no key is set. It stores nothing in the browser:
// persistence is "memory", and cookieless mode counts visitors on PostHog's
// side. Session recording is always off.
func posthogSnippet(cfg config, on bool) (template.HTML, error) {
	if !on || cfg.PostHogKey == "" {
		return "", nil
	}
	loader, err := assets.ReadFile("posthog.js")
	if err != nil {
		return "", err
	}
	key, err := json.Marshal(cfg.PostHogKey)
	if err != nil {
		return "", err
	}
	opts, err := json.Marshal(map[string]any{
		"api_host":                  cfg.PostHogHost,
		"persistence":               "memory",
		"cookieless_mode":           "always", // count visitors with PostHog's server-side hash; turn on Cookieless tracking in the project too
		"person_profiles":           "identified_only",
		"disable_session_recording": true, // never record replays, whatever the project settings say
	})
	if err != nil {
		return "", err
	}
	js := strings.TrimSpace(string(loader)) + "\nposthog.init(" + string(key) + ", " + string(opts) + ");"
	return template.HTML("<script>\n" + js + "\n</script>"), nil
}

func summarize(projects []project) home {
	var h home
	total := 0
	issues, prs, reports := map[string]int{}, map[string]int{}, map[string]int{}
	for _, p := range projects {
		if p.Ours {
			h.HasOurs = true
			continue
		}
		h.Projects++
		total += p.stars
		for _, it := range p.Items {
			switch {
			case it.IsIssue():
				h.Issues++
				issues[it.Status]++
				if it.Status == "fixed" {
					h.Fixed++
				}
			case it.IsReport():
				h.Reports++
				reports[it.Status]++
			default:
				h.PRs++
				prs[it.Status]++
			}
		}
	}
	h.Stars = stars(total)
	for _, u := range featured {
		for _, p := range projects {
			for _, it := range p.Items {
				if it.URL == u && it.Item <= 1 {
					h.Featured = append(h.Featured, it)
				}
			}
		}
	}
	for _, s := range []string{"fixed", "confirmed", "reported", "not-a-bug", "duplicate", "declined"} {
		if issues[s] > 0 {
			h.IssueStatus = append(h.IssueStatus, count{s, issues[s]})
		}
	}
	for _, s := range []string{"merged", "open", "draft", "closed"} {
		if prs[s] > 0 {
			h.PRStatus = append(h.PRStatus, count{s, prs[s]})
		}
	}
	for _, s := range []string{"acknowledged", "posted"} {
		if reports[s] > 0 {
			h.ReportStatus = append(h.ReportStatus, count{s, reports[s]})
		}
	}
	return h
}

var labels = map[string]string{"issue": "Issue", "fix-pr": "Fix PR", "test-pr": "Test PR", "temper-pr": "Temper PR",
	"report": "Report"}

// group puts rows under their project. Projects sort by stars, most first,
// with ours last. Rows keep the CSV's order, which puts issues before PRs.
func group(rows []findings.Finding, projects []findings.Project) []project {
	meta := map[string]findings.Project{}
	for _, p := range projects {
		meta[p.Repo] = p
	}
	byRepo := map[string]*project{}
	var order []string
	for _, f := range rows {
		p, ok := byRepo[f.Repo]
		if !ok {
			m := meta[f.Repo]
			p = &project{
				Repo: f.Repo, Name: f.Repo[strings.Index(f.Repo, "/")+1:], URL: "https://github.com/" + f.Repo,
				Anchor: strings.ToLower(strings.ReplaceAll(f.Repo, "/", "-")),
				Stars:  stars(m.Stars), stars: m.Stars, Language: m.Language, Ours: m.Ours,
			}
			byRepo[f.Repo] = p
			order = append(order, f.Repo)
		}
		ph := "finding-pr"
		switch {
		case f.IsIssue():
			ph = "finding-issue"
		case f.IsReport():
			ph = "finding-report"
		}
		ref := fmt.Sprintf("%s#%d", f.Repo, f.Number)
		if f.Item > 0 {
			ref += fmt.Sprintf(", item %d", f.Item)
		}
		p.Items = append(p.Items, item{Finding: f, Label: labels[f.Kind], Ref: ref, PH: ph})
	}
	sort.SliceStable(order, func(i, j int) bool {
		a, b := byRepo[order[i]], byRepo[order[j]]
		if a.Ours != b.Ours {
			return !a.Ours
		}
		if a.stars != b.stars {
			return a.stars > b.stars
		}
		return strings.ToLower(a.Repo) < strings.ToLower(b.Repo)
	})
	out := make([]project, 0, len(order))
	for _, r := range order {
		out = append(out, *byRepo[r])
	}
	return out
}

// The sentence every MATRIX.md opens with, as Markdown renders it, and what
// the site says in its place.
const (
	matrixOpening = "Each cell is one claim in <code>temper/</code> at one level."
	matrixOnSite  = `Each cell is one claim in Temper's own specification, declared in its <a href="https://github.com/turbolytics/temper/tree/main/temper"><code>temper/</code></a> directory, at one level.`
)

// matrixDoc renders MATRIX.md for the site. It replaces the generic opening
// sentence, and fails if that sentence is gone, so a change in Temper's
// wording cannot slip past.
func matrixDoc(src []byte) (template.HTML, error) {
	html := string(Markdown(src))
	if strings.Count(html, matrixOpening) != 1 {
		return "", fmt.Errorf("MATRIX.md: the opening sentence %q changed; update matrixOpening in site/build.go", matrixOpening)
	}
	return template.HTML(strings.Replace(html, matrixOpening, matrixOnSite, 1)), nil
}

var funcs = template.FuncMap{
	"commas": commas,
	"over":   over,
	"join":   strings.Join,
	// pct is a share as a percentage with one decimal: 0.9 is 90.0%.
	"pct": func(x float64) string { return fmt.Sprintf("%.1f%%", x*100) },
	// share is pct for a share that may be unknown, which shows as a dash.
	"share": func(x *float64) string {
		if x == nil {
			return "—"
		}
		return fmt.Sprintf("%.1f%%", *x*100)
	},
	// plural picks the word that fits n: 1 issue, 2 issues.
	"plural": func(n int, one, many string) string {
		if n == 1 {
			return one
		}
		return many
	},
}

// stars formats a star count the way GitHub does: 808, 1.2k, 10.0k.
func stars(n int) string {
	if n < 1000 {
		return strconv.Itoa(n)
	}
	return fmt.Sprintf("%.1fk", float64(n)/1000)
}

// write writes data with \n line endings and one trailing newline.
func write(path string, data []byte) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	data = bytes.ReplaceAll(data, []byte("\r\n"), []byte("\n"))
	data = append(bytes.TrimRight(data, "\n"), '\n')
	return os.WriteFile(path, data, 0o644)
}

// contentHash is the first 12 hex digits of data's SHA-256: a cache key
// that changes whenever the file does.
func contentHash(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])[:12]
}

// caseStudyCards lists the written-up audits. Each Href is from the site root.
func caseStudyCards(studies []caseStudy) []studyCard {
	var out []studyCard
	for _, c := range studies {
		out = append(out, studyCard{c.Type, c.Title, c.Summary, "case-studies/" + c.Slug + "/", "Read the audit"})
	}
	return out
}

// reportCards lists every published compatibility report, then every
// published onboarding-journeys report. Each card is the one its page.json
// carries, and each Href is from the site root.
func reportCards(reports []pageData, journeys []journeysPage) []studyCard {
	// The onboarding-journeys reports lead: dbt onboarding is the featured one.
	var out []studyCard
	for _, j := range journeys {
		out = append(out, studyCard{j.Card.Type, j.Card.Title, j.Card.Summary,
			"journeys/" + j.ReportID + "/", "Read the report"})
	}
	for _, r := range reports {
		out = append(out, studyCard{r.Card.Type, r.Card.Title, r.Card.Summary,
			"compatibility/postgres-17/" + r.Slug + "/", "Read the report"})
	}
	return out
}

// movedPage forwards an old address to its new one, so links already sent
// keep working. rel is the path from the old page to the new one.
func movedPage(rel, canonical string) []byte {
	return []byte(`<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Moved</title>
<meta name="robots" content="noindex">
<meta http-equiv="refresh" content="0; url=` + rel + `">
<link rel="canonical" href="` + canonical + `">
</head>
<body>
<p>This page moved to <a href="` + rel + `">` + canonical + `</a>.</p>
</body>
</html>
`)
}
