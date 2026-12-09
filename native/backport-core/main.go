package main

import (
	"encoding/json"
	"fmt"
	"os"
	"runtime"
)

const version = "2.0.0"

func main() {
	if len(os.Args) < 2 {
		fmt.Fprintf(os.Stderr, "usage: backport-core <scan-files|parse-git-log|version>\n")
		os.Exit(2)
	}

	switch os.Args[1] {
	case "version", "--version", "-v":
		fmt.Printf("backport-core %s (%s/%s)\n", version, runtime.GOOS, runtime.GOARCH)
	case "scan-files":
		var req ScanFilesRequest
		if err := json.NewDecoder(os.Stdin).Decode(&req); err != nil {
			fmt.Fprintf(os.Stderr, "invalid scan-files JSON input: %v\n", err)
			os.Exit(2)
		}
		resp := runScanFiles(req)
		enc := json.NewEncoder(os.Stdout)
		enc.SetEscapeHTML(false)
		if err := enc.Encode(resp); err != nil {
			fmt.Fprintf(os.Stderr, "failed to encode scan-files output: %v\n", err)
			os.Exit(1)
		}
	case "parse-git-log":
		var req ParseGitLogRequest
		if err := json.NewDecoder(os.Stdin).Decode(&req); err != nil {
			fmt.Fprintf(os.Stderr, "invalid parse-git-log JSON input: %v\n", err)
			os.Exit(2)
		}
		resp, err := runParseGitLog(req)
		if err != nil {
			fmt.Fprintf(os.Stderr, "parse-git-log error: %v\n", err)
			os.Exit(1)
		}
		enc := json.NewEncoder(os.Stdout)
		enc.SetEscapeHTML(false)
		if err := enc.Encode(resp); err != nil {
			fmt.Fprintf(os.Stderr, "failed to encode parse-git-log output: %v\n", err)
			os.Exit(1)
		}
	default:
		fmt.Fprintf(os.Stderr, "unknown subcommand: %s\n", os.Args[1])
		os.Exit(2)
	}
}
