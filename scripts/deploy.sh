#!/usr/bin/env bash
# backport_agent 一键部署脚本
# 支持通过 --os 参数适配 openEuler 24.03 LTS SP3 与 Ubuntu 24.04 LTS（亦支持 auto 自动识别）
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OS_RELEASE_FILE="${BACKPORT_OS_RELEASE_FILE:-/etc/os-release}"

# 默认配置
TARGET_OS="auto"
DEPLOY_MODE="full"
WITH_EXCEL=""
WITH_NATIVE=""
WITH_FILTER_REPO=""
SKIP_SYS_PKGS=0
VENV_DIR="${ROOT_DIR}/.venv"
BIN_DIR=""
NO_LINK=0
PIP_INDEX_URL=""
WHEEL_DIR=""
DRY_RUN=0
FORCE_OS=0
NO_VERIFY=0

# 检测结果
DETECTED_OS_ID=""
DETECTED_OS_VERSION=""
DETECTED_OS_PRETTY=""
RESOLVED_OS=""

usage() {
  cat <<'EOF'
用法:
  ./scripts/deploy.sh [选项]

面向 openEuler 24.03 LTS SP3 与 Ubuntu 24.04 LTS 的统一一键部署脚本。
通过 --os 参数指定目标系统（默认 auto 自动识别 /etc/os-release）。

目标系统选项:
  --os TARGET             指定目标系统，支持：
                            auto              自动识别当前系统（默认）
                            openeuler-24.03   openEuler 24.03 LTS SP3（别名: openeuler, openeuler-24.03-sp3）
                            ubuntu-24.04      Ubuntu 24.04 LTS（别名: ubuntu）
  --force-os              跳过严格发行版版本校验（用于近似衍生版或容器）

部署档位与组件开关:
  --mode {full,minimal}   部署档位（默认 full）：
                            full     核心 CLI + openpyxl([excel]) + git-filter-repo + Go 原生加速核心
                            minimal  仅基础系统依赖与核心零依赖 CLI
  --with-excel            启用 openpyxl（Excel 拆行与导出）
  --no-excel              禁用 openpyxl
  --with-native           启用 Go 静态原生加速核心（native/backport-core）编译
  --no-native             禁用原生加速核心编译（运行时自动使用 Python 标准库）
  --with-filter-repo      启用 git-filter-repo 安装
  --no-filter-repo        禁用 git-filter-repo 安装

环境与网络选项:
  --skip-sys-pkgs         跳过 dnf / apt-get 系统包安装（适合无 sudo 或已预装环境）
  --venv-dir PATH         指定 Python 虚拟环境路径（默认: <repo>/.venv）
  --bin-dir PATH          全局 backport 软链目录（root 默认 /usr/local/bin，普通用户默认 ~/.local/bin）
  --no-link               不创建全局 backport 命令软链
  --pip-index-url URL     指定 PyPI 镜像源（例如内网或国内镜像）
  --wheel-dir DIR         纯离线模式：从本地目录加载 wheel 包（--no-index --find-links）
  --dry-run               仅打印将执行的全部命令，不实际修改系统
  --no-verify             跳过部署完成后的冒烟自检
  -h, --help              显示本帮助信息

常用示例:
  # 1. 自动识别系统并完整部署
  ./scripts/deploy.sh

  # 2. openEuler 24.03 LTS SP3 一键部署
  ./scripts/deploy.sh --os openeuler-24.03

  # 3. Ubuntu 24.04 LTS 一键部署
  ./scripts/deploy.sh --os ubuntu-24.04

  # 4. 极简部署 / 无 sudo 跳过系统包安装
  ./scripts/deploy.sh --os openeuler-24.03 --mode minimal --skip-sys-pkgs

  # 5. 内网离线 wheel 部署并先预览
  ./scripts/deploy.sh --os ubuntu-24.04 --wheel-dir /opt/wheels --dry-run
EOF
}

log_info() {
  printf '[deploy] %s\n' "$*"
}

