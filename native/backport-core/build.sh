#!/usr/bin/env bash
set -euo pipefail

# Build static zero-glibc backport-core accelerator binaries.
# Default targets: linux/arm64 (鲲鹏/ARM64 Linux) and current host platform.
# Usage:
#   ./native/backport-core/build.sh              # build linux-arm64 + host binary
#   ./native/backport-core/build.sh all          # build linux-arm64, linux-amd64, darwin-arm64
#   ./native/backport-core/build.sh linux-arm64  # build only linux-arm64

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)/bin"
mkdir -p "${OUT_DIR}"

build_target() {
  local os="$1"
  local arch="$2"
  local out="${OUT_DIR}/backport-core-${os}-${arch}"
  echo "Building ${out} (CGO_ENABLED=0 GOOS=${os} GOARCH=${arch})..."
  (
    cd "${SCRIPT_DIR}"
    CGO_ENABLED=0 GOOS="${os}" GOARCH="${arch}" \
      go build -trimpath -ldflags="-s -w" -o "${out}" .
  )
}

MODE="${1:-default}"
case "${MODE}" in
  all)
    build_target linux arm64
    build_target linux amd64
    build_target darwin arm64
    ;;
  linux-arm64)
    build_target linux arm64
    ;;
  linux-amd64)
    build_target linux amd64
    ;;
  darwin-arm64)
    build_target darwin arm64
    ;;
  default)
    build_target linux arm64
    HOST_OS="$(go env GOOS)"
    HOST_ARCH="$(go env GOARCH)"
    if [[ "${HOST_OS}-${HOST_ARCH}" != "linux-arm64" ]]; then
      build_target "${HOST_OS}" "${HOST_ARCH}"
    fi
    ;;
  *)
    echo "Unknown build target: ${MODE}" >&2
    exit 2
    ;;
esac

echo "Done. Binaries written to ${OUT_DIR}:"
ls -lh "${OUT_DIR}"
