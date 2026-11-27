package main

import (
	"bufio"
	"fmt"
	"os"
	"strings"
)

type ParseGitLogRequest struct {
	Path string `json:"path"`
}

type ParseGitLogResponse struct {
	Index map[string][]string `json:"index"`
}

func isHex40(s string) bool {
	if len(s) != 40 {
		return false
	}
	for i := 0; i < 40; i++ {
		c := s[i]
		if !((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')) {
			return false
		}
	}
	return true
}

func addLogEntry(index map[string][]string, hash string, title string) {
	h := strings.ToLower(hash)
	t := strings.TrimSpace(title)
	if t == "" {
		return
	}
	existing := index[t]
	for _, e := range existing {
		if e == h {
			return
		}
	}
	index[t] = append(existing, h)
}

func runParseGitLog(req ParseGitLogRequest) (ParseGitLogResponse, error) {
	if req.Path == "" {
		return ParseGitLogResponse{}, fmt.Errorf("missing path")
	}
	f, err := os.Open(req.Path)
	if err != nil {
		return ParseGitLogResponse{}, err
	}
	defer f.Close()

	index := make(map[string][]string, 4096)
	pendingHash := ""

	scanner := bufio.NewScanner(f)
	// Support very long commit lines up to 4MB
	buf := make([]byte, 64*1024)
	scanner.Buffer(buf, 4*1024*1024)

	for scanner.Scan() {
		line := strings.TrimRight(scanner.Text(), "\r")

		// Check oneline format: <40hex>(\x01|<whitespace>)+<title>
		if len(line) > 41 && isHex40(line[:40]) {
			sep := line[40]
			if sep == '\x01' || sep == ' ' || sep == '\t' {
				title := strings.TrimSpace(line[41:])
				if title != "" {
					addLogEntry(index, line[:40], title)
					pendingHash = ""
					continue
				}
			}
		}

		// Check standard git log header: "commit <40hex>"
		if strings.HasPrefix(line, "commit ") {
			rest := strings.TrimLeft(line[7:], " \t")
			if len(rest) >= 40 && isHex40(rest[:40]) {
				if len(rest) == 40 || rest[40] == ' ' || rest[40] == '\t' {
					pendingHash = rest[:40]
					continue
				}
			}
		}

		// First non-empty 4-space indented line after "commit <hash>" is the title
		if pendingHash != "" && strings.HasPrefix(line, "    ") {
			trimmed := strings.TrimSpace(line)
			if trimmed != "" {
				addLogEntry(index, pendingHash, trimmed)
				pendingHash = ""
			}
		}
	}

	if err := scanner.Err(); err != nil {
		return ParseGitLogResponse{}, err
	}
	return ParseGitLogResponse{Index: index}, nil
}