log_warn() {
  printf '[deploy][WARN] %s\n' "$*" >&2
}

log_err() {
  printf '[deploy][ERROR] %s\n' "$*" >&2
}

die() {
  log_err "$@"
  exit 1
}

quote_cmd() {
  local out=""
  local arg=""
  for arg in "$@"; do
    out+="$(printf '%q ' "$arg")"
  done
  printf '%s' "${out% }"
}

run_cmd() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[DRY-RUN] %s\n' "$(quote_cmd "$@")"
    return 0
  fi
  log_info "执行: $(quote_cmd "$@")"
  "$@"
}

run_privileged() {
  if [[ "$(id -u)" -eq 0 ]]; then
    run_cmd "$@"
  elif command -v sudo >/dev/null 2>&1; then
    run_cmd sudo "$@"
  elif [[ "$DRY_RUN" -eq 1 ]]; then
    run_cmd sudo "$@"
  else
    die "需要 root 或 sudo 权限执行系统包安装：$(quote_cmd "$@")（如无权限可加 --skip-sys-pkgs）"
  fi
}

to_lower() {
  printf '%s' "$1" | tr '[:upper:]' '[:lower:]'
}

normalize_os_target() {
  local raw
  raw="$(to_lower "$1")"
  case "$raw" in
    auto)
      printf 'auto'
      ;;
    openeuler|openeuler-24.03|openeuler24.03|openeuler-24.03-sp3|openeuler-24.03-lts-sp3)
      printf 'openeuler-24.03'
      ;;
    ubuntu|ubuntu-24.04|ubuntu24.04|ubuntu-24.04-lts)
      printf 'ubuntu-24.04'
      ;;
    *)
      return 1
      ;;
  esac
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --os)
        [[ $# -ge 2 ]] || die "--os 缺少参数值"
        TARGET_OS="$(normalize_os_target "$2")" || die "不支持的 --os 参数: $2（可选: auto, openeuler-24.03, ubuntu-24.04）"
        shift 2
        ;;
      --os=*)
        local val="${1#*=}"
        TARGET_OS="$(normalize_os_target "$val")" || die "不支持的 --os 参数: $val（可选: auto, openeuler-24.03, ubuntu-24.04）"
        shift
        ;;
      --mode)
        [[ $# -ge 2 ]] || die "--mode 缺少参数值"
        DEPLOY_MODE="$2"
        [[ "$DEPLOY_MODE" == "full" || "$DEPLOY_MODE" == "minimal" ]] || die "不支持的 --mode: $DEPLOY_MODE（可选: full, minimal）"
        shift 2
        ;;
      --mode=*)
        DEPLOY_MODE="${1#*=}"
        [[ "$DEPLOY_MODE" == "full" || "$DEPLOY_MODE" == "minimal" ]] || die "不支持的 --mode: $DEPLOY_MODE（可选: full, minimal）"
        shift
        ;;
      --with-excel)
        WITH_EXCEL=1
        shift
        ;;
      --no-excel)
        WITH_EXCEL=0
        shift
        ;;
      --with-native)
        WITH_NATIVE=1
        shift
        ;;
      --no-native)
        WITH_NATIVE=0
        shift
        ;;
      --with-filter-repo)
        WITH_FILTER_REPO=1
        shift
        ;;
      --no-filter-repo)
        WITH_FILTER_REPO=0
        shift
        ;;
      --skip-sys-pkgs)
        SKIP_SYS_PKGS=1
        shift
        ;;
      --venv-dir)
        [[ $# -ge 2 ]] || die "--venv-dir 缺少路径"
        VENV_DIR="$2"
        shift 2
        ;;
      --venv-dir=*)
        VENV_DIR="${1#*=}"
        shift
        ;;
      --bin-dir)
        [[ $# -ge 2 ]] || die "--bin-dir 缺少路径"
        BIN_DIR="$2"
        shift 2
        ;;
      --bin-dir=*)
        BIN_DIR="${1#*=}"
        shift
        ;;
      --no-link)
        NO_LINK=1
        shift
        ;;
      --pip-index-url)
        [[ $# -ge 2 ]] || die "--pip-index-url 缺少 URL"
        PIP_INDEX_URL="$2"
        shift 2
        ;;
      --pip-index-url=*)
        PIP_INDEX_URL="${1#*=}"
        shift
        ;;
      --wheel-dir)
        [[ $# -ge 2 ]] || die "--wheel-dir 缺少目录路径"
        WHEEL_DIR="$2"
        shift 2
        ;;
      --wheel-dir=*)
        WHEEL_DIR="${1#*=}"
        shift
        ;;
      --dry-run)
        DRY_RUN=1
        shift
        ;;
      --force-os)
        FORCE_OS=1
        shift
        ;;
      --no-verify)
        NO_VERIFY=1
        shift
        ;;
      -h|--help)
        usage
        exit 0
        ;;
      *)
        die "未知参数: $1（运行 $0 --help 查看用法）"
        ;;
    esac
  done

  # 根据 mode 补全组件默认值
  if [[ "$DEPLOY_MODE" == "full" ]]; then
    [[ -n "$WITH_EXCEL" ]] || WITH_EXCEL=1
    [[ -n "$WITH_NATIVE" ]] || WITH_NATIVE=1
    [[ -n "$WITH_FILTER_REPO" ]] || WITH_FILTER_REPO=1
  else
    [[ -n "$WITH_EXCEL" ]] || WITH_EXCEL=0
    [[ -n "$WITH_NATIVE" ]] || WITH_NATIVE=0
    [[ -n "$WITH_FILTER_REPO" ]] || WITH_FILTER_REPO=0
  fi

  if [[ -z "$BIN_DIR" ]]; then
    if [[ "$(id -u)" -eq 0 ]]; then
      BIN_DIR="/usr/local/bin"
    else
      BIN_DIR="${HOME}/.local/bin"
    fi
  fi
}

