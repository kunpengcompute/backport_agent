package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestRunScanFilesTargetFiltering(t *testing.T) {
	tmp := t.TempDir()
	sub := filepath.Join(tmp, "sub")
	if err := os.MkdirAll(sub, 0o755); err != nil {
		t.Fatal(err)
	}
	targetFile := filepath.Join(sub, "foo.ko")
	ignoredFile := filepath.Join(sub, "ignored.so")
	if err := os.WriteFile(targetFile, []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(ignoredFile, []byte("y"), 0o644); err != nil {
		t.Fatal(err)
	}

	resp := runScanFiles(ScanFilesRequest{
		Roots:   []string{tmp, filepath.Join(tmp, "missing-dir")},
		Targets: []string{"foo.ko", "absent.so"},
	})

	if len(resp.Matches["foo.ko"]) != 1 {
		t.Fatalf("expected 1 match for foo.ko, got %v", resp.Matches["foo.ko"])
	}
	if _, exists := resp.Matches["ignored.so"]; exists {
		t.Fatalf("expected ignored.so to be filtered out")
	}
	if len(resp.Warnings) != 1 {
		t.Fatalf("expected 1 warning for missing-dir, got %v", resp.Warnings)
	}
}

func TestRunParseGitLog(t *testing.T) {
	tmp := t.TempDir()
	logPath := filepath.Join(tmp, "test.log")
	content := "0123456789abcdef0123456789abcdef01234567 mm: fix page leak\n" +
		"commit fedcba9876543210fedcba9876543210fedcba98\n" +
		"Author: Dev <dev@example.com>\n" +
		"Date:   Mon Jan 1 00:00:00 2026 +0000\n" +
		"\n" +
		"    sched: optimize wakeup\n" +
		"\n" +
		"    Detailed body line\n"
	if err := os.WriteFile(logPath, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}

	resp, err := runParseGitLog(ParseGitLogRequest{Path: logPath})
	if err != nil {
		t.Fatal(err)
	}
	if got := resp.Index["mm: fix page leak"]; len(got) != 1 || got[0] != "0123456789abcdef0123456789abcdef01234567" {
		t.Fatalf("unexpected oneline parse: %v", got)
	}
	if got := resp.Index["sched: optimize wakeup"]; len(got) != 1 || got[0] != "fedcba9876543210fedcba9876543210fedcba98" {
		t.Fatalf("unexpected standard log parse: %v", got)
	}
}
