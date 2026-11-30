package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"gopkg.in/yaml.v3"
)

// snapshotFiles are a published report's inputs. A snapshot directory holds
// nothing else, so publish may replace it whole.
var snapshotFiles = []string{"report.json", "buckets.json", "confirm.json", "review.yml"}

// publish writes the public snapshot of the report in src to dst. It refuses
// a report whose review.yml isn't status: published, and it removes every
// withheld bucket from every file: the bucket, its confirmation, its notes,
// and the summary lines that name only it. The review.yml it writes keeps
// only how many buckets were withheld.
func publish(src, dst string) error {
	var rv review
	if err := readYAML(filepath.Join(src, "review.yml"), &rv); err != nil {
		return err
	}
	if rv.Status != "published" {
		return fmt.Errorf("review.yml status is %q: only a published report goes public", rv.Status)
	}
	for key, v := range map[string]string{"held_up": rv.HeldUp, "review.shared": rv.Review.Shared,
		"review.where": rv.Review.Where, "discussion": rv.Discussion} {
		if strings.TrimSpace(v) == "" {
			return fmt.Errorf("review.yml lacks %s, which a published report needs", key)
		}
	}
	var bf map[string]any
	if err := readJSON(filepath.Join(src, "buckets.json"), &bf); err != nil {
		return err
	}
	all, _ := bf["buckets"].([]any)
	ids := map[string]bool{}
	for _, b := range all {
		ids[str(b, "id")] = true
	}
	for _, m := range []map[string]string{rv.Withheld, rv.Inherited} {
		for _, id := range sortedKeys(m) {
			if !ids[id] {
				return fmt.Errorf("review.yml names bucket %s, which isn't in buckets.json", id)
			}
		}
	}

	// What a withheld bucket could leak, and what the kept buckets share with it.
	var kept []any
	var leaks []string
	keptFeature, keptLoc := map[string]bool{}, map[string]bool{}
	withheld := map[string]map[string]any{}
	for _, b := range all {
		bm := b.(map[string]any)
		if _, ok := rv.Withheld[str(bm, "id")]; ok {
			withheld[str(bm, "id")] = bm
			continue
		}
		kept = append(kept, b)
		keptFeature[str(bm, "feature")] = true
		for _, l := range list(bm, "locations") {
			keptLoc[l] = true
		}
	}
	for id, bm := range withheld {
		leaks = append(leaks, id, rv.Withheld[id], str(bm["representative"], "sql"))
		if n, ok := rv.Buckets[id]; ok {
			leaks = append(leaks, n.Impact, n.Issue)
		}
		if f := str(bm, "feature"); !keptFeature[f] {
			leaks = append(leaks, f)
		}
		for _, l := range list(bm, "locations") {
			if !keptLoc[l] { // a file and line can hold several statements
				leaks = append(leaks, l)
			}
		}
	}
	bf["buckets"] = kept

	var rep map[string]any
	if err := readJSON(filepath.Join(src, "report.json"), &rep); err != nil {
		return err
	}
	dropSummaryLines(rep, withheld, keptFeature)

	var conf map[string]any
	hasConfirm := true
	if err := readJSON(filepath.Join(src, "confirm.json"), &conf); errors.Is(err, os.ErrNotExist) {
		hasConfirm = false
	} else if err != nil {
		return err
	}
	for id := range withheld {
		delete(conf, id)
		delete(rv.Buckets, id)
		delete(rv.Inherited, id)
	}
	var teaser []string
	for _, id := range rv.Teaser {
		if withheld[id] == nil {
			teaser = append(teaser, id)
		}
	}
	rv.Teaser, rv.WithheldCount, rv.Withheld = teaser, len(withheld), nil

	out := map[string][]byte{}
	var err error
	if out["report.json"], err = json.MarshalIndent(rep, "", " "); err != nil {
		return err
	}
	if out["buckets.json"], err = json.MarshalIndent(bf, "", " "); err != nil {
		return err
	}
	if hasConfirm {
		if out["confirm.json"], err = json.MarshalIndent(conf, "", " "); err != nil {
			return err
		}
	}
	if out["review.yml"], err = yaml.Marshal(rv); err != nil {
		return err
	}
	for name, b := range out {
		for _, l := range leaks {
			if strings.TrimSpace(l) != "" && strings.Contains(string(b), l) {
				return fmt.Errorf("%s would hold %q from a withheld bucket", name, l)
			}
		}
	}
	return replaceDir(dst, out)
}

// dropSummaryLines removes the summary's lines that name only withheld
// buckets. Counts stay: they come from the harness, and name nothing.
func dropSummaryLines(rep map[string]any, withheld map[string]map[string]any, keptFeature map[string]bool) {
	sum, _ := rep["summary"].(map[string]any)
	if sum == nil || len(withheld) == 0 {
		return
	}
	hidden := map[string]bool{}
	for _, bm := range withheld {
		if f := str(bm, "feature"); !keptFeature[f] {
			hidden[f] = true
		}
	}
	keep := func(items []any) []any {
		out := []any{}
		for _, it := range items {
			if !hidden[str(it, "feature")] {
				out = append(out, it)
			}
		}
		return out
	}
	if tf, ok := sum["top_failing"].([]any); ok {
		sum["top_failing"] = keep(tf)
	}
	if un, ok := sum["unscored"].(map[string]any); ok {
		if lg, ok := un["largest"].([]any); ok {
			un["largest"] = keep(lg)
		}
	}
}

// replaceDir writes files to a new directory beside dst, then swaps it in.
// It refuses to replace a directory holding anything but snapshot files.
func replaceDir(dst string, files map[string][]byte) error {
	if entries, err := os.ReadDir(dst); err == nil {
		for _, e := range entries {
			if !contains(snapshotFiles, e.Name()) {
				return fmt.Errorf("%s holds %s, so it isn't a snapshot: not replacing it", dst, e.Name())
			}
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
		return err
	}
	tmp, err := os.MkdirTemp(filepath.Dir(dst), "."+filepath.Base(dst)+"-")
	if err != nil {
		return err
	}
	for name, b := range files {
		if err := os.WriteFile(filepath.Join(tmp, name), append(b, '\n'), 0o644); err != nil {
			os.RemoveAll(tmp)
			return err
		}
	}
	old := dst + ".old"
	if err := os.Rename(dst, old); err != nil && !errors.Is(err, os.ErrNotExist) {
		os.RemoveAll(tmp)
		return err
	}
	if err := os.Rename(tmp, dst); err != nil {
		return err
	}
	for _, name := range snapshotFiles { // the old snapshot: only its known files
		os.Remove(filepath.Join(old, name))
	}
	os.Remove(old)
	return nil
}

func readJSON(path string, v any) error {
	b, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	if err := json.Unmarshal(b, v); err != nil {
		return fmt.Errorf("%s: %w", path, err)
	}
	return nil
}

func readYAML(path string, v any) error {
	b, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	if err := yaml.Unmarshal(b, v); err != nil {
		return fmt.Errorf("%s: %w", path, err)
	}
	return nil
}

// str is a JSON object's string field, or "" when absent.
func str(v any, key string) string {
	m, _ := v.(map[string]any)
	s, _ := m[key].(string)
	return s
}

// list is a JSON object's list of strings.
func list(v any, key string) []string {
	m, _ := v.(map[string]any)
	items, _ := m[key].([]any)
	var out []string
	for _, it := range items {
		if s, ok := it.(string); ok {
			out = append(out, s)
		}
	}
	return out
}

func sortedKeys(m map[string]string) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

func contains(xs []string, x string) bool {
	for _, s := range xs {
		if s == x {
			return true
		}
	}
	return false
}