read_os_release() {
  DETECTED_OS_ID=""
  DETECTED_OS_VERSION=""
  DETECTED_OS_PRETTY=""
  if [[ ! -r "$OS_RELEASE_FILE" ]]; then
    return 0
  fi

  local line="" key="" val=""
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ -n "$line" && "$line" != \#* && "$line" == *=* ]] || continue
    key="${line%%=*}"
    val="${line#*=}"
    val="${val#\"}"
    val="${val%\"}"
    val="${val#\'}"
    val="${val%\'}"
    case "$key" in
      ID) DETECTED_OS_ID="$(to_lower "$val")" ;;
      VERSION_ID) DETECTED_OS_VERSION="$val" ;;
      PRETTY_NAME) DETECTED_OS_PRETTY="$val" ;;
    esac
  done < "$OS_RELEASE_FILE"
}

resolve_and_validate_os() {
  read_os_release

  if [[ "$TARGET_OS" == "auto" ]]; then
    if [[ "$DETECTED_OS_ID" == "openeuler" && "$DETECTED_OS_VERSION" == 24.03* ]]; then
      RESOLVED_OS="openeuler-24.03"
    elif [[ "$DETECTED_OS_ID" == "ubuntu" && "$DETECTED_OS_VERSION" == "24.04" ]]; then
      RESOLVED_OS="ubuntu-24.04"
    else
      die "无法自动匹配受支持系统（当前检测到: ID='${DETECTED_OS_ID:-unknown}', VERSION_ID='${DETECTED_OS_VERSION:-unknown}'）。请显式传入 --os openeuler-24.03 或 --os ubuntu-24.04（非匹配主机请配合 --force-os 或 --dry-run）。"
    fi
  else
    RESOLVED_OS="$TARGET_OS"
    local mismatch=0
    if [[ "$RESOLVED_OS" == "openeuler-24.03" ]]; then
      if [[ "$DETECTED_OS_ID" != "openeuler" || "$DETECTED_OS_VERSION" != 24.03* ]]; then
        mismatch=1
      fi
    elif [[ "$RESOLVED_OS" == "ubuntu-24.04" ]]; then
      if [[ "$DETECTED_OS_ID" != "ubuntu" || "$DETECTED_OS_VERSION" != "24.04" ]]; then
        mismatch=1
      fi
    fi

    if [[ "$mismatch" -eq 1 ]]; then
      if [[ "$DRY_RUN" -eq 1 || "$FORCE_OS" -eq 1 || "$SKIP_SYS_PKGS" -eq 1 ]]; then
        log_warn "当前主机 (${DETECTED_OS_PRETTY:-${DETECTED_OS_ID:-unknown} ${DETECTED_OS_VERSION:-}}) 与目标 --os ${RESOLVED_OS} 不一致，继续执行。"
      else
        die "当前主机 (${DETECTED_OS_PRETTY:-${DETECTED_OS_ID:-unknown} ${DETECTED_OS_VERSION:-}}) 与目标 --os ${RESOLVED_OS} 不匹配。如确认强制执行请加 --force-os，或加 --dry-run 预览。"
      fi
    fi
  fi

  if [[ "$RESOLVED_OS" == "openeuler-24.03" && -n "$DETECTED_OS_PRETTY" && "$DETECTED_OS_PRETTY" != *"SP3"* ]]; then
    log_warn "检测到 openEuler 24.03，但 PRETTY_NAME 未包含 SP3（当前: ${DETECTED_OS_PRETTY}），将继续按 openEuler 24.03 LTS SP3 流程部署。"
  fi
}

