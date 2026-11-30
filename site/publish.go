package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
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
	keptFeature, keptLoc, keptSig := map[string]bool{}, map[string]bool{}, map[string]bool{}
	withheld := map[string]map[string]any{}
	for _, b := range all {
		bm := b.(map[string]any)
		if _, ok := rv.Withheld[str(bm, "id")]; ok {
			withheld[str(bm, "id")] = bm
			continue
		}
		kept = append(kept, b)
		keptFeature[str(bm, "feature")] = true
		keptSig[str(bm, "signature")] = true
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
		if sig := str(bm, "signature"); !keptSig[sig] { // "rows differ" names nothing
			leaks = append(leaks, sig)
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
	leaks = append(leaks, dropCrashes(rep, withheld)...)
	dropSummaryLines(rep, withheld)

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
	if err := scanLeaks(out, leakTerms(leaks)); err != nil {
		return err
	}
	return replaceDir(dst, out)
}

// dropCrashes removes report.json's crash statements at a withheld bucket's
// locations, and returns their text for the leak scan.
func dropCrashes(rep map[string]any, withheld map[string]map[string]any) []string {
	locs := map[string]bool{}
	for _, bm := range withheld {
		for _, l := range list(bm, "locations") {
			locs[l] = true
		}
	}
	crashes, _ := rep["crashes"].([]any)
	if len(crashes) == 0 || len(locs) == 0 {
		return nil
	}
	var kept []any
	var leaks []string
	for _, c := range crashes {
		cm, _ := c.(map[string]any)
		if locs[fmt.Sprintf("%v:%v", cm["file"], cm["line"])] {
			leaks = append(leaks, str(cm, "sql"), str(cm, "reason"))
			continue
		}
		kept = append(kept, c)
	}
	if kept == nil {
		kept = []any{}
	}
	rep["crashes"] = kept
	return leaks
}

// dropSummaryLines removes the summary's lines that could name a withheld
// bucket: a largest-unscored line with its feature, type and signature, and
// a failing-feature line for any feature it blames. When a kept bucket
// shares that feature, the line still goes: withholding wins. Counts stay:
// they come from the harness, and name nothing.
func dropSummaryLines(rep map[string]any, withheld map[string]map[string]any) {
	sum, _ := rep["summary"].(map[string]any)
	if sum == nil || len(withheld) == 0 {
		return
	}
	features, triples := map[string]bool{}, map[string]bool{}
	for _, bm := range withheld {
		for _, f := range append(list(bm, "features"), str(bm, "feature")) {
			for _, part := range strings.Split(f, "|") {
				features[part] = true
			}
		}
		triples[str(bm, "feature")+"\x1f"+str(bm, "type")+"\x1f"+str(bm, "signature")] = true
	}
	filter := func(items []any, drop func(any) bool) []any {
		out := []any{}
		for _, it := range items {
			if !drop(it) {
				out = append(out, it)
			}
		}
		return out
	}
	if tf, ok := sum["top_failing"].([]any); ok {
		sum["top_failing"] = filter(tf, func(it any) bool { return features[str(it, "feature")] })
	}
	if un, ok := sum["unscored"].(map[string]any); ok {
		if lg, ok := un["largest"].([]any); ok {
			un["largest"] = filter(lg, func(it any) bool {
				return features[str(it, "feature")] || triples[str(it, "feature")+"\x1f"+str(it, "type")+"\x1f"+str(it, "signature")]
			})
		}
	}
}

// leakTerms are the non-empty texts a withheld bucket could leak.
func leakTerms(raw []string) []string {
	var out []string
	for _, t := range raw {
		if t = strings.TrimSpace(t); t != "" {
			out = append(out, t)
		}
	}
	return out
}

// scanLeaks decodes each file and looks for a term in every string, key
// included, so JSON or YAML escaping can't hide one.
func scanLeaks(files map[string][]byte, terms []string) error {
	for name, b := range files {
		var v any
		var err error
		if strings.HasSuffix(name, ".json") {
			err = json.Unmarshal(b, &v)
		} else {
			err = yaml.Unmarshal(b, &v)
		}
		if err != nil {
			return fmt.Errorf("%s: %w", name, err)
		}
		texts := []string{string(b)}
		collectStrings(v, &texts)
		for _, s := range texts {
			for _, t := range terms {
				if strings.Contains(s, t) {
					return fmt.Errorf("%s would hold %q from a withheld bucket", name, t)
				}
			}
		}
	}
	return nil
}

func collectStrings(v any, out *[]string) {
	switch x := v.(type) {
	case string:
		*out = append(*out, x)
	case []any:
		for _, it := range x {
			collectStrings(it, out)
		}
	case map[string]any:
		for k, it := range x {
			*out = append(*out, k)
			collectStrings(it, out)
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
		os.Rename(old, dst) // put the old snapshot back
		os.RemoveAll(tmp)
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
	dec := yaml.NewDecoder(bytes.NewReader(b))
	dec.KnownFields(true) // a misspelled key, such as witheld, must fail, not be ignored
	if err := dec.Decode(v); err != nil && !errors.Is(err, io.EOF) {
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
