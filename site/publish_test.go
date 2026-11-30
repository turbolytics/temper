package main

import (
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