install_sys_pkgs_openeuler() {
  local pkgs=(git python3 python3-pip rpm rpm-build ca-certificates tar gzip)
  if [[ "$WITH_NATIVE" -eq 1 ]] && { [[ "$DRY_RUN" -eq 1 ]] || ! command -v go >/dev/null 2>&1; }; then
    pkgs+=(golang)
  fi

  log_info "安装 openEuler 24.03 LTS SP3 系统依赖..."
  run_privileged dnf install -y "${pkgs[@]}"

  if [[ "$WITH_FILTER_REPO" -eq 1 ]]; then
    if [[ "$DRY_RUN" -eq 1 ]]; then
      printf '[DRY-RUN] # 如 dnf 源包含 git-filter-repo 将优先通过 dnf 安装，否则回退至 .venv pip 安装\n'
      run_privileged dnf install -y git-filter-repo
    else
      if ! command -v git-filter-repo >/dev/null 2>&1; then
        if ! run_privileged dnf install -y git-filter-repo >/dev/null 2>&1; then
          log_warn "dnf 源未提供 git-filter-repo，将在 .venv 中通过 pip 安装。"
        fi
      fi
    fi
  fi
}

install_sys_pkgs_ubuntu() {
  local pkgs=(git python3 python3-venv python3-pip dpkg ca-certificates)
  if [[ "$WITH_NATIVE" -eq 1 ]] && { [[ "$DRY_RUN" -eq 1 ]] || ! command -v go >/dev/null 2>&1; }; then
    pkgs+=(golang-go)
  fi
  if [[ "$WITH_FILTER_REPO" -eq 1 ]]; then
    pkgs+=(git-filter-repo)
  fi

  log_info "安装 Ubuntu 24.04 LTS 系统依赖（含 python3-venv 以适配 PEP 668）..."
  run_privileged env DEBIAN_FRONTEND=noninteractive apt-get update
  run_privileged env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${pkgs[@]}"
}

install_system_packages() {
  if [[ "$SKIP_SYS_PKGS" -eq 1 ]]; then
    log_info "已指定 --skip-sys-pkgs，跳过系统包安装。"
    return 0
  fi

  case "$RESOLVED_OS" in
    openeuler-24.03)
      install_sys_pkgs_openeuler
      ;;
    ubuntu-24.04)
      install_sys_pkgs_ubuntu
      ;;
    *)
      die "内部错误: 未知目标系统 ${RESOLVED_OS}"
      ;;
  esac
}

