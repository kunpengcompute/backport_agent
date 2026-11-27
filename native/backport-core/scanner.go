package main

import (
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"sync"
)

type ScanFilesRequest struct {
	Roots    []string `json:"roots"`
	Targets  []string `json:"targets"`
	MatchAll bool     `json:"match_all"`
}

type ScanFilesResponse struct {
	Matches  map[string][]string `json:"matches"`
	Warnings []string            `json:"warnings"`
}

func runScanFiles(req ScanFilesRequest) ScanFilesResponse {
	targetSet := make(map[string]struct{}, len(req.Targets))
	for _, t := range req.Targets {
		if t != "" {
			targetSet[t] = struct{}{}
		}
	}

	var (
		mu       sync.Mutex
		matches  = make(map[string][]string)
		warnings = make([]string, 0)
	)

	validRoots := make([]string, 0, len(req.Roots))
	for _, root := range req.Roots {
		info, err := os.Stat(root)
		if err != nil {
			if os.IsNotExist(err) {
				warnings = append(warnings, fmt.Sprintf("警告: 搜索目录不存在，已跳过: %s", root))
			} else {
				warnings = append(warnings, fmt.Sprintf("警告: 无法访问目录 %s: %v", root, err))
			}
			continue
		}
		if !info.IsDir() {
			warnings = append(warnings, fmt.Sprintf("警告: 搜索路径不是目录，已跳过: %s", root))
			continue
		}
		validRoots = append(validRoots, root)
	}

	workers := runtime.NumCPU() * 2
	if workers < 4 {
		workers = 4
	}
	if workers > 32 {
		workers = 32
	}

	// Dynamic work queue of directories to traverse concurrently.
	var (
		qMu     sync.Mutex
		qCond   = sync.NewCond(&qMu)
		queue   = make([]string, 0, len(validRoots)*8)
		pending = len(validRoots)
	)
	queue = append(queue, validRoots...)

	enqueue := func(dirs []string) {
		if len(dirs) == 0 {
			return
		}
		qMu.Lock()
		queue = append(queue, dirs...)
		pending += len(dirs)
		qMu.Unlock()
		qCond.Broadcast()
	}

	dequeue := func() (string, bool) {
		qMu.Lock()
		defer qMu.Unlock()
		for len(queue) == 0 {
			if pending == 0 {
				return "", false
			}
			qCond.Wait()
		}
		last := len(queue) - 1
		dir := queue[last]
		queue = queue[:last]
		return dir, true
	}

	markDone := func() {
		qMu.Lock()
		pending--
		done := pending == 0
		qMu.Unlock()
		if done {
			qCond.Broadcast()
		}
	}

	var wg sync.WaitGroup
	for i := 0; i < workers; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for {
				dir, ok := dequeue()
				if !ok {
					return
				}

				entries, err := os.ReadDir(dir)
				if err != nil {
					mu.Lock()
					warnings = append(warnings, fmt.Sprintf("警告: 无法访问目录 %s: %v", dir, err))
					mu.Unlock()
					markDone()
					continue
				}

				var subdirs []string
				var localMatches [][2]string
				for _, entry := range entries {
					name := entry.Name()
					full := filepath.Join(dir, name)
					typ := entry.Type()

					if typ.IsDir() {
						subdirs = append(subdirs, full)
						continue
					}

					if typ&os.ModeSymlink != 0 {
						// Match Python os.walk(followlinks=False): symlinks to dirs are neither recursed nor treated as files.
						if statInfo, sErr := os.Stat(full); sErr == nil && statInfo.IsDir() {
							continue
						}
					}

					if req.MatchAll {
						absPath, aErr := filepath.Abs(full)
						if aErr != nil {
							absPath = full
						}
						localMatches = append(localMatches, [2]string{name, absPath})
					} else if _, hit := targetSet[name]; hit {
						absPath, aErr := filepath.Abs(full)
						if aErr != nil {
							absPath = full
						}
						localMatches = append(localMatches, [2]string{name, absPath})
					}
				}

				if len(localMatches) > 0 {
					mu.Lock()
					for _, pair := range localMatches {
						matches[pair[0]] = append(matches[pair[0]], pair[1])
					}
					mu.Unlock()
				}

				if len(subdirs) > 0 {
					enqueue(subdirs)
				}
				markDone()
			}
		}()
	}
	wg.Wait()

	// Sort and deduplicate matched paths per basename by realpath.
	for name, paths := range matches {
		sort.Strings(paths)
		deduped := make([]string, 0, len(paths))
		seen := make(map[string]struct{}, len(paths))
		for _, p := range paths {
			realPath, err := filepath.EvalSymlinks(p)
			if err != nil {
				realPath = p
			}
			if _, exists := seen[realPath]; exists {
				continue
			}
			seen[realPath] = struct{}{}
			deduped = append(deduped, p)
		}
		matches[name] = deduped
	}
	sort.Strings(warnings)

	return ScanFilesResponse{
		Matches:  matches,
		Warnings: warnings,
	}
}
