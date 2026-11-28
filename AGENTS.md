# AGENTS.md

## Repository instructions

This repository provides a unified, zero-install Python CLI (`backport.py` / `python3 -m backport_agent` / `backport`) for patch backporting, PR stats, file checks, Excel processing, and RPM spec dependency/reinstall orchestration:

- `backport.py` & `backport_agent/`: Unified lazy-loaded CLI and layered service architecture (`cli/` -> `services/facade.py` -> `services/{patch,branch,pr,file_check,excel,spec}` -> `infra/`).
- `native/backport-core/`: Optional zero-dependency Go static native accelerator (targets Linux `arm64`/`amd64` and macOS `arm64`) for concurrent file-tree scanning and huge git log indexing, with transparent fallback to optimized Python stdlib engines.
- `scripts/deploy.sh`: Unified one-click deployment script parameterized via `--os auto|openeuler-24.03|ubuntu-24.04` (supports `--mode full|minimal`, `--dry-run`, `--skip-sys-pkgs`, `--pip-index-url`, `--wheel-dir`).
- `src/specdeps/`: RPM spec dependency topology and package reinstall planner, bridged into the unified CLI under `spec` and `reinstall` command groups.
- Root compatibility shims (`patch_tool.py`, `pr_tool.py`, `file_check_tool.py`, `excel_tool.py`, `rewrite_commit_messages.py`): Thin forwarding wrappers kept for backward compatibility of legacy CLI invocations and Python imports.
- `mcp_server.py`: **[DEPRECATED]** Legacy FastMCP wrapper forwarding to `BackportFacade`. New tools are frozen; prefer the unified CLI (`--format json`) and project Skills (`.agents/skills/backport-cli/SKILL.md`).

Most core capabilities are stdlib-only. `excel` commands lazily import `openpyxl` (listed in `requirements.txt` and `pyproject.toml` `[excel]`).

When public CLI behavior, output formats, or exit codes change, always check whether:
1. The unified CLI `--format json` contract and semantic exit codes (`0`/`1`/`2`/`3`) remain consistent.
2. `.agents/skills/backport-cli/SKILL.md` and `docs/USER_MANUAL.md` need matching updates.
3. Root thin shims remain backward compatible.

### Runtime requirements

- Python 3.9+ (core CLI is stdlib-only).
- Git CLI for `patch` operations.
- Optional `openpyxl` for `excel` commands (`pip install openpyxl` or `pip install -e ".[excel]"`).
- Optional `git-filter-repo` for faster `patch sync-meta` (falls back to `git filter-branch`).
- Optional Go 1.19+ only when building `native/backport-core/` static binaries (`./native/backport-core/build.sh`).
- Network access and optional `GITEE_TOKEN` / `GITCODE_TOKEN` for live `pr stats`.

### Running / testing

Zero-install CLI help:

```bash
python3 backport.py --help
python3 backport.py <group> --help
python3 -m backport_agent --help
```

Non-destructive compilation, lint, and offline unit tests:

```bash
python3 -m py_compile backport.py patch_tool.py pr_tool.py file_check_tool.py excel_tool.py rewrite_commit_messages.py mcp_server.py
find backport_agent tests -name '*.py' -print0 | xargs -0 python3 -m py_compile
bash -n scripts/deploy.sh scripts/install.sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

If `ruff` is installed:

```bash
python3 -m ruff check backport.py backport_agent tests patch_tool.py pr_tool.py file_check_tool.py excel_tool.py rewrite_commit_messages.py mcp_server.py
```

If `go` is installed (native accelerator tests & Linux arm64 cross-compile):

```bash
(cd native/backport-core && go test -v ./...)
./native/backport-core/build.sh linux-arm64
```

### Tool & safety notes

- **Unified CLI JSON contract**: Passing `--format json` guarantees pure JSON on `stdout` with all logs/warnings routed to `stderr`. Semantic exit codes: `0` success, `1` runtime/git/IO/dependency error, `2` validation/arg error, `3` non-interactive `cherry-pick` conflict pause.
- **`patch check`**: Default output is 6 columns `title|commit_id|status|git_describe|commit_time|lines_changed`. With `--repos-file repos.json` + `--include-repo`, output becomes 7 columns (do not feed 7-column output to `cherry-pick`).
- **`patch cherry-pick`**: Always pass `--non-interactive` (or `--format json`) in unattended CI / Agent workflows to avoid blocking on `input()`; conflicts auto-abort and exit with code `3`.
- **`patch sync-meta` & `patch rewrite-messages`**: Rewrite git history when not in `--dry-run` / `-n` mode. Always test with `--dry-run` first and never rewrite history unless explicitly requested.
- **`branch common-ancestor` (aliases `lca`, `merge-base`)**: Read-only multi-branch LCA lookup via `git merge-base --octopus --all` plus concurrent `git rev-list --count`; defaults to `--no-merges` (pass `--include-merges` to include merge commits, `--pairwise` for pairwise local LCAs).
- **`pr stats`**: Supports `--jobs N` (default 4) concurrent fetching while strictly preserving input order; use `--commits-only` to produce input for `patch check`.
- **`file check`**: Uses `FileScannerBackend` (`--scanner auto|native|python`); `python` backend uses `os.scandir` with live target-basename filtering, and `native` invokes `backport-core scan-files` when built.
- **`excel split` & `excel export-commits`**: Lazily imports `openpyxl`. `export-commits` emits `12-char-hash    commit title` (four spaces).
- **`spec` & `reinstall`**: Bridges `src/specdeps/` into the unified CLI; never pass `--execute` to `reinstall` unless explicitly requested.
- **`mcp_server.py`**: Deprecated transition shim only; do not add new MCP tools.