install_python_env() {
  local python_bin="${PYTHON:-python3}"
  if [[ "$DRY_RUN" -eq 0 ]] && ! command -v "$python_bin" >/dev/null 2>&1; then
    die "未找到 ${python_bin}，请先安装 Python 3.9+ 或移除 --skip-sys-pkgs"
  fi

  log_info "创建/复用隔离虚拟环境: ${VENV_DIR}"
  run_cmd "$python_bin" -m venv "$VENV_DIR"

  local venv_python="${VENV_DIR}/bin/python"
  local pip_common=()
  if [[ -n "$WHEEL_DIR" ]]; then
    if [[ "$DRY_RUN" -eq 0 && ! -d "$WHEEL_DIR" ]]; then
      die "离线 wheel 目录不存在: ${WHEEL_DIR}"
    fi
    pip_common+=(--no-index --find-links "$WHEEL_DIR")
  elif [[ -n "$PIP_INDEX_URL" ]]; then
    pip_common+=(-i "$PIP_INDEX_URL")
  fi

  local pkg_spec="${ROOT_DIR}"
  if [[ "$WITH_EXCEL" -eq 1 ]]; then
    pkg_spec="${ROOT_DIR}[excel]"
  fi

  if [[ -n "$WHEEL_DIR" ]]; then
    log_info "离线安装 backport_agent (${pkg_spec})..."
    run_cmd "$venv_python" -m pip install ${pip_common[@]+"${pip_common[@]}"} --no-build-isolation -e "$pkg_spec"
  else
    log_info "安装 backport_agent (${pkg_spec})..."
    run_cmd "$venv_python" -m pip install ${pip_common[@]+"${pip_common[@]}"} -e "$pkg_spec"
  fi

  # openEuler 场景或 --skip-sys-pkgs 下若系统无 git-filter-repo，则回退装入 .venv
  if [[ "$WITH_FILTER_REPO" -eq 1 ]]; then
    if [[ "$DRY_RUN" -eq 1 ]]; then
      if [[ "$RESOLVED_OS" == "openeuler-24.03" || "$SKIP_SYS_PKGS" -eq 1 ]]; then
        run_cmd "$venv_python" -m pip install ${pip_common[@]+"${pip_common[@]}"} git-filter-repo
      fi
    elif ! command -v git-filter-repo >/dev/null 2>&1 && [[ ! -x "${VENV_DIR}/bin/git-filter-repo" ]]; then
      log_info "通过 pip 在 .venv 中安装 git-filter-repo..."
      if ! run_cmd "$venv_python" -m pip install ${pip_common[@]+"${pip_common[@]}"} git-filter-repo; then
        log_warn "git-filter-repo 安装失败，patch sync-meta 运行时将自动回退至内建 git filter-branch。"
      fi
    fi
  fi
}

build_native_core() {
  if [[ "$WITH_NATIVE" -eq 0 ]]; then
    log_info "已禁用 Go 原生加速核心（--no-native），运行时将自动使用纯 Python 引擎。"
    return 0
  fi

  local build_script="${ROOT_DIR}/native/backport-core/build.sh"
  if [[ ! -f "$build_script" ]]; then
    log_warn "未找到原生加速构建脚本 ${build_script}，跳过。"
    return 0
  fi

  if [[ "$DRY_RUN" -eq 0 ]] && ! command -v go >/dev/null 2>&1; then
    log_warn "未检测到 go 编译器，跳过原生加速构建（运行时将自动无缝回退至纯 Python 引擎）。"
    return 0
  fi

  local arch_raw
  arch_raw="$(uname -m)"
  local target_arg="linux-arm64"
  case "$arch_raw" in
    aarch64|arm64) target_arg="linux-arm64" ;;
    x86_64|amd64)  target_arg="linux-amd64" ;;
    *)             target_arg="default" ;;
  esac

  log_info "编译 Go 静态原生加速核心 (target=${target_arg})..."
  run_cmd bash "$build_script" "$target_arg"
}

