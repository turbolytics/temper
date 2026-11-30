package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/turbolytics/temper"
)

// fixture copies one publish source from testdata, so a test may change it.
func fixture(t *testing.T, name string) string {
	t.Helper()
	src := filepath.Join("testdata", "reports", "postgres-17", name)
	dst := filepath.Join(t.TempDir(), name)
	if err := os.MkdirAll(dst, 0o755); err != nil {
		t.Fatal(err)
	}
	entries, err := os.ReadDir(src)
	if err != nil {
		t.Fatal(err)
	}
	for _, e := range entries {
		b, err := os.ReadFile(filepath.Join(src, e.Name()))
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dst, e.Name()), b, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	return dst
}

func edit(t *testing.T, path, old, new string) {
	t.Helper()
	b, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(b), old) {
		t.Fatalf("%s lacks %q", path, old)
	}
	if err := os.WriteFile(path, []byte(strings.Replace(string(b), old, new, 1)), 0o644); err != nil {
		t.Fatal(err)
	}
}

func TestPublishRefusesAnUnpublishedReport(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	src := fixture(t, "acmedb.release")
	edit(t, filepath.Join(src, "review.yml"), "status: published", "status: private")
	err := publish(src, filepath.Join(t.TempDir(), "out"))
	if err == nil || !strings.Contains(err.Error(), "status") {
		t.Fatalf("publish of a private report: %v", err)
	}
}

func TestPublishRemovesWithheldFindingsEverywhere(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	dst := filepath.Join(t.TempDir(), "acmedb.release")
	if err := publish(fixture(t, "acmedb.release"), dst); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"report.json", "buckets.json", "confirm.json", "review.yml"} {
		b, err := os.ReadFile(filepath.Join(dst, name))
		if err != nil {
			t.Fatal(err)
		}
		for _, leak := range []string{"aaaa000003", "hidden-sql", "regress:secret:30", "access checks", "hidden impact text", "secret_fn"} {
			if strings.Contains(string(b), leak) {
				t.Errorf("%s holds %q", name, leak)
			}
		}
	}
	r, _ := os.ReadFile(filepath.Join(dst, "review.yml"))
	if !strings.Contains(string(r), "withheld_count: 1") {
		t.Errorf("review.yml lacks withheld_count: 1:\n%s", r)
	}
	if b, _ := os.ReadFile(filepath.Join(dst, "buckets.json")); !strings.Contains(string(b), "aaaa000002") {
		t.Error("a kept bucket went missing")
	}
}

func TestPublishNamesAnUnknownWithheldID(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	src := fixture(t, "acmedb.release")
	edit(t, filepath.Join(src, "review.yml"), "  aaaa000003: touches", "  nope000000: touches")
	err := publish(src, filepath.Join(t.TempDir(), "out"))
	if err == nil || !strings.Contains(err.Error(), "nope000000") {
		t.Fatalf("publish with an unknown withheld id: %v", err)
	}
}

func TestPublishNamesAnUnknownInheritedID(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	src := fixture(t, "acmedb.release")
	edit(t, filepath.Join(src, "review.yml"), "  aaaa000004: https", "  gone000000: https")
	err := publish(src, filepath.Join(t.TempDir(), "out"))
	if err == nil || !strings.Contains(err.Error(), "gone000000") {
		t.Fatalf("publish with an unknown inherited id: %v", err)
	}
}

func TestPublishReplacesTheSnapshotWhole(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	src := fixture(t, "acmedb.release")
	dst := filepath.Join(t.TempDir(), "acmedb.release")
	if err := publish(src, dst); err != nil {
		t.Fatal(err)
	}
	if err := os.Remove(filepath.Join(src, "confirm.json")); err != nil {
		t.Fatal(err)
	}
	if err := publish(src, dst); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(dst, "confirm.json")); !os.IsNotExist(err) {
		t.Errorf("a stale confirm.json survived the second publish: %v", err)
	}
}

