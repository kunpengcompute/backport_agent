---
name: backport-cli
description: 使用免安装统一 CLI (`python3 backport.py --format json`) 执行补丁合入核查、批量 cherry-pick、作者元信息同步、提交信息厂商格式改写、PR 统计、目标环境文件存在性检索、Excel 补丁清单拆行/导出，以及 RPM Spec 依赖拓扑与包重装编排。
---

# `backport-cli` 统一工作流 Skill

## 核心契约

- **免安装统一入口**：始终优先调用仓库根目录 `python3 <TOOL_REPO>/backport.py`（或已安装的 `backport`），不要再优先调用已废弃的 `mcp_server.py`。
- **结构化输出**：面向 Agent 解析时始终附加 `--format json`。此时 `stdout` 仅输出纯净 JSON，所有进度日志与告警均输出至 `stderr`。
- **显式目标仓库**：跨目录操作目标 Git 仓库时，显式传入 `-C <TARGET_REPO>` 绝对路径，避免依赖当前工作目录。
- **语义退出码**：
  - `0`：执行成功
  - `1`：运行时 / Git / IO / 依赖错误
  - `2`：参数或输入校验错误
  - `3`：非交互 `cherry-pick` 冲突暂停（已自动执行 `git cherry-pick --abort`）

## 高频命令模板

### 1. 核查补丁合入状态（单仓/多仓）
```bash
python3 <TOOL_REPO>/backport.py patch check <INPUT> <OUTPUT> -C <TARGET_REPO> -b <BRANCH> --format json
# 多仓：加 --repos-file <REPOS_JSON>；若下游要喂给 cherry-pick，禁止加 --include-repo
```

### 2. 非交互自动化 Cherry-Pick
```bash
python3 <TOOL_REPO>/backport.py patch cherry-pick <PATCH_FILE> -C <TARGET_REPO> --non-interactive --format json
# 遇冲突自动 abort 并返回码 3，stdout JSON 的 conflict 字段含冲突 hash 与报错详情
```

### 3. 作者元信息同步（必须先 dry-run）
```bash
python3 <TOOL_REPO>/backport.py patch sync-meta <SRC_BRANCH> <BASE..HEAD> -C <TARGET_REPO> --dry-run --format json
# 仅在用户明确确认后移除 --dry-run 执行历史改写
```

### 4. 按来源日志改写提交信息（必须先 dry-run）
```bash
python3 <TOOL_REPO>/backport.py patch rewrite-messages -f <zj|tx|al> -t <TITLES> -o <OE_LOG> [-l <LINUX_LOG>] -C <TARGET_REPO> -n --format json
```

### 5. 多分支最近公共祖先与差异补丁数统计
```bash
python3 <TOOL_REPO>/backport.py branch lca <BRANCH1> <BRANCH2> [BRANCH3 ...] -C <TARGET_REPO> [--pairwise] [--include-merges] --format json
# 主子命令为 common-ancestor（别名 lca / merge-base），纯只读操作，默认排除 merge commit
```

### 6. PR 并发统计与提交提取
```bash
python3 <TOOL_REPO>/backport.py pr stats <URLS_FILE> <OUTPUT> --commits-only --jobs 4 --format json
```

### 7. 目标环境文件存在性检索
```bash
python3 <TOOL_REPO>/backport.py file check -i <NAMES_FILE> [--roots <DIR> ...] [--csv <OUT.csv>] --scanner auto --format json
```

### 8. Excel 补丁清单清洗、拆行与导出
```bash
# 按 hex; 边界清洗拆分为 commit id / commit信息、合并跨行断行标题并去重（支持 .xls/.xlsx/.xlsm）
python3 <TOOL_REPO>/backport.py excel clean <IN.xlsx> <OUT.xlsx|.txt> [-c|--commits] [-d|--dedup] --format json
# 直接导出 '12位hash    title'（可直接喂给 patch check）
python3 <TOOL_REPO>/backport.py excel export-commits <IN.xls|.xlsx> <COMMITS.txt> --format json
python3 <TOOL_REPO>/backport.py excel split <IN.xlsx> <OUT.xlsx> --format json
```

### 9. Spec 依赖拓扑与包重装（默认 dry-run）
```bash
python3 <TOOL_REPO>/backport.py spec topology --config <REPOS_JSON> --out-dir <OUT_DIR> --skip-fetch
python3 <TOOL_REPO>/backport.py reinstall plan --topology <DEPS_JSON> --config <REINSTALL_JSON>
# 未经用户明确许可，禁止为 reinstall 子命令附加 --execute
```

## 安全边界

- **禁止**在未获得用户明确批准前执行会改写 Git 历史的命令（`sync-meta` 非 dry-run、`rewrite-messages` 非 dry-run）、`git push --force`，或带 `--execute` 的 `reinstall` 命令。
- 无人值守流程中调用 `patch cherry-pick` 必须携带 `--non-interactive` 或 `--format json`，避免阻塞在交互式 `input()`。
