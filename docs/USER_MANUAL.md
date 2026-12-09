# `backport_agent` 用户手册

> **版本**：2.0.0（统一 CLI 架构）  
> **适用场景**：Linux 内核/系统软件包补丁回溯核查、批量 cherry-pick、作者元信息与厂商提交规范改写、PR 统计、目标环境文件检索、Excel 补丁清单拆行与导出、RPM Spec 依赖拓扑及包重装编排。

---

## 目录

1. [快速上手（免安装与可选安装）](#1-快速上手免安装与可选安装)
2. [统一命令总览、全局选项与语义退出码](#2-统一命令总览全局选项与语义退出码)
3. [各命令组参数详解与实战示例](#3-各命令组参数详解与实战示例)
   - [3.1 `patch`：补丁核查 / Cherry-Pick / 元信息同步 / 提交信息改写](#31-patch补丁核查--cherry-pick--元信息同步--提交信息改写)
   - [3.2 `branch`：多分支最近公共祖先与差异补丁数统计](#32-branch多分支最近公共祖先与差异补丁数统计)
   - [3.3 `pr`：多平台 PR 统计与提交列表提取](#33-pr多平台-pr-统计与提交列表提取)
   - [3.4 `file`：目标环境文件存在性批量检索](#34-file目标环境文件存在性批量检索)
   - [3.5 `excel`：Excel 拆行与 Commit 列表导出](#35-excel-excel-拆行与-commit-列表导出)
   - [3.6 `spec` 与 `reinstall`：Spec 依赖拓扑与包重装编排](#36-spec-与-reinstallspec-依赖拓扑与包重装编排)
4. [端到端典型工作流](#4-端到端典型工作流)
5. [性能调优与原生加速后端（Linux arm64 / macOS）](#5-性能调优与原生加速后端linux-arm64--macos)
6. [Agent / Skill 集成与演进指南](#6-agent--skill-集成与演进指南)
7. [旧脚本迁移对照表与 MCP 废弃说明](#7-旧脚本迁移对照表与-mcp-废弃说明)
8. [二次开发与架构扩展指南](#8-二次开发与架构扩展指南)

---

## 1. 快速上手（免安装与可选安装）

### 1.1 运行依赖

- **核心零依赖**：仅需 Python 3.9+ 与 `git` CLI，即可开箱运行 `patch`、`pr`、`file`、`spec`、`reinstall` 全部核心能力。
- **可选依赖**：
  - `excel` 命令需要 `openpyxl`（按需延迟加载，未安装时不影响其他命令启动）：
    ```bash
    python3 -m pip install openpyxl
    ```
  - `patch sync-meta` 推荐安装 `git-filter-repo`（未安装时自动回退至内建 `git filter-branch`）。

### 1.2 免安装直接运行（推荐）

无需 `pip install`，克隆仓库后可立即通过以下任一方式运行：

```bash
# 方式 1：根目录脚本直接运行
python3 backport.py --help
./backport.py patch check --help

# 方式 2：模块方式运行
python3 -m backport_agent --help
python3 -m backport_agent file check --help

# 跨目录操作目标仓库（使用绝对路径 + -C）
python3 /path/to/backport_agent/backport.py patch check patches.txt out.txt -C /path/to/linux-kernel
```

### 1.3 可选安装为全局 `backport` 命令

```bash
python3 -m pip install -e .
# 如需同时安装 openpyxl：
python3 -m pip install -e ".[excel]"

backport --help
```

### 1.4 一键部署（openEuler 24.03 LTS SP3 / Ubuntu 24.04 LTS）

仓库提供统一的 OS 级一键部署脚本 [scripts/deploy.sh](../scripts/deploy.sh)，通过 `--os` 参数适配目标发行版（默认 `auto` 自动识别 `/etc/os-release`），自动完成系统依赖安装、隔离 `.venv` 创建、`backport-agent[excel]` 与 `git-filter-repo` 安装、Go 原生加速核心编译、全局 `backport` 软链发布与部署后冒烟自检：

```bash
# 1. 自动识别当前系统并完整部署
./scripts/deploy.sh

# 2. 显式指定 openEuler 24.03 LTS SP3（dnf + RPM 工具链）
./scripts/deploy.sh --os openeuler-24.03

# 3. 显式指定 Ubuntu 24.04 LTS（apt-get + python3-venv，兼容 PEP 668）
./scripts/deploy.sh --os ubuntu-24.04

# 4. 仅预览将执行的全部命令（不修改系统）
./scripts/deploy.sh --os openeuler-24.03 --dry-run

# 5. 极简安装 / 无 sudo 跳过系统包安装
./scripts/deploy.sh --os ubuntu-24.04 --mode minimal --skip-sys-pkgs

# 6. 内网镜像源或纯离线 wheel 包部署
./scripts/deploy.sh --os openeuler-24.03 --pip-index-url https://mirrors.huaweicloud.com/repository/pypi/simple
./scripts/deploy.sh --os ubuntu-24.04 --wheel-dir /opt/wheels --no-native
```

常用参数：`--os {auto,openeuler-24.03,ubuntu-24.04}`、`--mode {full,minimal}`、`--with-excel/--no-excel`、`--with-native/--no-native`、`--with-filter-repo/--no-filter-repo`、`--skip-sys-pkgs`、`--venv-dir`、`--bin-dir`、`--no-link`、`--pip-index-url`、`--wheel-dir`、`--force-os`、`--dry-run`、`--no-verify`。

---

## 2. 统一命令总览、全局选项与语义退出码

### 2.1 命令树

```text
backport [--version] [-v|--verbose] [--format text|json] <group> <subcommand> [options]
├── patch
│   ├── check             核查补丁是否已合入（单仓/多仓、title/hash+title/hash）
│   ├── cherry-pick       批量执行 cherry-pick（支持 --non-interactive 自动化）
│   ├── sync-meta         按参考分支同名提交批量同步作者与作者时间
│   └── rewrite-messages  按 Linux/openEuler 来源日志批量改写厂商格式提交信息
├── branch
│   └── common-ancestor   快速定位多分支最近公共祖先并统计差异补丁数（别名 lca / merge-base）
├── pr
│   └── stats             并发统计 gitee/gitcode.net/gitcode.com/atomgit PR
├── file
│   └── check             按 basename 高效检索系统目录树中的 ko/so/头文件/二进制
├── excel
│   ├── clean             清洗补丁清单（按 hex; 拆分 commit id/commit信息、合并跨行标题、去重）
│   ├── export-commits    从 .xls/.xlsx/.xlsm Commit信息 列导出 '12位hash    title' 补丁列表
│   └── split             [兼容] 原位按 Commit信息 列换行符展开工作簿行
├── spec
│   └── topology          提取 RPM Spec 仓库安装依赖拓扑并生成报告
└── reinstall
    ├── plan              基于依赖拓扑规划并执行包卸载重装
    ├── json              根据包名与升级包目录生成 reinstall JSON
    ├── txt-to-json       将易读 TXT 输入转换为 reinstall JSON 输入
    ├── iso               基于挂载 ISO 源生成并执行重装计划
    ├── apply             预览或执行 reinstall JSON 动作
    └── source            基于已配置系统源生成并执行重装计划
```

### 2.2 全局选项与输出契约

| 选项 | 说明 |
| :--- | :--- |
| `-v, --verbose` | 输出详细调试日志（**全部输出到 `stderr`**，绝不污染 `stdout`） |
| `--format {text,json}` | 输出格式。设置为 `json` 时，`stdout` 仅输出纯净 UTF-8 JSON，可直接管道给 `jq` 或由 Agent Skill 解析 |
| `--version` | 打印工具版本号 |

> 全局选项可放在 `<group>` 之前，也可放在 `<subcommand>` 之后（例如 `python3 backport.py --format json patch check ...` 与 `python3 backport.py patch check ... --format json` 等价）。

### 2.3 语义化退出码

| 退出码 | 含义 | 典型场景 |
| :---: | :--- | :--- |
| `0` | 成功 | 命令正常完成 |
| `1` | 运行时 / Git / IO / 依赖错误 | Git 命令失败、文件读写失败、缺少 `openpyxl` 或 `git-filter-repo` |
| `2` | 参数或输入校验错误 | 参数缺失/非法、输入文件不存在或为空、`repos.json` 格式错误 |
| `3` | 非交互 `cherry-pick` 冲突暂停 | 启用 `--non-interactive` 或 `--format json` 时触发冲突并已自动 `cherry-pick --abort` |

---

## 3. 各命令组参数详解与实战示例

### 3.1 `patch`：补丁核查 / Cherry-Pick / 元信息同步 / 提交信息改写

#### `patch check`

核查输入列表中的提交是否已合入目标分支，默认输出 6 列报告 `title|commit_id|status|git_describe|commit_time|lines_changed`（按 `git describe` 合入序排序）。

```bash
# 单仓库核查并输出 JSON 摘要
python3 backport.py patch check patches.txt report.txt -C /path/to/kernel -b OLK-6.6 --format json

# 保持输入顺序、输出 40 位完整 hash
python3 backport.py patch check patches.txt report.txt -C /path/to/kernel -l --no-sort

# 多仓库核查（repos.json 为 [{"name","path","branch?"}] 数组）
python3 backport.py patch check patches.txt report.txt --repos-file repos.json --include-repo
```

> **下游兼容提示**：需要把 `check` 结果直接喂给 `cherry-pick` 时，请保持默认 6 列输出，**不要**加 `--include-repo`（7 列）。

#### `patch cherry-pick`

同时兼容 `hash [title]`、旧 5 列和当前 6 列 `check` 输出（`status=N` 自动跳过）。

```bash
# 交互模式（冲突时暂停，手工解决后按 Enter 自动 --continue）
python3 backport.py patch cherry-pick report.txt -C /path/to/kernel -o cp.log

# 无人值守 / Skill / CI 自动化模式（冲突自动 --abort 并以退出码 3 返回结构化 JSON）
python3 backport.py patch cherry-pick report.txt -C /path/to/kernel --non-interactive --format json

# 从第 15 个有效提交断点续跑，不加 --signoff
python3 backport.py patch cherry-pick report.txt 15 -C /path/to/kernel -n --non-interactive
```

#### `patch sync-meta`

参考另一分支同名提交的作者姓名、邮箱和作者时间，批量刷新当前分支指定提交范围（不改提交者信息）。内部已采用批量 `git log --no-walk` 获取原元信息，彻底消除 `N+1` 子进程开销。

```bash
# 务必先 dry-run 预览变更！
python3 backport.py patch sync-meta OLK-6.6 base_commit..HEAD -C /path/to/kernel --dry-run --format json

# 确认无误后执行改写（auto 优先 git-filter-repo，缺失时回退 filter-branch）
python3 backport.py patch sync-meta OLK-6.6 base_commit..HEAD -C /path/to/kernel --backend auto
```

> **安全警示**：非 `--dry-run` 模式会重写 Git 历史，请先确认工作区干净并在预览后执行。

#### `patch rewrite-messages`

按 `title` 精确匹配 Linux / openEuler 来源日志，批量按厂商规范改写提交信息（支持 `zj` 字节、`tx` 腾讯、`al` 阿里；支持精确配对的 `Revert "<title>"` 消歧）。

```bash
# 导出参考日志（保持默认从新到旧顺序）
git -C /path/to/linux log --oneline --no-abbrev-commit > linux.log
git -C /path/to/openEuler log --oneline --no-abbrev-commit > openEuler.log

# 先 dry-run 预览计划（-n / --dry-run）
python3 backport.py patch rewrite-messages \
  -f tx -t titles.txt -l linux.log -o openEuler.log \
  -C /path/to/target_repo -n --format json

# 确认后在指定范围内改写（支持自定义 --anbz / --signoff-line / --downstream-prefix）
python3 backport.py patch rewrite-messages \
  -f al -t titles.txt -l linux.log -o openEuler.log \
  -C /path/to/target_repo -R base_commit..HEAD --anbz "ANBZ: #12345"
```

---

### 3.2 `branch`：多分支最近公共祖先与差异补丁数统计

快速定位当前或指定 Git 仓库中任意 2 个及以上分支（或 tag/commit 引用）的全局最近公共祖先（内部采用 `git merge-base --octopus --all` 保证多分支共同祖先语义正确），并统计各分支距公共祖先补丁数（`ahead_patches`）、分支独占补丁数（`unique_patches`）与去重总差异补丁数（`total_divergent_patches`）。

- 默认采用 `--no-merges`（仅统计实际补丁提交），传入 `--include-merges` 可将 merge 提交计入。
- 支持短别名 `lca` 与 `merge-base`，3 个及以上分支时可加 `--pairwise` 查看两两分支的局部公共祖先与双向差异数。

```bash
# 快速查看两个分支的最近公共祖先与差异补丁数
python3 backport.py branch lca main OLK-6.6 -C /path/to/kernel

# 同时比较 3+ 分支并附加两两局部祖先与 JSON 输出
python3 backport.py branch common-ancestor main OLK-6.6 feature/dev -C /path/to/kernel --pairwise --format json

# 统计含 merge commit 的全部差异提交并显示 40 位完整 hash
python3 backport.py branch merge-base main OLK-6.6 -C /path/to/kernel --include-merges -l
```

---

### 3.3 `pr`：多平台 PR 统计与提交列表提取

支持 `gitee.com`、`gitcode.net`、`gitcode.com`、`atomgit.com`。内置并发线程池（`--jobs`，默认 4），严格保持输入 URL 顺序输出。

- 私有仓库或限流场景可配置环境变量：`GITEE_TOKEN`（gitee）、`GITCODE_TOKEN`（gitcode.net / gitcode.com / atomgit）。

```bash
# 并发统计 PR 提交数与变更行数
python3 backport.py pr stats pr_urls.txt pr_report.txt --jobs 6 --timeout 20 --format json

# 仅导出 'hash title' 列表，直接对接 patch check
python3 backport.py pr stats pr_urls.txt commits.txt --commits-only --jobs 4
```

---

### 3.4 `file`：目标环境文件存在性批量检索

按精确 `basename` 检索系统目录树中的 `.ko` / `.so` / 头文件（`.h`/`.c` 自动优先加入内核开发包目录）及二进制文件。

- 相比旧实现，标准库引擎已改为 `os.scandir` + 目标名实时过滤（内存占用降低 >99%），并可通过 `--scanner auto|native|python` 透明启用 Go 原生并发扫描器。

```bash
# 自动识别系统发行版（rpm / debian / generic）并输出表格 + CSV
python3 backport.py file check -i files.txt --csv result.csv

# 指定自定义搜索目录并输出 JSON
python3 backport.py file check -i files.txt --roots /lib/modules /usr/lib64 --format json

# 强制使用原生加速器或纯 Python 引擎
python3 backport.py file check -i files.txt --roots /usr/lib64 --scanner native
python3 backport.py file check -i files.txt --roots /usr/lib64 --scanner python
```

---

### 3.5 `excel`：补丁清单清洗、Commit 列表导出与拆行

`openpyxl`（以及读写旧版 OLE2 `.xls` 所需的 `xlrd`/`xlwt`）均严格延迟加载，仅在实际执行 `excel` 子命令时导入。

- **`excel clean`**：支持 `.xls`/`.xlsx`/`.xlsm` 输入（按文件头魔数自动识别，`.xls` 扩展名实为 xlsx 内容无需 `xlrd`）；按 `4~40位hex+分号` 边界将 `Commit信息` 拆为 `commit id` / `commit信息` 两列，跨表格行断行标题自动并入上一条记录，删除空 `Commit信息` 行并按 `AR编号`+`AR子编号`+`commit信息` 去重，去除 `版本模块` 尾部换行。
  - `-c/--commits`：只输出去重后的 `12位hash` / 标题两列（不足 12 位 hash 跳过）；
  - `-d/--dedup`：全量输出额外按 `commit id` + 标题去重（保留首条）；
  - 输出格式由 `OUTPUT` 扩展名决定：`.xlsx`/`.xlsm`/`.xls` 为 Excel 表格，`.txt` 为文本（加 `-c` 时为 `12位hash    title`，可直接喂给 `patch check`）。

```bash
# 全量清洗导出为 Excel / 制表符文本（可选 -d 按 commit 去重）
python3 backport.py excel clean input.xls output.xlsx
python3 backport.py excel clean input.xlsx output.xlsx -d

# 仅导出去重 commit 两列（.txt 可直接作为 patch check 输入）
python3 backport.py excel clean input.xlsx commits.txt -c --format json
python3 backport.py excel clean input.xlsx commits.xlsx -c

# 兼容命令：直接导出 commit 列表 / 原位保留样式拆行
python3 backport.py excel export-commits input.xlsx commits.txt --format json
python3 backport.py excel split input.xlsx output.xlsx --log-interval 5000
```

---

### 3.6 `spec` 与 `reinstall`：Spec 依赖拓扑与包重装编排

已将仓库内 `src/specdeps/` 工具链统一收编至 `spec` 和 `reinstall` 命令组（免安装直接可用）：

```bash
# 提取 RPM spec 依赖拓扑
python3 backport.py spec topology --config config/repos.json --out-dir out --skip-fetch

# 基于拓扑预览重装命令（默认 dry-run；加 --execute 才实际执行）
python3 backport.py reinstall plan --topology out/dependencies.json --config config/reinstall.example.json

# 其他重装编排子命令（均可附加 --help 查看完整参数）
python3 backport.py reinstall txt-to-json --input reinstall.example.txt --out config/reinstall-input.json
python3 backport.py reinstall json --input config/reinstall-input.json --out out/reinstall.json
python3 backport.py reinstall iso --input reinstall.iso.example.txt --source /mnt/iso --out out/reinstall.json
python3 backport.py reinstall source --input reinstall.iso.example.txt --manager dnf --out out/reinstall.json
python3 backport.py reinstall apply --input out/reinstall.json
```

---

## 4. 端到端典型工作流

### 场景 A：Excel 清单 → 合入核查 → 自动化 Cherry-Pick → 作者元信息同步

```bash
# 1. 从 Excel 导出待回溯补丁列表
python3 backport.py excel export-commits patches.xlsx commits.txt

# 2. 在上游/参考仓库中核查已合入状态并按 describe 合入序排序
python3 backport.py patch check commits.txt checked.txt -C /data/linux -b OLK-6.6

# 3. 切换到目标分支，以非交互模式批量 cherry-pick（遇冲突自动 abort 并返回码 3）
python3 backport.py patch cherry-pick checked.txt -C /data/linux --non-interactive -o cp.log

# 4. 同步作者与作者时间（先 dry-run 核对，再执行）
python3 backport.py patch sync-meta OLK-6.6 base..HEAD -C /data/linux --dry-run
python3 backport.py patch sync-meta OLK-6.6 base..HEAD -C /data/linux
```

### 场景 B：PR 链接清单 → 提取提交 → 目标仓库核查

```bash
python3 backport.py pr stats prs.txt pr_commits.txt --commits-only --jobs 6
python3 backport.py patch check pr_commits.txt pr_checked.txt -C /data/linux --format json
```

---

## 5. 性能调优与原生加速后端（Linux arm64 / macOS）

### 5.1 Python / Git 热路径优化

- **按需延迟加载**：`LazyCommandRegistry` 在启动与 `--help` 时不加载业务模块和重依赖（`openpyxl` / `mcp` / `specdeps`）。
- **`patch check`**：将批量元数据查询从 3 次 `git` 子进程压缩为 2 次（合并 `%ct`/`%ci` 与 `--numstat`），并用排序二分查找消除 `O(N²)` 短 hash 反查；超长列表自动分块避免 `ARG_MAX`。
- **`patch sync-meta`**：一次 `git log --no-walk` 批量拉取范围内作者信息，彻底消除 `N+1` 次 `git log -1` fork。
- **`file check`**：基于 `os.scandir` + `target_names` 实时剪枝，不将无关系统文件存入内存。
- **`pr stats`**：通过 `--jobs N` 并发拉取多条 PR 并严格保序。

### 5.2 Go 静态原生加速核心（`native/backport-core/`）

针对 **Linux arm64（鲲鹏等 ARM64 服务器）** 与大目录/超大内核日志场景，仓库提供零外部依赖的 Go 静态原生加速核心 `backport-core`，支持以下加速能力：
- `scan-files`：多核 Goroutine 并发目录树检索与目标名过滤（供 `file check` 自动调用）。
- `parse-git-log`：流式大缓冲高速解析百万行 Linux/openEuler `git log`（供 `patch rewrite-messages` 自动调用）。

#### 构建静态单文件二进制（零 glibc 依赖）

```bash
# 默认构建 linux-arm64 + 本机平台二进制，输出到 native/bin/
./native/backport-core/build.sh

# 仅交叉编译 Linux arm64（可在 macOS 或 x86_64 Linux 上一键产出）
./native/backport-core/build.sh linux-arm64

# 全平台构建（linux-arm64, linux-amd64, darwin-arm64）
./native/backport-core/build.sh all
```

#### 运行时自动探测与降级顺序

1. 环境变量 `BACKPORT_CORE_BIN` 指定的路径
2. `native/bin/backport-core-<os>-<arch>`（例如 `native/bin/backport-core-linux-arm64`）
3. `native/bin/backport-core`
4. 系统 `PATH` 中的 `backport-core`
5. 若均不存在，自动无缝降级至优化后的纯 Python 标准库实现，零报错、免安装可用。

---

## 6. Agent / Skill 集成与演进指南

本项目已将 **统一 CLI（`--format json`）+ 项目 Skill** 确立为面向 AI Agent 的首选交互契约：

- 预置项目基础 Skill：[`.agents/skills/backport-cli/SKILL.md`](../.agents/skills/backport-cli/SKILL.md)
- Agent 调用最佳实践：
  1. 始终传 `--format json` 获取纯净 `stdout` JSON，日志与告警自动隔离在 `stderr`。
  2. 自动化 `cherry-pick` 始终使用 `--non-interactive`（或在 `--format json` 下自动生效），通过退出码 `3` 与 `conflict` 字段决定后续冲突修复动作。
  3. 所有改写 Git 历史的操作（`sync-meta`、`rewrite-messages`）与包变更操作（`reinstall`）必须先执行 `--dry-run` / 默认预览并经人工确认后再落盘。

---

## 7. 旧脚本迁移对照表与 MCP 废弃说明

### 7.1 旧入口兼容壳对照表

所有根目录旧脚本均已精简为**零额外开销的薄兼容壳**，既有脚本命令和 Python `import` 均保持向后兼容，建议新流程统一迁移至 `backport.py`：

| 旧脚本命令 | 统一 CLI 命令 |
| :--- | :--- |
| `python3 patch_tool.py -C REPO check ...` | `python3 backport.py patch check ... -C REPO` |
| `python3 patch_tool.py -C REPO cherry-pick ...` | `python3 backport.py patch cherry-pick ... -C REPO` |
| `python3 patch_tool.py -C REPO sync-meta ...` | `python3 backport.py patch sync-meta ... -C REPO` |
| `python3 rewrite_commit_messages.py -f zj ...` | `python3 backport.py patch rewrite-messages -f zj ...` |
| `python3 pr_tool.py INPUT OUTPUT ...` | `python3 backport.py pr stats INPUT OUTPUT ...` |
| `python3 file_check_tool.py -i INPUT ...` | `python3 backport.py file check -i INPUT ...` |
| `python3 excel_tool.py INPUT OUTPUT [-c] [-d]` | `python3 backport.py excel clean INPUT OUTPUT [-c] [-d]` |
| `python3 excel_tool.py export-commits INPUT OUTPUT` | `python3 backport.py excel export-commits INPUT OUTPUT` |
| `specdeps ...` | `python3 backport.py spec topology ...` |
| `specdeps-reinstall ...` | `python3 backport.py reinstall plan ...` |
| `specdeps-reinstall-json / txt-to-json / iso / apply / source` | `python3 backport.py reinstall <json\|txt-to-json\|iso\|apply\|source> ...` |

### 7.2 `mcp_server.py` 废弃说明

`mcp_server.py` 现已正式标记为 **`[DEPRECATED]`**：
- 已冻结新工具开发，启动时会向 `stderr` 输出废弃提示并触发 `DeprecationWarning`。
- 内部转发至 `BackportFacade`，仅作既有客户端过渡兼容。
- 后续所有 Agent 集成均围绕统一 CLI `--format json` 契约与 `.agents/skills/` 演进。

---

## 8. 二次开发与架构扩展指南

项目采用清晰的分层架构：

```text
backport.py / backport_agent/__main__.py (极薄入口)
  └── backport_agent/cli/         (LazyCommandRegistry + BaseCommand + Formatters)
        └── backport_agent/services/facade.py  (BackportFacade 懒属性聚合)
              ├── services/patch/  (PatchService, MessageRewriteService, HistoryRewriter 策略)
              ├── services/pr/     (PRService, PRProviderRegistry 策略)
              ├── services/file_check/ (FileCheckService, OSRootStrategy)
              ├── services/excel/  (ExcelService, 懒加载 openpyxl)
              └── services/spec/   (SpecDepsService 桥接 src/specdeps)
                    └── backport_agent/infra/  (GitClient, HttpClient, FileScannerBackend, GitIndexBackend)
                          └── native/backport-core/  (可选 Go 静态原生加速核心)
```

### 8.1 新增命令组

1. 在 `backport_agent/services/` 下实现领域服务，并在 `BackportFacade` 添加对应 `@property` 懒属性。
2. 在 `backport_agent/cli/commands/` 新增 `<group>_cmd.py`，继承 `BaseCommand` 并导出 `build_group() -> CommandGroup`。
3. 在 `backport_agent/cli/app.py` 的 `create_default_registry()` 中增加一行 `registry.register("<group>", ...)`（按模块路径字符串懒注册，零启动损耗）。

### 8.2 新增 PR 托管平台（开闭原则）

继承 `backport_agent.services.pr.providers.PRProvider`（或直接实例化 `RestV5PRProvider`），在 `create_default_pr_registry()` 或运行时调用 `service.registry.register(MyProvider())` 即可，无需改动 `PRService` 与 CLI。

### 8.3 新增或替换原生加速语言后端（Rust / C / Go）

只需实现 `FileScannerBackend` 或 `GitIndexBackend`，或编译任意语言产出遵循相同 stdin/stdout JSON 协议的 `backport-core-<os>-<arch>` 放到 `native/bin/` 下（例如 Rust `aarch64-unknown-linux-musl` 静态二进制），Python 编排层无需任何修改即可自动发现并调用。