func TestPublishRefusesToReplaceAForeignDirectory(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	dst := t.TempDir()
	if err := os.WriteFile(filepath.Join(dst, "notes.txt"), []byte("mine"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := publish(fixture(t, "acmedb.release"), dst); err == nil {
		t.Fatal("publish replaced a directory that isn't a snapshot")
	}
	if _, err := os.Stat(filepath.Join(dst, "notes.txt")); err != nil {
		t.Fatal("the foreign file is gone")
	}
}

func TestPublishRequiresTheReviewNote(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	src := fixture(t, "acmedb.release")
	edit(t, filepath.Join(src, "review.yml"), "  shared: 2026-11-27\n", "")
	err := publish(src, filepath.Join(t.TempDir(), "out"))
	if err == nil || !strings.Contains(err.Error(), "review.shared") {
		t.Fatalf("publish without review.shared: %v", err)
	}
}

// withholdCrash makes the fixture's withheld bucket a crash with two members,
// and lists both in report.json's crashes, as the oracle's report does.
func withholdCrash(t *testing.T, src string) {
	t.Helper()
	edit(t, filepath.Join(src, "buckets.json"), `"type": "silent",
   "documented": false,
   "feature": "sql.function/secret_fn"`, `"type": "crash",
   "documented": false,
   "feature": "sql.function/secret_fn"`)
	edit(t, filepath.Join(src, "buckets.json"), `"locations": [
    "regress:secret:30"
   ]`, `"locations": [
    "regress:secret:30",
    "regress:secret:31"
   ]`)
	edit(t, filepath.Join(src, "report.json"), `"crashes": []`, `"crashes": [
  {"file": "regress:secret", "line": 31, "sql": "SELECT secret_two(\"quoted\")\n  FROM t", "reason": "server closed: secret_two"}
 ]`)
}

func TestPublishDropsWithheldCrashStatements(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	src := fixture(t, "acmedb.release")
	withholdCrash(t, src)
	dst := filepath.Join(t.TempDir(), "acmedb.release")
	if err := publish(src, dst); err != nil {
		t.Fatal(err)
	}
	b, _ := os.ReadFile(filepath.Join(dst, "report.json"))
	if strings.Contains(string(b), "secret_two") {
		t.Errorf("report.json still lists the withheld crash:\n%s", b)
	}
}

func TestPublishLeakScanSeesEscapedText(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	// A withheld statement with quotes, <, > and a newline: JSON escapes all of them.
	terms := leakTerms([]string{"SELECT secret_fn(\"T\" <1)\n FROM t"})
	out, _ := json.MarshalIndent(map[string]any{"x": "SELECT secret_fn(\"T\" <1)\n FROM t"}, "", " ")
	if err := scanLeaks(map[string][]byte{"report.json": out}, terms); err == nil {
		t.Fatal("the leak scan missed a JSON-escaped statement")
	}
}

func TestPublishRefusesAMisspelledKey(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	src := fixture(t, "acmedb.release")
	edit(t, filepath.Join(src, "review.yml"), "withheld:", "witheld:")
	err := publish(src, filepath.Join(t.TempDir(), "out"))
	if err == nil || !strings.Contains(err.Error(), "witheld") {
		t.Fatalf("publish with a misspelled withheld key: %v", err)
	}
}

func TestPublishDropsSummaryLinesOfAWithheldBucketThatSharesItsFeature(t *testing.T) {
	temper.Covers(t, "site.compatibility_published")
	src := fixture(t, "acmedb.release")
	// The withheld bucket now shares its feature with kept bucket aaaa000002.
	edit(t, filepath.Join(src, "buckets.json"), `"feature": "sql.function/secret_fn",
   "features": [
    "sql.function/secret_fn"
   ]`, `"feature": "sql.function/sum",
   "features": [
    "sql.function/sum"
   ]`)
	edit(t, filepath.Join(src, "buckets.json"), `"signature": "rows differ",
   "members": 2`, `"signature": "XX000: secret error text",
   "members": 2`)
	edit(t, filepath.Join(src, "report.json"), `"largest": [
    {
     "feature": "sql.function/secret_fn",
     "type": "silent",
     "signature": "rows differ",`, `"largest": [
    {
     "feature": "sql.function/sum",
     "type": "silent",
     "signature": "XX000: secret error text",`)
	dst := filepath.Join(t.TempDir(), "acmedb.release")
	if err := publish(src, dst); err != nil {
		t.Fatal(err)
	}
	if b, _ := os.ReadFile(filepath.Join(dst, "report.json")); strings.Contains(string(b), "secret error text") {
		t.Errorf("report.json keeps the withheld bucket's summary line:\n%s", b)
	}
}
