# AGENTS.md

## Repository instructions

This repository contains small Python CLI tools for backport and patch workflows:

- `patch_tool.py`: git patch management with `check`, `cherry-pick`, and `sync-meta`.
- `pr_tool.py`: PR statistics collection for gitee, gitcode.net, gitcode.com, and atomgit URLs, with optional commit-list-only export for `patch_tool.py check`.
- `file_check_tool.py`: basename-based file presence checks across system directories.
- `excel_tool.py`: Excel patch-list cleaning — `-c/--commits` chooses the content (without: the full cleaned table; with: only the deduped `commit id` / `commit信息` pairs) and the OUTPUT extension chooses the format (`.xlsx/.xlsm/.xls` = Excel table, `.txt` = text, one record per line). `-d/--dedup` additionally dedups the full output by commit id + title (keeps the first row). Input `.xls/.xlsx/.xlsm`.
- `mcp_server.py`: MCP server exposing the patch, PR, file-check, and Excel commit export capabilities.

Most core CLI tools are stdlib-only. `mcp_server.py` and `excel_tool.py` require dependencies listed in `requirements.txt`.

When project tool behavior or public interfaces change, always check whether `mcp_server.py` needs a matching tool, schema, documentation, or validation update.

### Runtime requirements

- Python 3 (>=3.6 for the core CLIs; MCP dependency may require a newer Python).
- Git CLI for `patch_tool.py` operations.
- A git repository with history is needed to exercise patch checks, cherry-picks, or metadata sync.
- Network access and optional `GITEE_TOKEN` / `GITCODE_TOKEN` may be needed for private or rate-limited PR stats.
- `openpyxl` is needed for `excel_tool.py` to read and write `.xlsx` / `.xlsm` files.
- `xlrd` is needed for `excel_tool.py` to read legacy `.xls` (OLE2) input; `xlwt` is needed to write `.xls` output. Files with an `.xls` extension but xlsx content (ZIP magic) are read via `openpyxl` without `xlrd`. These are not listed in `requirements.txt`; install them separately if missing.

### Linting

No project-level lint config exists. If `ruff` is installed, lint touched Python files directly:

```
python3 -m ruff check patch_tool.py pr_tool.py file_check_tool.py excel_tool.py mcp_server.py
```

`patch_tool.py` has known pre-existing F841 warnings in `cmd_sync_meta`; they are intentional destructuring assignments.

### Running / testing

Use the built-in help for each tool:

```
python3 patch_tool.py --help
python3 patch_tool.py <subcommand> --help
python3 pr_tool.py --help
python3 file_check_tool.py --help
python3 excel_tool.py --help
```

For MCP, prefer the virtual environment when available:

```
.venv/bin/python mcp_server.py --help
.venv/bin/python mcp_server.py
.venv/bin/python mcp_server.py --transport http --host 127.0.0.1 --port 8000
```

Useful non-destructive validation:

```
python3 -m py_compile patch_tool.py pr_tool.py file_check_tool.py excel_tool.py mcp_server.py
python3 patch_tool.py --help
python3 pr_tool.py --help
python3 file_check_tool.py --help
python3 excel_tool.py --help
```

### Tool notes

- `patch_tool.py check` is the safest patch subcommand for automated testing; it reads commit titles, hash+title lines, or hash-only entries and writes a report. The current default output format is `title|commit_id|status|git_describe|commit_time|lines_changed`, where `lines_changed` is the sum of added and deleted lines for that commit on the checked branch.
- `patch_tool.py check --repos-file repos.json` enables multi-repository lookup. The JSON file must be an array of objects with `name` and `path`, plus optional `branch`; a missing per-repo branch inherits `--branch`, then falls back to that repo's current branch. Multi-repo input may prefix a line with `repo_name<TAB>` to restrict that line to one configured repo; otherwise any configured repo can satisfy the match. Invalid repo/branch entries are logged and skipped while other repos continue.
- `patch_tool.py check --include-repo` changes the text report to `title|repo|commit_id|status|git_describe|commit_time|lines_changed`. Do not feed this 7-column output to `cherry-pick`; keep the default 6-column output for downstream compatibility.
- `patch_tool.py cherry-pick` can block on `input()` when conflicts occur, so avoid the CLI in unattended CI. Use the MCP `cherry_pick` tool for non-interactive automation.
- `patch_tool.py cherry-pick` accepts both the old 5-column `check` output and the current 6-column output with trailing `lines_changed`.
- `patch_tool.py sync-meta` rewrites git history when not in dry-run mode. Always test with `--dry-run` first and do not run destructive history rewrites unless explicitly requested.
- `pr_tool.py` performs live HTTP requests; avoid it when only validating local interfaces. Use `--commits-only` to write only `hash title` commit lines that can be passed directly to `patch_tool.py check`.
- `file_check_tool.py` reads file names from `-i/--input`, matches by exact basename, prints a table, and can write CSV with `--csv`.
- `file_check_tool.py --roots` fully overrides default search roots.
- Without `--roots`, `file_check_tool.py --os-family {auto,generic,debian,rpm}` controls default roots. `auto` reads `/etc/os-release`; `rpm` covers CentOS/RHEL/openEuler-style layouts; `debian` adds Debian multiarch library directories.
- `excel_tool.py INPUT OUTPUT` cleans patch lists: every worksheet is scanned for the `Commit信息` column, entries are split on `4~40-hex-char + semicolon` boundaries into `commit id` / `commit信息` columns (fields after the second semicolon field are dropped with a warning), and commit titles wrapped across consecutive spreadsheet rows are merged back into their record — a row whose `Commit信息` does not start with a `hex;` boundary is a continuation line of the previous record (other columns come from that record's first row). Rows with empty `Commit信息` are removed, dedup keeps the first of `AR编号`+`AR子编号`+`commit信息`, and trailing newlines are stripped from `版本模块`. Input supports `.xls/.xlsx/.xlsm` (detected by file magic, so `.xls`-named xlsx files work). Content is chosen by `-c/--commits`: without it the full cleaned table (all columns); with it only the deduped `12-char-hash` / `commit title` pairs (hashes shorter than 12 chars are skipped). `-d/--dedup` dedups the full output by normalized commit id (lowercase, truncated to 12 chars when longer) + flattened title, keeping the first row per commit. Format is chosen by the OUTPUT extension: `.xlsx/.xlsm/.xls` write an Excel table; `.txt` writes text, one record per line with cells tab-separated and in-cell newlines/tabs flattened to spaces (with `-c` those lines are `12-char-hash    title`, directly usable as patch_tool.py input).

### No build step

There is no build step, no `pyproject.toml`, and no test suite in the repo.