publish_symlinks() {
  if [[ "$NO_LINK" -eq 1 ]]; then
    log_info "已指定 --no-link，跳过全局命令软链创建。"
    return 0
  fi

  local src_bin="${VENV_DIR}/bin/backport"
  local dst_bin="${BIN_DIR}/backport"
  log_info "发布全局命令软链: ${dst_bin} -> ${src_bin}"

  if [[ "$DRY_RUN" -eq 1 ]]; then
    run_cmd mkdir -p "$BIN_DIR"
    run_cmd ln -sfn "$src_bin" "$dst_bin"
    return 0
  fi

  if mkdir -p "$BIN_DIR" 2>/dev/null && [[ -w "$BIN_DIR" ]]; then
    run_cmd ln -sfn "$src_bin" "$dst_bin"
  else
    run_privileged mkdir -p "$BIN_DIR"
    run_privileged ln -sfn "$src_bin" "$dst_bin"
  fi
}

run_smoke_verify() {
  if [[ "$NO_VERIFY" -eq 1 ]]; then
    log_info "已指定 --no-verify，跳过部署后自检。"
    return 0
  fi

  local bp_bin="${VENV_DIR}/bin/backport"
  local venv_py="${VENV_DIR}/bin/python"
  log_info "执行部署后冒烟自检..."
  run_cmd "$bp_bin" --version
  run_cmd "$bp_bin" --help
  run_cmd "$bp_bin" branch --help

  if [[ "$WITH_EXCEL" -eq 1 ]]; then
    run_cmd "$venv_py" -c "import openpyxl; print('openpyxl', openpyxl.__version__)"
  fi

  if [[ "$WITH_NATIVE" -eq 1 ]]; then
    local arch_raw target_bin=""
    arch_raw="$(uname -m)"
    case "$arch_raw" in
      aarch64|arm64) target_bin="${ROOT_DIR}/native/bin/backport-core-linux-arm64" ;;
      x86_64|amd64)  target_bin="${ROOT_DIR}/native/bin/backport-core-linux-amd64" ;;
    esac
    if [[ "$DRY_RUN" -eq 1 ]]; then
      printf '[DRY-RUN] %s version\n' "${target_bin:-${ROOT_DIR}/native/bin/backport-core}"
    elif [[ -x "$target_bin" ]]; then
      run_cmd "$target_bin" version
    fi
  fi
}

print_summary() {
  local entry_display="${BIN_DIR}/backport"
  if [[ "$NO_LINK" -eq 1 ]]; then
    entry_display="${VENV_DIR}/bin/backport (未建软链)"
  fi
  cat <<EOF

============================================================
backport_agent 部署完成
  目标系统 : ${RESOLVED_OS}
  部署模式 : ${DEPLOY_MODE} (excel=${WITH_EXCEL}, native=${WITH_NATIVE}, filter-repo=${WITH_FILTER_REPO})
  虚拟环境 : ${VENV_DIR}
  命令入口 : ${entry_display}
============================================================

快速验证:
  backport --help
  backport branch lca --help
  python3 ${ROOT_DIR}/backport.py --help
EOF

  if [[ "$NO_LINK" -eq 0 && ":${PATH}:" != *":${BIN_DIR}:"* ]]; then
    cat <<EOF

提示: ${BIN_DIR} 尚未加入当前 PATH，可执行以下命令生效:
  export PATH="${BIN_DIR}:\$PATH"
EOF
  fi
}

main() {
  parse_args "$@"
  resolve_and_validate_os

  log_info "仓库目录: ${ROOT_DIR}"
  log_info "目标系统: ${RESOLVED_OS} | 模式: ${DEPLOY_MODE} | dry-run: ${DRY_RUN}"

  install_system_packages
  install_python_env
  build_native_core
  publish_symlinks
  run_smoke_verify
  print_summary
}

main "$@"
