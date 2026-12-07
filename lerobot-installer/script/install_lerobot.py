#!/usr/bin/env python3
"""LeRobot 0.6.0 installer launcher for JetPack 7.2.x / Jetson AGX Thor (and Orin).

This Python entry point wraps the verified v12 Bash installer. It exposes the
installer's important environment variables as command-line options, writes the
bundled Bash payload to a temporary executable, and runs it with signal-aware
cleanup.
"""

from __future__ import annotations

import argparse
import os
import shlex
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterable

INSTALLER_VERSION = "13-thor"

INSTALLER_BASH = r"""
#!/usr/bin/env bash
# JetPack 7.2.x / Jetson AGX Thor (sm_110) or Orin (sm_87) / CUDA 13.2 / Conda Python 3.13
# Build and install an OpenCV 4.13 custom wheel with CUDA + GStreamer.
# v12: v11 + fix ERR-trap handling around pip check and persist the pip-check log.
# v13-thor (diffusion/pusht extras added): auto-detect the GPU compute capability (Thor = 11.0 / sm_110) instead of
#           hard-coding Orin sm_87; arch-tagged OpenCV wheel/version so an Orin wheel is
#           never reused on Thor; default build jobs = nproc.

set -Eeuo pipefail
shopt -s inherit_errexit 2>/dev/null || true
umask 022

if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
  echo "ERROR: このスクリプトは source せず、bash $0 または ./$0 で実行してください。" >&2
  return 2
fi

on_error() {
  local rc=$?
  echo >&2
  echo "ERROR: line ${BASH_LINENO[0]:-${LINENO}}: ${BASH_COMMAND}" >&2
  echo "終了コード: ${rc}" >&2
  exit "$rc"
}
trap on_error ERR

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

TARGET_ENV="${TARGET_ENV:-lerobot}"
JOBS="${JOBS:-$(nproc)}"
MINICONDA_DIR="${MINICONDA_DIR:-$HOME/miniconda}"
MINICONDA_INSTALLER="${MINICONDA_INSTALLER:-Miniconda3-py313_26.5.3-1-Linux-aarch64.sh}"
MINICONDA_URL="${MINICONDA_URL:-https://repo.anaconda.com/miniconda/$MINICONDA_INSTALLER}"
MINICONDA_SHA256="${MINICONDA_SHA256:-4eaf1f2d83ede3ad010afa6ad19bef69893ca4667ba5996f51efb3080c08a70d}"
PYTORCH_INDEX_URL="${PYTORCH_INDEX_URL:-https://download.pytorch.org/whl/cu130}"
TORCH_VERSION="${TORCH_VERSION:-2.10.0+cu130}"
TORCHVISION_VERSION="${TORCHVISION_VERSION:-0.25.0+cu130}"
LERO_VERSION="${LERO_VERSION:-0.6.0}"
LEROBOT_GIT_URL="${LEROBOT_GIT_URL:-https://github.com/huggingface/lerobot.git}"
LEROBOT_GIT_TAG="${LEROBOT_GIT_TAG:-v${LERO_VERSION}}"
LEROBOT_SRC="${LEROBOT_SRC:-$HOME/src/lerobot-${LERO_VERSION}-cu130}"
REUSE_OPENCV_WHEEL="${REUSE_OPENCV_WHEEL:-1}"
REUSE_PYTORCH_CU130="${REUSE_PYTORCH_CU130:-1}"
ORIGINAL_LD_LIBRARY_PATH="${LD_LIBRARY_PATH-}"
OPENCV_TAG="4.13.0"
OPENCV_PY_TAG="92"
PACKAGE_VERSION_BASE="4.13.0.92+jp72cuda132"
# PACKAGE_VERSION gets the detected arch suffix (e.g. ...sm110) after CUDA detection.

# ----- One disposable workspace for every temporary artifact -----
# The final custom wheel and logs remain under WHEEL_DIR; source trees,
# installers, pip/conda/npm caches, test roots, and the build conda env live here.
TMP_PARENT="${TMP_PARENT:-${TMPDIR:-/tmp}}"
mkdir -p "$TMP_PARENT"
TMP="$(mktemp -d "$TMP_PARENT/lerobot-jp72.XXXXXXXX")"
export TMPDIR="$TMP"
export PIP_CACHE_DIR="$TMP/pip-cache"
export CONDA_PKGS_DIRS="$TMP/conda-pkgs"
export npm_config_cache="$TMP/npm-cache"
mkdir -p "$PIP_CACHE_DIR" "$CONDA_PKGS_DIRS" "$npm_config_cache"

WORK_ROOT="${WORK_ROOT:-$TMP/opencv-jp72-py313-v2}"
REPO="$WORK_ROOT/opencv-python"
BUILD_ENV_PREFIX="${BUILD_ENV_PREFIX:-$TMP/conda-opencv-build313}"
WHEEL_DIR="${WHEEL_DIR:-$HOME/wheels/opencv-jp72-py313-v3}"
BUILD_LOG="$WHEEL_DIR/build.log"
TEST_ROOT=""
CUDA_TEST_DIR=""
SUDO_PID=""
WHEEL=""
BUILD_PREFIX=""

cleanup() {
  local rc=$?
  trap - EXIT

  if [[ -n "$SUDO_PID" ]]; then
    kill "$SUDO_PID" >/dev/null 2>&1 || true
  fi

  # TEST_ROOT/CUDA_TEST_DIR/build env/source checkout/caches are all below TMP.
  if [[ -n "${TMP:-}" && -d "$TMP" ]]; then
    rm -rf -- "$TMP" || true
  fi

  exit "$rc"
}
trap cleanup EXIT

echo "Temporary workspace: $TMP"
echo "Temporary workspace is removed automatically on exit."

# ----- Platform / sudo preflight -----
[[ "$(uname -m)" == "aarch64" ]] || fail "aarch64専用です: $(uname -m)"

# NOPASSWD環境ではsudo -vがverifypw=allにより失敗するため、先に-nで確認する。
sudo -n true 2>/dev/null || sudo -v
(
  while kill -0 "$$" >/dev/null 2>&1; do
    sudo -n true >/dev/null 2>&1 || exit 0
    sleep 60
  done
) &
SUDO_PID=$!

# Minicondaの取得に必要な最小パッケージ。JetPack本体の検証より先に導入する。
sudo apt-get update
sudo env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a \
  apt-get install -y curl ca-certificates bzip2

# ----- Conda bootstrap -----
CONDA_SH=""

# PATH上のcondaを最優先し、そのbase prefixからconda.shを探す。
if command -v conda >/dev/null 2>&1; then
  EXISTING_CONDA_BASE="$(conda info --base 2>/dev/null || true)"
  if [[ -n "$EXISTING_CONDA_BASE" && -f "$EXISTING_CONDA_BASE/etc/profile.d/conda.sh" ]]; then
    CONDA_SH="$EXISTING_CONDA_BASE/etc/profile.d/conda.sh"
  fi
fi

if [[ -z "$CONDA_SH" ]]; then
  for candidate in \
    "$HOME/miniconda3/etc/profile.d/conda.sh" \
    "$HOME/miniconda/etc/profile.d/conda.sh" \
    "$HOME/anaconda3/etc/profile.d/conda.sh" \
    "/opt/conda/etc/profile.d/conda.sh"; do
    if [[ -f "$candidate" ]]; then
      CONDA_SH="$candidate"
      break
    fi
  done
fi

if [[ -z "$CONDA_SH" ]]; then
  echo "Condaが見つからないため、Minicondaを自動インストールします。"
  echo "Install prefix: $MINICONDA_DIR"

  if [[ -e "$MINICONDA_DIR" && ! -f "$MINICONDA_DIR/etc/profile.d/conda.sh" ]]; then
    fail "Minicondaのインストール先が既に存在しますが、正常なCondaではありません: $MINICONDA_DIR"
  fi

  INSTALLER_DIR="$TMP/miniconda-installer"
  mkdir -p "$INSTALLER_DIR"
  INSTALLER_PATH="$INSTALLER_DIR/$MINICONDA_INSTALLER"

  curl -fL --retry 5 --retry-delay 3 \
    "$MINICONDA_URL" -o "$INSTALLER_PATH"

  printf '%s  %s\n' "$MINICONDA_SHA256" "$INSTALLER_PATH" | sha256sum -c -
  bash "$INSTALLER_PATH" -b -p "$MINICONDA_DIR"

  CONDA_SH="$MINICONDA_DIR/etc/profile.d/conda.sh"
  [[ -f "$CONDA_SH" ]] || fail "Minicondaのインストール後もconda.shが見つかりません: $CONDA_SH"
fi

# shellcheck disable=SC1090
source "$CONDA_SH"

echo "Conda base: $(conda info --base)"
conda --version
conda config --set auto_activate_base false >/dev/null 2>&1 || true

# 新しいCondaではAnaconda Public Repositoryの利用規約同意が必要な場合がある。
if conda tos --help >/dev/null 2>&1; then
  conda tos accept \
    --override-channels \
    --channel https://repo.anaconda.com/pkgs/main \
    >/dev/null 2>&1 || true
  conda tos accept \
    --override-channels \
    --channel https://repo.anaconda.com/pkgs/r \
    >/dev/null 2>&1 || true
fi

# ----- Target LeRobot environment -----
if conda env list | awk 'NF && $1 !~ /^#/ {print $1}' | grep -Fxq "$TARGET_ENV"; then
  echo "Conda environment '$TARGET_ENV' は既に存在します。"
  TARGET_MINOR="$(conda run -n "$TARGET_ENV" python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || true)"
  if [[ "$TARGET_MINOR" != "3.13" ]]; then
    echo "'$TARGET_ENV' をPython 3.13へ更新します（現在: ${TARGET_MINOR:-unknown}）。"
    conda install -y -n "$TARGET_ENV" "python=3.13" pip
  fi
else
  echo "Conda environment '$TARGET_ENV' を新規作成します。"
  conda create -y -n "$TARGET_ENV" "python=3.13" pip
fi

conda activate "$TARGET_ENV"

TARGET_PREFIX="$CONDA_PREFIX"
TARGET_PYTHON="$(command -v python)"
TARGET_PYTHON_VERSION="$($TARGET_PYTHON -c 'import sys; print(".".join(map(str, sys.version_info[:3])))')"

$TARGET_PYTHON - <<'PY'
import sys
if sys.version_info[:2] != (3, 13):
    raise SystemExit(f"Python 3.13が必要です: {sys.version}")
print("Target Python:", sys.version)
print("Target prefix:", sys.prefix)
PY

# OpenCV wheelの事前検証で必要になる最小Pythonパッケージ。
python -m pip install --upgrade \
  pip \
  "setuptools>=71.0.0,<81.0.0" \
  wheel \
  "packaging>=24.2,<26.0"
python -m pip install "numpy>=2.0.0,<2.3.0"

# 新しい対話shellでlerobot環境を自動有効化する管理ブロック。
BASHRC_CONDA_BEGIN='# >>> lerobot conda auto-activate >>>'
BASHRC_CONDA_END='# <<< lerobot conda auto-activate <<<'
touch "$HOME/.bashrc"
BASHRC_CONDA_TMP="$(mktemp)"
awk -v begin="$BASHRC_CONDA_BEGIN" -v end="$BASHRC_CONDA_END" '
  $0 == begin { skip = 1; next }
  $0 == end   { skip = 0; next }
  skip        { next }
  { print }
' "$HOME/.bashrc" > "$BASHRC_CONDA_TMP"
cat "$BASHRC_CONDA_TMP" > "$HOME/.bashrc"
rm -f "$BASHRC_CONDA_TMP"
cat >> "$HOME/.bashrc" <<BASHRC
$BASHRC_CONDA_BEGIN
if [[ \$- == *i* ]] && [[ -f "$CONDA_SH" ]]; then
  . "$CONDA_SH"
  conda activate "$TARGET_ENV" >/dev/null 2>&1 || true
fi
$BASHRC_CONDA_END
BASHRC

# ----- JetPack 7.2 full meta package -----
# 既にJetPack 7.2 full meta packageが入っている場合は確認だけ行い、
# apt upgradeや再起動要求は行わない。不足時のみnvidia-jetpackを導入する。
JETPACK_PACKAGES=(
  nvidia-jetpack
  nvidia-jetpack-dev
  nvidia-jetpack-runtime
)
MISSING_JETPACK_PACKAGES=()

for package in "${JETPACK_PACKAGES[@]}"; do
  if ! dpkg-query -W -f='${Status}' "$package" 2>/dev/null |
       grep -q '^install ok installed$'; then
    MISSING_JETPACK_PACKAGES+=("$package")
  fi
done

if (( ${#MISSING_JETPACK_PACKAGES[@]} > 0 )); then
  echo "JetPack拡張パッケージが不足しています: ${MISSING_JETPACK_PACKAGES[*]}"
  echo "nvidia-jetpackをインストールします。"

  sudo apt-get update
  sudo env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a \
    apt-get install -y nvidia-jetpack
else
  echo "JetPack full meta package: already installed (upgrade/reboot skipped)"
fi

for package in "${JETPACK_PACKAGES[@]}"; do
  dpkg-query -W -f='${Package}\t${Version}\t${Status}\n' "$package" \
    || fail "JetPack packageを確認できません: $package"
done

JETPACK_VERSION="$(dpkg-query -W -f='${Version}' nvidia-jetpack 2>/dev/null || true)"
[[ "$JETPACK_VERSION" == 7.2* ]] \
  || fail "JetPack 7.2が必要です。検出: ${JETPACK_VERSION:-not installed}"

# /var/run/reboot-required may remain from an unrelated prior package update.
# This installer never reboots and does not stop when JetPack 7.2 is already verified.
if [[ -f /var/run/reboot-required ]]; then
  echo "WARNING: /var/run/reboot-required が存在しますが、自動再起動・停止はしません。" >&2
  cat /var/run/reboot-required.pkgs 2>/dev/null >&2 || true
  echo "JetPack 7.2パッケージ確認済みのため、そのまま処理を継続します。" >&2
fi

# ----- System dependencies -----
sudo apt-get update
sudo apt-get install -y \
  build-essential git curl ca-certificates pkg-config ninja-build unzip iproute2 \
  zlib1g-dev libopenblas-dev liblapacke-dev libeigen3-dev libtbb-dev \
  libjpeg-dev libpng-dev libtiff-dev libwebp-dev libopenjp2-7-dev libopenexr-dev \
  libv4l-dev v4l-utils \
  libavcodec-dev libavformat-dev libavutil-dev libavfilter-dev \
  libswscale-dev libswresample-dev \
  libgstreamer1.0-dev libgstreamer-plugins-base1.0-dev \
  gstreamer1.0-tools gstreamer1.0-plugins-base \
  gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
  gstreamer1.0-plugins-ugly gstreamer1.0-libav

# ----- CUDA 13.2 / nvcc discovery and repair -----
# CUDA Toolkitのbinは通常のPATHに含まれないことがあるため、command -vだけで
# 未インストールとは判定しない。既知の絶対パスとdpkgの所有ファイルを確認する。
find_cuda132_nvcc() {
  local candidate=""
  local package_path=""

  for candidate in \
    "${CUDA_HOME_OVERRIDE:-}/bin/nvcc" \
    "/usr/local/cuda-13.2/bin/nvcc" \
    "/usr/local/cuda/bin/nvcc" \
    "/usr/bin/nvcc"; do
    [[ "$candidate" == "/bin/nvcc" ]] && continue
    if [[ -x "$candidate" ]]; then
      readlink -f "$candidate"
      return 0
    fi
  done

  candidate="$(command -v nvcc 2>/dev/null || true)"
  if [[ -n "$candidate" && -x "$candidate" ]]; then
    readlink -f "$candidate"
    return 0
  fi

  package_path="$(
    dpkg-query -L cuda-nvcc-13-2 2>/dev/null |
      awk '/\/bin\/nvcc$/ {print; exit}'
  )"
  if [[ -n "$package_path" && -x "$package_path" ]]; then
    readlink -f "$package_path"
    return 0
  fi

  return 1
}

NVCC="$(find_cuda132_nvcc || true)"

if [[ -z "$NVCC" ]]; then
  echo "CUDA 13.2のnvcc実体が見つかりません。cuda-toolkit-13-2を導入します。"
  echo "既存JetPackのカーネルやBSPは更新せず、CUDA Toolkit 13.2だけを追加します。"

  sudo apt-get update
  apt-cache policy cuda-toolkit-13-2 cuda-nvcc-13-2 2>/dev/null || true

  if dpkg-query -W -f='${Status}' cuda-toolkit-13-2 2>/dev/null | \
       grep -q '^install ok installed$'; then
    echo "cuda-toolkit-13-2は登録済みのため、nvcc本体を再インストールします。"
    sudo env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a \
      apt-get install -y --reinstall cuda-nvcc-13-2
  else
    sudo env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a \
      apt-get install -y cuda-toolkit-13-2
  fi

  hash -r
  NVCC="$(find_cuda132_nvcc || true)"
fi

if [[ -z "$NVCC" ]]; then
  echo "CUDA関連パッケージ状態:" >&2
  dpkg-query -W -f='${Package}\t${Version}\t${Status}\n' \
    nvidia-cuda nvidia-cuda-dev cuda-toolkit-13-2 cuda-nvcc-13-2 \
    2>/dev/null >&2 || true
  echo "CUDAディレクトリ候補:" >&2
  find /usr/local -maxdepth 4 -type f -name nvcc -print 2>/dev/null >&2 || true
  fail "CUDA 13.2 Toolkitの導入後もnvccを検出できません"
fi

NVCC="$(readlink -f "$NVCC")"
CUDA_HOME="$(dirname "$(dirname "$NVCC")")"
export CUDA_HOME
export PATH="$CUDA_HOME/bin:$PATH"
hash -r

CUDA_TARGET="$CUDA_HOME/targets/sbsa-linux"
[[ -d "$CUDA_TARGET" ]] || CUDA_TARGET="$CUDA_HOME/targets/aarch64-linux"
[[ -d "$CUDA_TARGET" ]] || fail "CUDA target directoryが見つかりません: $CUDA_HOME/targets"

"$NVCC" --version | grep -qE 'release 13\.2' || {
  "$NVCC" --version >&2
  fail "JetPack 7.2用CUDA 13.2のnvccではありません: $NVCC"
}
[[ -x /usr/bin/gcc && -x /usr/bin/g++ ]] || fail "/usr/bin/gcc, /usr/bin/g++が必要です"

# ----- GPU compute capability detection -----
# Jetson AGX Thor = 11.0 (sm_110, CUDA 13 naming), Jetson Orin = 8.7 (sm_87).
# CUDA_ARCH_BIN=11.0 などで明示指定も可能。
if [[ -z "${CUDA_ARCH_BIN:-}" ]] && command -v nvidia-smi >/dev/null 2>&1; then
  CUDA_ARCH_BIN="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | head -n 1 | tr -d '[:space:]' || true)"
fi
if [[ -z "${CUDA_ARCH_BIN:-}" ]]; then
  ARCH_PROBE_DIR="$(mktemp -d)"
  cat > "$ARCH_PROBE_DIR/probe.cu" <<'CU'
#include <cuda_runtime.h>
#include <cstdio>
int main() {
    cudaDeviceProp p;
    if (cudaGetDeviceProperties(&p, 0) != cudaSuccess) return 1;
    std::printf("%d.%d\n", p.major, p.minor);
    return 0;
}
CU
  "$NVCC" -ccbin /usr/bin/g++ "$ARCH_PROBE_DIR/probe.cu" -o "$ARCH_PROBE_DIR/probe"
  CUDA_ARCH_BIN="$("$ARCH_PROBE_DIR/probe" || true)"
  rm -rf "$ARCH_PROBE_DIR"
fi
[[ "${CUDA_ARCH_BIN:-}" =~ ^[0-9]+\.[0-9]+$ ]] \
  || fail "GPU compute capabilityを検出できません: '${CUDA_ARCH_BIN:-}'（CUDA_ARCH_BIN=11.0 等で指定可能）"
CUDA_ARCH_NUM="${CUDA_ARCH_BIN/./}"
PACKAGE_VERSION="${PACKAGE_VERSION_BASE}sm${CUDA_ARCH_NUM}"
echo "GPU compute capability: ${CUDA_ARCH_BIN} (sm_${CUDA_ARCH_NUM})"
echo "OpenCV package version: ${PACKAGE_VERSION}"

# 新しい対話shellでもnvccを見つけられるよう、CUDAのPATHだけを永続化する。
# LD_LIBRARY_PATHはPyTorchの同梱CUDA 12.6との競合を避けるため永続化しない。
BASHRC_CUDA_BEGIN='# >>> JetPack 7.2 CUDA 13.2 PATH >>>'
BASHRC_CUDA_END='# <<< JetPack 7.2 CUDA 13.2 PATH <<<'
BASHRC_CUDA_TMP="$(mktemp)"
awk -v begin="$BASHRC_CUDA_BEGIN" -v end="$BASHRC_CUDA_END" '
  $0 == begin { skip = 1; next }
  $0 == end   { skip = 0; next }
  skip        { next }
  { print }
' "$HOME/.bashrc" > "$BASHRC_CUDA_TMP"
cat "$BASHRC_CUDA_TMP" > "$HOME/.bashrc"
rm -f "$BASHRC_CUDA_TMP"
cat >> "$HOME/.bashrc" <<EOF
$BASHRC_CUDA_BEGIN
export CUDA_HOME="$CUDA_HOME"
case ":\$PATH:" in
  *":\$CUDA_HOME/bin:"*) ;;
  *) export PATH="\$CUDA_HOME/bin:\$PATH" ;;
esac
$BASHRC_CUDA_END
EOF

printf 'CUDA nvcc: %s\n' "$NVCC"
printf 'CUDA home: %s\n' "$CUDA_HOME"
dpkg-query -W -f='${Package}\t${Version}\t${Status}\n' \
  nvidia-cuda nvidia-cuda-dev cuda-toolkit-13-2 cuda-nvcc-13-2 \
  2>/dev/null || true

# ----- GStreamer preflight -----

/usr/bin/pkg-config --exists gstreamer-1.0 gstreamer-app-1.0 gstreamer-video-1.0 \
  || fail "GStreamer開発パッケージをpkg-configで検出できません"
gst-inspect-1.0 videotestsrc >/dev/null
gst-inspect-1.0 appsink >/dev/null
gst-launch-1.0 -q videotestsrc num-buffers=2 ! videoconvert ! fakesink

echo "CUDA_HOME: $CUDA_HOME"
"$NVCC" --version
/usr/bin/gcc --version | head -n 1
/usr/bin/pkg-config --modversion gstreamer-1.0

# Compile and run one native CUDA kernel for the detected GPU before building OpenCV.
CUDA_TEST_DIR="$(mktemp -d)"
cat > "$CUDA_TEST_DIR/test.cu" <<'CU'
#include <cuda_runtime.h>
#include <cstdio>
__global__ void add_one(int* x) { *x += 1; }
int main() {
    int h = 41;
    int* d = nullptr;
    if (cudaMalloc(&d, sizeof(int)) != cudaSuccess) return 2;
    if (cudaMemcpy(d, &h, sizeof(int), cudaMemcpyHostToDevice) != cudaSuccess) return 3;
    add_one<<<1,1>>>(d);
    if (cudaDeviceSynchronize() != cudaSuccess) return 4;
    if (cudaMemcpy(&h, d, sizeof(int), cudaMemcpyDeviceToHost) != cudaSuccess) return 5;
    cudaFree(d);
    std::printf("CUDA native-arch preflight result: %d\n", h);
    return h == 42 ? 0 : 6;
}
CU
"$NVCC" -ccbin /usr/bin/g++ -arch="sm_${CUDA_ARCH_NUM}" \
  "$CUDA_TEST_DIR/test.cu" -o "$CUDA_TEST_DIR/test"
"$CUDA_TEST_DIR/test"
rm -rf "$CUDA_TEST_DIR"
CUDA_TEST_DIR=""

# ----- Reuse an existing verified custom OpenCV wheel when available -----
# WHEEL_DIRが未作成の初回はfindが失敗し、process substitution内でERR trapが
# 誤ったERRORを表示するため、ディレクトリが存在する場合だけ探索する。
if [[ "$REUSE_OPENCV_WHEEL" == "1" && -d "$WHEEL_DIR" ]]; then
  mapfile -t EXISTING_OPENCV_WHEELS < <(
    find "$WHEEL_DIR" -maxdepth 1 -type f \
      -name "opencv_python_headless-${PACKAGE_VERSION}-cp313-*-linux_aarch64.whl" \
      -print 2>/dev/null | sort
  )
  if [[ "${#EXISTING_OPENCV_WHEELS[@]}" -eq 1 ]]; then
    WHEEL="${EXISTING_OPENCV_WHEELS[0]}"
    echo "既存のCUDA/GStreamer対応OpenCV wheelを再利用します: $WHEEL"
  elif [[ "${#EXISTING_OPENCV_WHEELS[@]}" -gt 1 ]]; then
    printf 'WARNING: 複数の既存OpenCV wheelがあるため再ビルドします:\n%s\n' \
      "${EXISTING_OPENCV_WHEELS[*]}" >&2
  fi
fi

if [[ -z "$WHEEL" ]]; then
# ----- Disposable Python 3.13 build environment under TMP -----
# It is removed together with TMP, so no opencv-build* named env remains behind.
rm -rf "$BUILD_ENV_PREFIX"
conda create -y -p "$BUILD_ENV_PREFIX" "python=3.13" pip
conda activate "$BUILD_ENV_PREFIX"
BUILD_PREFIX="$CONDA_PREFIX"

python -m pip install --upgrade pip
python -m pip install \
  "numpy==2.1.3" \
  "setuptools==69.5.1" \
  "wheel>=0.45" \
  "packaging>=24" \
  "scikit-build==0.19.1" \
  "cmake>=3.29,<4.0"

BUILD_PYTHON="$(command -v python)"
BUILD_PY_INCLUDE="$(python -c 'import sysconfig; print(sysconfig.get_path("include"))')"
BUILD_NUMPY_INCLUDE="$(python -c 'import numpy; print(numpy.get_include())')"
BUILD_SITE="$(python -c 'import site; print(site.getsitepackages()[0])')"
BUILD_PY_LIB="$(python - <<'PY'
from pathlib import Path
import sysconfig
libdir = sysconfig.get_config_var("LIBDIR")
name = sysconfig.get_config_var("LDLIBRARY")
if libdir and name and (Path(libdir) / name).is_file():
    print(Path(libdir) / name)
PY
)"

# ----- Fresh source checkout -----
rm -rf "$WORK_ROOT" "$WHEEL_DIR"
mkdir -p "$WORK_ROOT" "$WHEEL_DIR"
git clone --recursive --depth 1 --branch "$OPENCV_PY_TAG" \
  https://github.com/opencv/opencv-python.git "$REPO"
cd "$REPO"

# OpenCV 4.13.0 predates CUDA 13.2. Apply the upstream fixes merged later.
OPENCV_FIX_SHA="4b031345f0c49b183d5e2b849188572984d44e10"
CONTRIB_FIX_SHA="f2854f4f5e7b67d4e073ea002ae0174d437e2962"
curl -fL --retry 4 --retry-delay 2 \
  "https://github.com/opencv/opencv/commit/${OPENCV_FIX_SHA}.patch" \
  -o "$WORK_ROOT/opencv-cuda132.patch"
curl -fL --retry 4 --retry-delay 2 \
  "https://github.com/opencv/opencv_contrib/commit/${CONTRIB_FIX_SHA}.patch" \
  -o "$WORK_ROOT/opencv-contrib-cuda132.patch"

git -C opencv apply --check "$WORK_ROOT/opencv-cuda132.patch"
git -C opencv apply "$WORK_ROOT/opencv-cuda132.patch"
git -C opencv_contrib apply --check "$WORK_ROOT/opencv-contrib-cuda132.patch"
git -C opencv_contrib apply "$WORK_ROOT/opencv-contrib-cuda132.patch"

grep -q '_CCCL_BEGIN_NAMESPACE_CUDA_STD' \
  opencv_contrib/modules/cudev/include/opencv2/cudev/ptr2d/zip.hpp \
  || fail "CUDA 13.2用cudev patchが適用されていません"

# Build a CPython 3.13-specific extension. The upstream wrapper defaults to abi3.
python - <<'PY'
from pathlib import Path
p = Path("setup.py")
s = p.read_text(encoding="utf-8")
old = '"-DPYTHON3_LIMITED_API=ON",'
new = '"-DPYTHON3_LIMITED_API=OFF",'
if s.count(old) != 1:
    raise SystemExit("setup.pyのPYTHON3_LIMITED_API設定を一意に特定できません")
p.write_text(s.replace(old, new), encoding="utf-8")
PY

# Give the custom package a distinguishable PEP 440 local version.
cat > cv2/version.py <<PYVER
opencv_version = "${PACKAGE_VERSION}"
contrib = True
headless = True
rolling = False
ci_build = False
PYVER

# Prevent setup.py from resetting patched submodules or regenerating version.py.
rm -rf .git
rm -f opencv/.git opencv_contrib/.git

export CUDA_HOME
export CUDACXX="$NVCC"
export CC=/usr/bin/gcc
export CXX=/usr/bin/g++
export PATH="$CUDA_HOME/bin:$PATH"
export LD_LIBRARY_PATH="$CUDA_TARGET/lib:$CUDA_HOME/lib64:${LD_LIBRARY_PATH:-}"
export PKG_CONFIG=/usr/bin/pkg-config
export PKG_CONFIG_EXECUTABLE=/usr/bin/pkg-config
export PKG_CONFIG_PATH="/usr/lib/aarch64-linux-gnu/pkgconfig:/usr/lib/pkgconfig:/usr/share/pkgconfig"
export PKG_CONFIG_LIBDIR="$PKG_CONFIG_PATH"
export CMAKE_GENERATOR=Ninja
export CMAKE_BUILD_PARALLEL_LEVEL="$JOBS"
export ENABLE_CONTRIB=1
export ENABLE_HEADLESS=1
export ENABLE_JAVA=0
export OPENCV_PYTHON_PACKAGE_NAME=opencv-python-headless
export OPENCV_PYTHON_SKIP_GIT_COMMANDS=1
export VERBOSE=1

# CUDA DNN/cuDNN is deliberately disabled here. cv2.cuda itself does not need cuDNN.
BUILD_LIST="core,imgproc,imgcodecs,videoio,highgui,video,calib3d,features2d,flann,ml,objdetect,photo,dnn,python3,cudev,cudaarithm,cudafilters,cudaimgproc,cudawarping"
CMAKE_OPTIONS=(
  -DCMAKE_BUILD_TYPE=Release
  -DCMAKE_C_COMPILER=/usr/bin/gcc
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
  "-DCMAKE_CUDA_COMPILER=$NVCC"
  -DCMAKE_CUDA_HOST_COMPILER=/usr/bin/g++
  -DCUDA_HOST_COMPILER=/usr/bin/g++
  "-DCUDA_TOOLKIT_ROOT_DIR=$CUDA_HOME"
  "-DCUDAToolkit_ROOT=$CUDA_HOME"
  "-DCUDA_TOOLKIT_TARGET_DIR=$CUDA_TARGET"
  "-DCMAKE_CUDA_ARCHITECTURES=${CUDA_ARCH_NUM}"
  "-DCUDA_ARCH_BIN=${CUDA_ARCH_BIN}"
  -DCUDA_ARCH_PTX=
  -DOPENCV_CMAKE_CUDA_DEBUG=ON
  -DWITH_CUDA=ON
  -DWITH_CUBLAS=ON
  -DWITH_CUFFT=ON
  -DWITH_NPP=ON
  -DWITH_CUDNN=OFF
  -DOPENCV_DNN_CUDA=OFF
  -DWITH_GSTREAMER=ON
  -DWITH_FFMPEG=ON
  -DWITH_V4L=ON
  -DWITH_LIBV4L=ON
  -DWITH_TBB=ON
  -DWITH_EIGEN=ON
  -DWITH_LAPACK=ON
  -DWITH_OPENGL=OFF
  -DWITH_QT=OFF
  -DWITH_GTK=OFF
  -DWITH_NVCUVID=OFF
  -DWITH_NVCUVENC=OFF
  -DBUILD_opencv_cudacodec=OFF
  -DBUILD_opencv_world=OFF
  -DBUILD_opencv_python3=ON
  -DBUILD_opencv_python2=OFF
  -DPYTHON3_LIMITED_API=OFF
  "-DPYTHON3_EXECUTABLE=$BUILD_PYTHON"
  "-DPYTHON_DEFAULT_EXECUTABLE=$BUILD_PYTHON"
  "-DPYTHON3_INCLUDE_DIR=$BUILD_PY_INCLUDE"
  "-DPYTHON3_NUMPY_INCLUDE_DIRS=$BUILD_NUMPY_INCLUDE"
  "-DPYTHON3_PACKAGES_PATH=$BUILD_SITE"
  -DBUILD_TESTS=OFF
  -DBUILD_PERF_TESTS=OFF
  -DBUILD_EXAMPLES=OFF
  -DBUILD_DOCS=OFF
  -DBUILD_JAVA=OFF
  -DBUILD_opencv_java=OFF
  -DOPENCV_ENABLE_NONFREE=OFF
  "-DBUILD_LIST=$BUILD_LIST"
  "-DOPENCV_EXTRA_MODULES_PATH=$REPO/opencv_contrib/modules"
)
if [[ -n "$BUILD_PY_LIB" ]]; then
  CMAKE_OPTIONS+=("-DPYTHON3_LIBRARY=$BUILD_PY_LIB")
fi
printf -v CMAKE_ARGS '%q ' "${CMAKE_OPTIONS[@]}"
export CMAKE_ARGS

echo "========================================================================"
echo "Custom OpenCV build"
echo "Package version: $PACKAGE_VERSION"
echo "Build Python:    $BUILD_PYTHON"
echo "CUDA compiler:   $NVCC"
echo "CUDA target:     $CUDA_TARGET"
echo "Parallel jobs:   $JOBS"
echo "========================================================================"
printf '%s\n' "${CMAKE_OPTIONS[@]}" | tee "$WHEEL_DIR/cmake-options.txt"

rm -rf _skbuild dist build
set +e
python -m pip wheel . \
  --verbose --no-deps --no-cache-dir --no-build-isolation \
  --wheel-dir "$WHEEL_DIR" 2>&1 | tee "$BUILD_LOG"
BUILD_RC=${PIPESTATUS[0]}
set -e
[[ "$BUILD_RC" -eq 0 ]] || fail "OpenCV wheel build failed。ログ: $BUILD_LOG"

CUDA_SUMMARY="$(grep -E 'NVIDIA CUDA:[[:space:]]+' "$BUILD_LOG" | tail -n 1 || true)"
GST_SUMMARY="$(grep -E 'GStreamer:[[:space:]]+' "$BUILD_LOG" | tail -n 1 || true)"
FFMPEG_SUMMARY="$(grep -E 'FFMPEG:[[:space:]]+' "$BUILD_LOG" | tail -n 1 || true)"
echo "${CUDA_SUMMARY:-NVIDIA CUDA summary: not found}"
echo "${GST_SUMMARY:-GStreamer summary: not found}"
echo "${FFMPEG_SUMMARY:-FFMPEG summary: not found}"
[[ "$CUDA_SUMMARY" == *YES* ]] || fail "CMake summaryでNVIDIA CUDAがYESではありません"
[[ "$GST_SUMMARY" == *YES* ]] || fail "CMake summaryでGStreamerがYESではありません"
[[ "$FFMPEG_SUMMARY" == *YES* ]] || fail "CMake summaryでFFMPEGがYESではありません"

mapfile -t CACHES < <(find "$REPO/_skbuild" -type f -name CMakeCache.txt -print)
[[ "${#CACHES[@]}" -ge 1 ]] || fail "CMakeCache.txtが見つかりません"
CACHE="${CACHES[0]}"
grep -q '^WITH_CUDA:BOOL=ON$' "$CACHE" || fail "CMakeCache: WITH_CUDA != ON"
grep -q '^WITH_GSTREAMER:BOOL=ON$' "$CACHE" || fail "CMakeCache: WITH_GSTREAMER != ON"

mapfile -t WHEELS < <(find "$WHEEL_DIR" -maxdepth 1 -type f \
  -name 'opencv_python_headless-*.whl' -print | sort)
[[ "${#WHEELS[@]}" -eq 1 ]] || {
  printf 'Found wheels:\n%s\n' "${WHEELS[*]:-none}" >&2
  fail "custom wheelを一意に特定できません"
}
WHEEL="${WHEELS[0]}"
[[ "$(basename "$WHEEL")" == *"jp72cuda132sm${CUDA_ARCH_NUM}"* ]] \
  || fail "custom versionを含まないwheelです: $WHEEL"

python - "$WHEEL" "$PACKAGE_VERSION" <<'PY'
from pathlib import Path
import sys, zipfile
wheel = Path(sys.argv[1])
expected = sys.argv[2]
with zipfile.ZipFile(wheel) as zf:
    metadata_names = [n for n in zf.namelist() if n.endswith('.dist-info/METADATA')]
    if len(metadata_names) != 1:
        raise SystemExit(f"METADATAを一意に特定できません: {metadata_names}")
    metadata = zf.read(metadata_names[0]).decode('utf-8', 'replace')
    if f"Name: opencv-python-headless\n" not in metadata:
        raise SystemExit("package nameがopencv-python-headlessではありません")
    if f"Version: {expected}\n" not in metadata:
        raise SystemExit(f"custom version {expected} がMETADATAにありません")
print("Wheel metadata: OK")
PY
sha256sum "$WHEEL" | tee "$WHEEL.sha256"
else
  [[ "$(basename "$WHEEL")" == *"jp72cuda132sm${CUDA_ARCH_NUM}"* ]] \
    || fail "既存wheelにcustom versionがありません: $WHEEL"
  sha256sum "$WHEEL" | tee "$WHEEL.sha256"
fi

# ----- Verify the wheel with the real target Python before replacing cv2 -----
conda activate "$TARGET_PREFIX"
[[ "$(command -v python)" == "$TARGET_PYTHON" ]] \
  || fail "target conda environmentへ戻れませんでした"

TEST_ROOT="$(mktemp -d)"
python -m pip install --no-index --no-deps --target "$TEST_ROOT" "$WHEEL"
EXPECTED_ROOT="$TEST_ROOT" EXPECTED_VERSION="$PACKAGE_VERSION" \
PYTHONNOUSERSITE=1 PYTHONPATH="$TEST_ROOT" python -P - <<'PY'
from pathlib import Path
import importlib.metadata as md
import os
import cv2
import numpy as np

root = Path(os.environ["EXPECTED_ROOT"]).resolve()
cv2_path = Path(cv2.__file__).resolve()
if root not in cv2_path.parents:
    raise RuntimeError(f"検証対象wheel以外のcv2を読み込みました: {cv2_path}")

package_version = md.version("opencv-python-headless")
if package_version != os.environ["EXPECTED_VERSION"]:
    raise RuntimeError(f"package version mismatch: {package_version}")

info = cv2.getBuildInformation()
def feature(name: str) -> str:
    lines = [x.strip() for x in info.splitlines() if x.strip().startswith(name + ":")]
    return lines[0] if lines else f"{name}: not found"

print("OpenCV:", cv2.__version__)
print("Package:", package_version)
print("cv2:", cv2_path)
for name in ("NVIDIA CUDA", "cuDNN", "GStreamer", "FFMPEG"):
    print(feature(name))

if "YES" not in feature("NVIDIA CUDA"):
    raise RuntimeError("wheelはCUDA対応ではありません")
if "YES" not in feature("GStreamer"):
    raise RuntimeError("wheelはGStreamer対応ではありません")
if cv2.cuda.getCudaEnabledDeviceCount() < 1:
    raise RuntimeError("OpenCVからCUDA deviceを認識できません")

src = np.zeros((240, 320, 3), dtype=np.uint8)
gpu = cv2.cuda_GpuMat()
gpu.upload(src)
out = cv2.cuda.cvtColor(gpu, cv2.COLOR_BGR2GRAY).download()
if out.shape != (240, 320):
    raise RuntimeError(f"CUDA result shape mismatch: {out.shape}")
print("OpenCV CUDA kernel: OK", out.shape)

pipeline = (
    "videotestsrc num-buffers=5 ! "
    "video/x-raw,width=640,height=480,framerate=30/1 ! "
    "videoconvert ! video/x-raw,format=BGR ! "
    "appsink drop=true max-buffers=1 sync=false"
)
cap = cv2.VideoCapture(pipeline, cv2.CAP_GSTREAMER)
if not cap.isOpened():
    raise RuntimeError("OpenCV GStreamer pipelineを開けません")
ok, frame = cap.read()
cap.release()
if not ok or frame is None:
    raise RuntimeError("GStreamerからframeを取得できません")
print("OpenCV GStreamer capture: OK", frame.shape)
PY

CV2_SO="$(find "$TEST_ROOT/cv2" -type f -name 'cv2*.so' -print -quit)"
[[ -n "$CV2_SO" ]] || fail "wheel内のcv2 shared objectが見つかりません"
ldd "$CV2_SO" | tee "$WHEEL_DIR/ldd-cv2.txt"
if grep -q 'not found' "$WHEEL_DIR/ldd-cv2.txt"; then
  fail "cv2 shared objectに未解決libraryがあります"
fi
if [[ -n "$BUILD_PREFIX" ]] && grep -Fq "$BUILD_PREFIX" "$WHEEL_DIR/ldd-cv2.txt"; then
  fail "cv2が一時build conda envのlibraryへ依存しています"
fi

# ----- Replace public/CPU cv2 only after all pre-install tests passed -----
TARGET_SITE="$(python -c 'import site; print(site.getsitepackages()[0])')"
python -m pip uninstall -y \
  opencv-python opencv-python-headless \
  opencv-contrib-python opencv-contrib-python-headless \
  opencv-python-rolling opencv-python-headless-rolling \
  opencv-contrib-python-rolling opencv-contrib-python-headless-rolling \
  >/dev/null 2>&1 || true
rm -rf "$TARGET_SITE/cv2" "$TARGET_SITE"/cv2*.so
find "$TARGET_SITE" -maxdepth 1 -type d \
  \( -iname 'opencv_python*.dist-info' -o -iname 'opencv_contrib_python*.dist-info' \) \
  -exec rm -rf {} +

python -m pip install --no-index --no-deps --force-reinstall "$WHEEL"
sudo ldconfig

EXPECTED_VERSION="$PACKAGE_VERSION" PYTHONNOUSERSITE=1 python -P - <<'PY'
import importlib.metadata as md
import os
import cv2
import numpy as np

version = md.version("opencv-python-headless")
if version != os.environ["EXPECTED_VERSION"]:
    raise RuntimeError(f"installed package version mismatch: {version}")

info = cv2.getBuildInformation()
def feature(name: str) -> str:
    lines = [x.strip() for x in info.splitlines() if x.strip().startswith(name + ":")]
    return lines[0] if lines else f"{name}: not found"

print("=" * 72)
print("OpenCV:", cv2.__version__)
print("Package:", version)
print("cv2:", cv2.__file__)
print("CUDA devices:", cv2.cuda.getCudaEnabledDeviceCount())
for name in ("NVIDIA CUDA", "cuDNN", "GStreamer", "FFMPEG"):
    print(feature(name))

if "YES" not in feature("NVIDIA CUDA"):
    raise RuntimeError("installed OpenCV: CUDA is not enabled")
if "YES" not in feature("GStreamer"):
    raise RuntimeError("installed OpenCV: GStreamer is not enabled")
if cv2.cuda.getCudaEnabledDeviceCount() < 1:
    raise RuntimeError("installed OpenCV: CUDA device is unavailable")

src = np.zeros((64, 64, 3), np.uint8)
g = cv2.cuda_GpuMat()
g.upload(src)
assert cv2.cuda.cvtColor(g, cv2.COLOR_BGR2GRAY).download().shape == (64, 64)

pipeline = (
    "videotestsrc num-buffers=3 ! videoconvert ! "
    "video/x-raw,format=BGR ! appsink drop=true sync=false"
)
cap = cv2.VideoCapture(pipeline, cv2.CAP_GSTREAMER)
if not cap.isOpened():
    raise RuntimeError("installed OpenCV: GStreamer open failed")
ok, frame = cap.read()
cap.release()
if not ok or frame is None:
    raise RuntimeError("installed OpenCV: GStreamer read failed")
print("Installed OpenCV CUDA + GStreamer: OK")
print("=" * 72)
PY

# Environment-wide pip check is deferred until CUDA 13 PyTorch and LeRobot source are installed.
cat > "$WHEEL_DIR/constraints-opencv.txt" <<EOF
opencv-python-headless==${PACKAGE_VERSION}
EOF

echo
echo "========================================================================"
echo "OpenCV CUDA + GStreamer installation: OK"
echo "Wheel:       $WHEEL"
echo "SHA256:      $(cut -d' ' -f1 "$WHEEL.sha256")"
echo "Build log:   $BUILD_LOG"
echo "Constraint:  $WHEEL_DIR/constraints-opencv.txt"
echo "========================================================================"

# OpenCV build時だけ追加したCUDA 13.2 library pathを戻す。PyTorch cu130は
# wheel同梱のCUDA 13 runtimeを優先し、最終検証ではOpenCVと同時importする。
if [[ -n "$ORIGINAL_LD_LIBRARY_PATH" ]]; then
  export LD_LIBRARY_PATH="$ORIGINAL_LD_LIBRARY_PATH"
else
  unset LD_LIBRARY_PATH
fi

# ===== PyTorch CUDA 13.0 + LeRobot 0.6.0 git source =====
# LeRobot 0.6.0はtorch<2.12を要求するため、CUDA 13系ではcu130版の
# torch 2.10.0 / torchvision 0.25.0を使用する。cu132版はtorch 2.12以降。

# 正しいcu130環境が既に動作している場合は、大容量PyTorch wheelの再取得を省略する。
PYTORCH_REUSE_OK=0
if [[ "$REUSE_PYTORCH_CU130" == "1" ]]; then
  # ERR trapが有効なため、`set +e`だけでは非0終了でon_errorが発火して停止する
  # （torch未導入の新規環境で必ず発生）。`if`の条件式として実行して終了コードを取得する。
  if python -P - <<'PY'
from importlib.metadata import PackageNotFoundError, distributions, version
import torch
import torchvision

if torch.__version__ != "2.10.0+cu130":
    raise SystemExit(1)
if torchvision.__version__ != "0.25.0+cu130":
    raise SystemExit(1)
if not (torch.version.cuda or "").startswith("13."):
    raise SystemExit(1)
if not torch.cuda.is_available():
    raise SystemExit(1)

cuda12 = {
    (dist.metadata.get("Name") or "").strip()
    for dist in distributions()
    if (dist.metadata.get("Name") or "").lower().endswith("-cu12")
}
if cuda12:
    raise SystemExit(1)

try:
    version("nvidia-cusparselt-cu13")
except PackageNotFoundError:
    raise SystemExit(1)

x = torch.randn((256, 256), device="cuda")
y = x @ x
torch.cuda.synchronize()
if not torch.isfinite(y).all():
    raise SystemExit(1)
PY
  then
    PYTORCH_REUSE_RC=0
  else
    PYTORCH_REUSE_RC=$?
  fi
  if [[ "$PYTORCH_REUSE_RC" -eq 0 ]]; then
    PYTORCH_REUSE_OK=1
    echo "既存のPyTorch 2.10.0+cu130環境を再利用します。"
  fi
fi

if [[ "$PYTORCH_REUSE_OK" -ne 1 ]]; then
  # 以前のcu12 wheelが残るとCUDA 13ライブラリと混在し、pip checkや実行時の
  # 動的リンクで問題になるため、torch本体と*-cu12配布物を先に除去する。
  python -m pip uninstall -y \
    torch torchvision torchaudio triton cuda-bindings cuda-pathfinder \
    >/dev/null 2>&1 || true

  mapfile -t CUDA12_PIP_PACKAGES < <(
    python - <<'PY'
from importlib.metadata import distributions

names = {
    (dist.metadata.get("Name") or "").strip()
    for dist in distributions()
}
for name in sorted(name for name in names if name.lower().endswith("-cu12")):
    print(name)
PY
  )
  if (( ${#CUDA12_PIP_PACKAGES[@]} > 0 )); then
    echo "既存のCUDA 12系pip packageを削除します: ${CUDA12_PIP_PACKAGES[*]}"
    python -m pip uninstall -y "${CUDA12_PIP_PACKAGES[@]}"
  fi

  PYTORCH_CONSTRAINTS="$TMP/constraints-pytorch-cu130.txt"
  cat > "$PYTORCH_CONSTRAINTS" <<EOF_CONSTRAINTS
numpy>=2.0.0,<2.3.0
packaging>=24.2,<26.0
setuptools>=71.0.0,<81.0.0
EOF_CONSTRAINTS

  python -m pip install --upgrade \
    pip \
    "setuptools>=71.0.0,<81.0.0" \
    wheel \
    "packaging>=24.2,<26.0"

  python -m pip install \
    --upgrade \
    --force-reinstall \
    --only-binary=:all: \
    --constraint "$PYTORCH_CONSTRAINTS" \
    "torch==${TORCH_VERSION}" \
    "torchvision==${TORCHVISION_VERSION}" \
    --index-url "$PYTORCH_INDEX_URL"

  # PyTorch indexから入るnumpyがLeRobotの上限を越えないよう、最後に固定する。
  python -m pip install --upgrade \
    "numpy>=2.0.0,<2.3.0" \
    "setuptools>=71.0.0,<81.0.0" \
    "packaging>=24.2,<26.0"
fi

python -P - <<'PY'
from importlib.metadata import PackageNotFoundError, distributions, version
import torch
import torchvision

print("PyTorch:", torch.__version__)
print("Torchvision:", torchvision.__version__)
print("CUDA build:", torch.version.cuda)
print("CUDA available:", torch.cuda.is_available())
print("CUDA arch list:", torch.cuda.get_arch_list())

if torch.__version__ != "2.10.0+cu130":
    raise RuntimeError(f"Unexpected PyTorch build: {torch.__version__}")
if torchvision.__version__ != "0.25.0+cu130":
    raise RuntimeError(f"Unexpected torchvision build: {torchvision.__version__}")
if not (torch.version.cuda or "").startswith("13."):
    raise RuntimeError(f"PyTorch is not a CUDA 13 build: {torch.version.cuda}")
if not torch.cuda.is_available():
    raise RuntimeError("PyTorch CUDAが利用できません")

cuda12 = sorted({
    (dist.metadata.get("Name") or "").strip()
    for dist in distributions()
    if (dist.metadata.get("Name") or "").lower().endswith("-cu12")
})
if cuda12:
    raise RuntimeError(f"CUDA 12系pip packageが残っています: {cuda12}")

try:
    print("cuSPARSELt CUDA 13:", version("nvidia-cusparselt-cu13"))
except PackageNotFoundError as exc:
    raise RuntimeError("nvidia-cusparselt-cu13が導入されていません") from exc

# CUDA availabilityだけでなく、Jetson GPU上でGEMMと畳み込みを実行する。
x = torch.randn((512, 512), device="cuda")
y = x @ x
conv = torch.nn.Conv2d(3, 16, 3, padding=1, device="cuda")
z = conv(torch.randn((1, 3, 64, 64), device="cuda"))
torch.cuda.synchronize()
if not torch.isfinite(y).all() or not torch.isfinite(z).all():
    raise RuntimeError("PyTorch CUDA演算でNaN/Infを検出しました")

print("GPU:", torch.cuda.get_device_name(0))
print("GPU capability:", torch.cuda.get_device_capability(0))
major, minor = torch.cuda.get_device_capability(0)
if f"sm_{major}{minor}" not in torch.cuda.get_arch_list():
    raise RuntimeError(f"PyTorch wheelにsm_{major}{minor}のkernelが含まれていません")
print("PyTorch CUDA 13 kernels: OK")
PY

# ----- Clone and patch LeRobot v0.6.0 for CUDA 13 -----
mkdir -p "$(dirname "$LEROBOT_SRC")"
if [[ -d "$LEROBOT_SRC/.git" ]]; then
  echo "LeRobot sourceをv0.6.0へ更新します: $LEROBOT_SRC"
  git -C "$LEROBOT_SRC" fetch --depth 1 origin tag "$LEROBOT_GIT_TAG"
  git -C "$LEROBOT_SRC" checkout --force "$LEROBOT_GIT_TAG"
  git -C "$LEROBOT_SRC" reset --hard "$LEROBOT_GIT_TAG"
  git -C "$LEROBOT_SRC" clean -fdx
else
  [[ ! -e "$LEROBOT_SRC" ]] \
    || fail "LeRobot source pathがgit repositoryではありません: $LEROBOT_SRC"
  git clone --depth 1 --branch "$LEROBOT_GIT_TAG" \
    "$LEROBOT_GIT_URL" "$LEROBOT_SRC"
fi

LEROBOT_PYPROJECT="$LEROBOT_SRC/pyproject.toml"
[[ -f "$LEROBOT_PYPROJECT" ]] || fail "LeRobot pyproject.tomlがありません"

python - "$LEROBOT_PYPROJECT" <<'PY'
from pathlib import Path
import sys

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")

replacements = {
    'requires = ["setuptools"]': 'requires = ["setuptools>=71.0.0,<81.0.0"]',
    '"torch>=2.7,<2.12.0",': '"torch==2.10.0+cu130",',
    '"torchvision>=0.22.0,<0.27.0",': '"torchvision==0.25.0+cu130",',
    '# cu128 wheels keep broad hardware reach; the driver floor is 570.86.':
        '# Jetson CUDA 13 installation uses the cu130 wheel index.',
    'name = "pytorch-cu128"': 'name = "pytorch-cu130"',
    'url = "https://download.pytorch.org/whl/cu128"': 'url = "https://download.pytorch.org/whl/cu130"',
    '{ index = "pytorch-cu128", marker = "sys_platform == \'linux\'" }':
        '{ index = "pytorch-cu130", marker = "sys_platform == \'linux\'" }',
}

for old, new in replacements.items():
    count = text.count(old)
    if count == 0:
        raise SystemExit(f"patch target not found: {old}")
    text = text.replace(old, new)

# Jetson aarch64ではtorchcodecを使わず、LeRobotのPyAV fallbackを使う。
torchcodec_line = (
    '    "torchcodec>=0.11.0,<0.12.0; sys_platform == \'linux\' and '
    '(platform_machine == \'aarch64\' or platform_machine == \'arm64\')",\n'
)
if torchcodec_line in text:
    text = text.replace(torchcodec_line, "")
else:
    raise SystemExit("aarch64 torchcodec dependency line not found")

path.write_text(text, encoding="utf-8")
PY

# upstreamのuv.lockはCUDA 12系indexを前提にしているため、このJetson用cloneでは使わない。
rm -f "$LEROBOT_SRC/uv.lock"
git -C "$LEROBOT_SRC" diff -- pyproject.toml > "$LEROBOT_SRC/jetson-cu130.patch"

RUNTIME_CONSTRAINTS="$WHEEL_DIR/constraints-jetson-cu130.txt"
cat > "$RUNTIME_CONSTRAINTS" <<EOF_CONSTRAINTS
torch==${TORCH_VERSION}
torchvision==${TORCHVISION_VERSION}
numpy>=2.0.0,<2.3.0
opencv-python-headless==${PACKAGE_VERSION}
packaging>=24.2,<26.0
setuptools>=71.0.0,<81.0.0
EOF_CONSTRAINTS

# LeRobot core dependencies。torch/torchvision/OpenCVは上で固定済み。
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  --upgrade-strategy only-if-needed \
  "Pillow>=10.0.0,<13.0.0" \
  "einops>=0.8.0,<0.9.0" \
  "draccus==0.10.0" \
  "huggingface-hub>=1.0.0,<2.0.0" \
  "requests>=2.32.0,<3.0.0" \
  "gymnasium>=1.1.1,<2.0.0" \
  "safetensors>=0.4.3,<1.0.0" \
  "termcolor>=2.4.0,<4.0.0" \
  "tqdm>=4.66.0,<5.0.0" \
  "cmake>=3.29.0.1,<4.2.0"

python -m pip uninstall -y lerobot >/dev/null 2>&1 || true
python -m pip install \
  --editable "$LEROBOT_SRC" \
  --no-deps \
  --no-build-isolation

LEROBOT_EXPECTED_SRC="$LEROBOT_SRC" python -P - <<'PY'
from importlib.metadata import version
from pathlib import Path
import os
import lerobot

source_root = Path(os.environ["LEROBOT_EXPECTED_SRC"]).resolve()
module_path = Path(lerobot.__file__).resolve()
print("LeRobot:", version("lerobot"))
print("LeRobot source:", module_path)

if version("lerobot") != "0.6.0":
    raise RuntimeError(f"LeRobot version mismatch: {version('lerobot')}")
if source_root not in module_path.parents:
    raise RuntimeError(f"LeRobotがgit cloneから読み込まれていません: {module_path}")

print("LeRobot git source install: OK")
PY

# ===== LeRobot 0.6.0 optional dependencies =====
# Training: lerobot-train / Accelerate / optional W&B integration
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  --upgrade-strategy only-if-needed \
  "accelerate>=1.14.0,<2.0.0" \
  "wandb>=0.24.0,<0.28.0"

# Dataset / recording / visualization dependencies
# torchcodec is intentionally not installed on this Jetson configuration;
# LeRobot falls back to PyAV for video decoding.
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  "datasets>=4.7.0,<5.0.0" \
  "pandas>=2.0.0,<3.0.0" \
  "pyarrow>=21.0.0,<30.0.0" \
  "av>=15.0.0,<16.0.0" \
  "jsonlines>=4.0.0,<5.0.0" \
  "rerun-sdk>=0.24.0,<0.34.0" \
  "pynput>=1.7.8,<1.9.0"

# SO-101 / Feetech / Dynamixel motor dependencies
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  "deepdiff>=7.0.1,<9.0.0" \
  "pyserial>=3.5,<4.0" \
  "feetech-servo-sdk>=1.0.0,<2.0.0" \
  "dynamixel-sdk>=3.7.31,<3.9.0"

# Diffusion policy (lerobot[diffusion]) + PushT simulation (lerobot[pusht])
# lerobot-train --policy.type=diffusion と lerobot-eval --env.type=pusht 用。
# NOTE: LeRobot 0.6.0のlerobot-evalはasync vector envのworkerでgym_pushtを
#       登録できないため、評価時は --eval.use_async_envs=false を指定する。
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  "diffusers>=0.27.2,<0.36.0" \
  "gym-pusht>=0.1.5,<0.2.0" \
  "pymunk>=6.6.0,<7.0.0"

# Verify optional packages and ensure the custom CUDA/GStreamer OpenCV was not replaced.
EXPECTED_OPENCV_VERSION="$PACKAGE_VERSION" python -P - <<'PY'
from importlib.metadata import PackageNotFoundError, version
import os
import cv2
import torch

packages = (
    "accelerate",
    "wandb",
    "datasets",
    "pandas",
    "pyarrow",
    "av",
    "jsonlines",
    "rerun-sdk",
    "pynput",
    "deepdiff",
    "pyserial",
    "feetech-servo-sdk",
    "dynamixel-sdk",
    "diffusers",
    "gym-pusht",
    "pymunk",
)

print("=" * 72)
print("LeRobot optional dependency verification")
for package in packages:
    try:
        print(f"{package}: {version(package)}")
    except PackageNotFoundError as exc:
        raise RuntimeError(f"Required package is missing: {package}") from exc

opencv_package_version = version("opencv-python-headless")
expected_opencv_version = os.environ["EXPECTED_OPENCV_VERSION"]
if opencv_package_version != expected_opencv_version:
    raise RuntimeError(
        "Custom OpenCV was replaced: "
        f"expected={expected_opencv_version}, actual={opencv_package_version}"
    )

build_info = cv2.getBuildInformation()

def feature(name: str) -> str:
    lines = [
        line.strip()
        for line in build_info.splitlines()
        if line.strip().startswith(name + ":")
    ]
    return lines[0] if lines else f"{name}: not found"

cuda_feature = feature("NVIDIA CUDA")
gstreamer_feature = feature("GStreamer")

print("OpenCV package:", opencv_package_version)
print("OpenCV:", cv2.__version__)
print(cuda_feature)
print(gstreamer_feature)
print("OpenCV CUDA devices:", cv2.cuda.getCudaEnabledDeviceCount())
print("PyTorch:", torch.__version__)
print("PyTorch CUDA build:", torch.version.cuda)
print("PyTorch CUDA:", torch.cuda.is_available())

from importlib.metadata import distributions
cuda12_packages = sorted({
    (dist.metadata.get("Name") or "").strip()
    for dist in distributions()
    if (dist.metadata.get("Name") or "").lower().endswith("-cu12")
})
if cuda12_packages:
    raise RuntimeError(f"CUDA 12系pip packageが残っています: {cuda12_packages}")
if torch.__version__ != "2.10.0+cu130":
    raise RuntimeError(f"Unexpected PyTorch build: {torch.__version__}")
if not (torch.version.cuda or "").startswith("13."):
    raise RuntimeError(f"PyTorch is not CUDA 13: {torch.version.cuda}")

if "YES" not in cuda_feature:
    raise RuntimeError("OpenCV CUDA support is no longer enabled")
if "YES" not in gstreamer_feature:
    raise RuntimeError("OpenCV GStreamer support is no longer enabled")
if cv2.cuda.getCudaEnabledDeviceCount() < 1:
    raise RuntimeError("OpenCV cannot access a CUDA device")
if not torch.cuda.is_available():
    raise RuntimeError("PyTorch CUDA is unavailable")

import gymnasium as gym
import gym_pusht  # noqa: F401  (registers gym_pusht/PushT-v0)
from lerobot.policies.diffusion.modeling_diffusion import DiffusionPolicy  # noqa: F401
env = gym.make("gym_pusht/PushT-v0", obs_type="pixels_agent_pos")
obs, _ = env.reset(seed=0)
env.close()
print("Diffusion policy import + PushT env:", sorted(obs.keys()))

print("LeRobot dependencies + CUDA/GStreamer verification: OK")
print("=" * 72)
PY

# pip checkで、公式aarch64 wheelのnvidia-cusparselt-cu13が内部wheel tagの
# 不整合により「not supported on this platform」と報告される場合がある。
# 実CUDAテスト済みで、かつこの1件だけなら警告として継続する。
#
# ERR trapが有効なため、単純な `set +e` では非0終了時にon_errorが発火する。
# `if` の条件式として実行するとERR trapの対象外になり、終了コードを安全に取得できる。
PIP_CHECK_LOG="$WHEEL_DIR/pip-check.log"
if python -m pip check >"$PIP_CHECK_LOG" 2>&1; then
  PIP_CHECK_RC=0
else
  PIP_CHECK_RC=$?
fi

if [[ "$PIP_CHECK_RC" -eq 0 ]]; then
  cat "$PIP_CHECK_LOG"
else
  PIP_CHECK_UNEXPECTED="$(
    awk '
      NF == 0 { next }
      /^nvidia-cusparselt-cu13 [0-9]+([.][0-9]+)* is not supported on this platform$/ { next }
      { print }
    ' "$PIP_CHECK_LOG"
  )"

  if [[ -z "$PIP_CHECK_UNEXPECTED" ]]; then
    echo "WARNING: pip checkのnvidia-cusparselt-cu13 platform判定だけを許容します。" >&2
    cat "$PIP_CHECK_LOG" >&2

    python -P - <<'PY'
from importlib.metadata import distribution, version
from pathlib import Path
import platform

name = "nvidia-cusparselt-cu13"
dist = distribution(name)
wheel_metadata = dist.read_text("WHEEL") or ""
libraries = [
    Path(dist.locate_file(file)).resolve()
    for file in (dist.files or [])
    if "libcusparseLt.so" in str(file)
]

print("Platform:", platform.machine())
print(f"{name}:", version(name))
print("WHEEL metadata:")
print(wheel_metadata.strip())
print("cuSPARSELt libraries:")
for library in libraries:
    print(" ", library)

if platform.machine().lower() not in {"aarch64", "arm64"}:
    raise RuntimeError(f"Unexpected platform: {platform.machine()}")
if not libraries:
    raise RuntimeError("nvidia-cusparselt-cu13内にlibcusparseLt.soがありません")
if not all(library.is_file() for library in libraries):
    raise RuntimeError("nvidia-cusparselt-cu13の共有ライブラリが欠損しています")

print("nvidia-cusparselt-cu13 payload verification: OK")
PY
  else
    cat "$PIP_CHECK_LOG" >&2
    fail "pip checkで許容対象以外の依存関係エラーが見つかりました"
  fi
fi

# モデルを事前ダウンロード
python - <<'PY'
import torchvision
for name in ("resnet18", "resnet50"):
    torchvision.models.get_model(name, weights="DEFAULT")
PY

# ===== ttyACM0/1 を 0666 に固定する udev ルール =====
sudo tee /etc/udev/rules.d/99-otterarm-ttyacm.rules >/dev/null <<'EOF'
KERNEL=="ttyACM0", MODE="0666"
KERNEL=="ttyACM1", MODE="0666"
EOF
sudo udevadm control --reload-rules
sudo udevadm trigger   # 既存デバイスにも即適用

# Claude code
curl -fsSL https://deb.nodesource.com/setup_lts.x | sudo -E bash -
sudo apt-get install -y nodejs
sudo npm install -g @anthropic-ai/claude-code

# ===== USBオーディオ出力の自動選択（PulseAudio / PipeWire互換） =====
# USBスピーカー名を固定せず、pactlからUSB接続のsinkを自動検出する。
# 複数のUSBオーディオ出力がある場合は、必要に応じて ~/.bashrc の
# このブロックより前に以下を設定する。
#   export USB_AUDIO_SINK_PATTERN='C-Media|Jabra|USB Audio'
# 音声確認を無効化する場合:
#   export USB_AUDIO_WARMUP=0
sudo apt-get install -y pulseaudio-utils speech-dispatcher

BASHRC_FILE="$HOME/.bashrc"
USB_AUDIO_BEGIN='# >>> lerobot USB audio auto-select >>>'
USB_AUDIO_END='# <<< lerobot USB audio auto-select <<<'
touch "$BASHRC_FILE"

# 再実行時は既存の管理ブロックを置換する。
# 以前の固定デバイス名による設定とwarmup行も削除する。
BASHRC_TMP="$(mktemp)"
awk -v begin="$USB_AUDIO_BEGIN" -v end="$USB_AUDIO_END" '
  $0 == begin { skip = 1; next }
  $0 == end   { skip = 0; next }
  skip        { next }
  /^[[:space:]]*pactl[[:space:]]+set-default-sink[[:space:]]+alsa_output\.usb-/ { next }
  /^[[:space:]]*spd-say[[:space:]]+.*warmup record/ { next }
  { print }
' "$BASHRC_FILE" > "$BASHRC_TMP"
cat "$BASHRC_TMP" > "$BASHRC_FILE"
rm -f "$BASHRC_TMP"

cat >> "$BASHRC_FILE" <<'BASHRC'
# >>> lerobot USB audio auto-select >>>
# PulseAudioとPipeWireのpactl互換レイヤーの両方に対応する。
# 複数のUSB sinkがある場合は、正規表現で優先デバイスを指定できる。
#   export USB_AUDIO_SINK_PATTERN='C-Media|Jabra|USB Audio'
# 音声確認を無効化する場合:
#   export USB_AUDIO_WARMUP=0

_lerobot_find_usb_sink() {
    local sink=""
    local sink_list=""

    sink_list="$(pactl list short sinks 2>/dev/null || true)"
    [[ -n "$sink_list" ]] || return 1

    # 明示したパターンを最優先する。
    if [[ -n "${USB_AUDIO_SINK_PATTERN:-}" ]]; then
        sink="$(
            printf '%s\n' "$sink_list" |
                awk -v pattern="$USB_AUDIO_SINK_PATTERN" '
                    BEGIN { pattern = tolower(pattern) }
                    tolower($2) ~ pattern && $NF == "RUNNING" { print $2; exit }
                '
        )"
        if [[ -z "$sink" ]]; then
            sink="$(
                printf '%s\n' "$sink_list" |
                    awk -v pattern="$USB_AUDIO_SINK_PATTERN" '
                        BEGIN { pattern = tolower(pattern) }
                        tolower($2) ~ pattern { print $2; exit }
                    '
            )"
        fi
    fi

    # 一般的なALSA USB sink名。まずRUNNING中のデバイスを優先する。
    if [[ -z "$sink" ]]; then
        sink="$(
            printf '%s\n' "$sink_list" |
                awk '$2 ~ /^alsa_output\.usb-/ && $NF == "RUNNING" { print $2; exit }'
        )"
    fi
    if [[ -z "$sink" ]]; then
        sink="$(
            printf '%s\n' "$sink_list" |
                awk '$2 ~ /^alsa_output\.usb-/ { print $2; exit }'
        )"
    fi

    # sink名にusbが入らない実装向けに、device.busプロパティも確認する。
    if [[ -z "$sink" ]]; then
        sink="$(
            pactl list sinks 2>/dev/null |
                awk '
                    /^Sink #[0-9]+/ {
                        name = ""
                        is_usb = 0
                    }
                    /^[[:space:]]*Name:[[:space:]]+/ {
                        name = $2
                    }
                    /device\.bus[[:space:]]*=[[:space:]]*"usb"/ {
                        is_usb = 1
                    }
                    is_usb && name != "" {
                        print name
                        exit
                    }
                '
        )"
    fi

    [[ -n "$sink" ]] || return 1
    printf '%s\n' "$sink"
}

select_usb_audio_sink() {
    [[ "${USB_AUDIO_AUTOSELECT:-1}" != "0" ]] || return 0
    command -v pactl >/dev/null 2>&1 || return 0

    local attempt=""
    local sink=""
    local current_sink=""
    local sink_input=""
    local changed=0

    # GUIログイン直後など、音声サーバーの起動を少し待つ。
    for attempt in {1..20}; do
        if pactl info >/dev/null 2>&1; then
            break
        fi
        sleep 0.25
    done
    pactl info >/dev/null 2>&1 || return 0

    sink="$(_lerobot_find_usb_sink || true)"
    [[ -n "$sink" ]] || return 0

    current_sink="$(pactl get-default-sink 2>/dev/null || true)"
    if [[ -z "$current_sink" ]]; then
        current_sink="$(
            pactl info 2>/dev/null |
                sed -n 's/^Default Sink:[[:space:]]*//p' |
                head -n 1
        )"
    fi

    if [[ "$current_sink" != "$sink" ]]; then
        pactl set-default-sink "$sink" >/dev/null 2>&1 || return 0
        changed=1
    fi

    # 既に再生中のストリームも、新しいUSB sinkへ移動する。
    while read -r sink_input _; do
        [[ "$sink_input" =~ ^[0-9]+$ ]] || continue
        pactl move-sink-input "$sink_input" "$sink" >/dev/null 2>&1 || true
    done < <(pactl list short sink-inputs 2>/dev/null || true)

    # 既定sinkを変更したときだけ音声確認する。端末を開くたびには発声しない。
    if (( changed )) && [[ "${USB_AUDIO_WARMUP:-1}" != "0" ]] && command -v spd-say >/dev/null 2>&1; then
        timeout 8s spd-say -w "${USB_AUDIO_WARMUP_TEXT:-warmup record}" \
            >/dev/null 2>&1 || true
    fi

    if [[ "${USB_AUDIO_VERBOSE:-0}" == "1" ]]; then
        printf 'USB audio default sink: %s\n' "$sink"
    fi
}

select_usb_audio_sink
# <<< lerobot USB audio auto-select <<<
BASHRC

# インストール直後にも、追加したブロックだけを読み込んで適用する。
USB_AUDIO_SNIPPET="$(mktemp)"
awk -v begin="$USB_AUDIO_BEGIN" -v end="$USB_AUDIO_END" '
  $0 == begin { copy = 1 }
  copy        { print }
  $0 == end   { exit }
' "$BASHRC_FILE" > "$USB_AUDIO_SNIPPET"
# shellcheck disable=SC1090
source "$USB_AUDIO_SNIPPET" || true
rm -f "$USB_AUDIO_SNIPPET"

echo "USB audio auto-selectを $BASHRC_FILE に追加しました。"

# ===== Jetson USB device-mode network permanent repair =====
# nv-l4t-usb-device-mode-runtime.serviceの起動後に、usb1をl4tbr0へ戻し、
# Jetson側のUSB Ethernetアドレスを192.168.55.1/24へ設定する。
# この処理はUSB Ethernet経由のSSH接続を一時的に切断する可能性があるため、
# 長時間のOpenCVビルド等がすべて完了した最後に実行する。
USB_NET_IFACE="${USB_NET_IFACE:-usb1}"
USB_NET_BRIDGE="${USB_NET_BRIDGE:-l4tbr0}"
USB_NET_ADDRESS="${USB_NET_ADDRESS:-192.168.55.1/24}"
USB_NET_FIX_SCRIPT="/usr/local/sbin/fix-l4t-usb1.sh"
USB_NET_RUNTIME_UNIT="nv-l4t-usb-device-mode-runtime.service"
USB_NET_MODE_UNIT="nv-l4t-usb-device-mode.service"
USB_NET_DROPIN_DIR="/etc/systemd/system/${USB_NET_RUNTIME_UNIT}.d"
USB_NET_DROPIN_FILE="${USB_NET_DROPIN_DIR}/10-usb1-fix.conf"

command -v ip >/dev/null 2>&1 || fail "ipコマンドがありません。iproute2を確認してください"
command -v bridge >/dev/null 2>&1 || fail "bridgeコマンドがありません。iproute2を確認してください"

for unit in "$USB_NET_MODE_UNIT" "$USB_NET_RUNTIME_UNIT"; do
  systemctl cat "$unit" >/dev/null 2>&1 \
    || fail "Jetson USB device-mode unitが見つかりません: $unit"
done

sudo tee "$USB_NET_FIX_SCRIPT" >/dev/null <<EOF
#!/bin/sh
set -u
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

USB_IFACE="${USB_NET_IFACE}"
USB_BRIDGE="${USB_NET_BRIDGE}"
USB_ADDRESS="${USB_NET_ADDRESS}"

for i in \$(seq 1 20); do
    if [ -e "/sys/class/net/\$USB_IFACE" ] &&
       [ -e "/sys/class/net/\$USB_BRIDGE" ]; then

        ip link set "\$USB_IFACE" nomaster 2>/dev/null || true
        ip address del "\$USB_ADDRESS" dev "\$USB_IFACE" 2>/dev/null || true
        ip link set "\$USB_IFACE" master "\$USB_BRIDGE"
        ip link set "\$USB_IFACE" up

        ip link set "\$USB_BRIDGE" up
        ip address replace "\$USB_ADDRESS" dev "\$USB_BRIDGE"

        MASTER_PATH="\$(readlink -f "/sys/class/net/\$USB_IFACE/master" 2>/dev/null || true)"
        MASTER_NAME="\${MASTER_PATH##*/}"
        if [ "\$MASTER_NAME" = "\$USB_BRIDGE" ] &&
           ip -4 -o address show dev "\$USB_BRIDGE" | grep -Fq "\$USB_ADDRESS"; then
            logger -t fix-l4t-usb1 "\$USB_IFACE attached to \$USB_BRIDGE with \$USB_ADDRESS"
            exit 0
        fi
    fi

    sleep 1
done

logger -t fix-l4t-usb1 "failed to configure \$USB_IFACE -> \$USB_BRIDGE (\$USB_ADDRESS)"
exit 1
EOF

sudo chmod 0755 "$USB_NET_FIX_SCRIPT"

sudo mkdir -p "$USB_NET_DROPIN_DIR"
sudo tee "$USB_NET_DROPIN_FILE" >/dev/null <<EOF
[Service]
ExecStartPost=${USB_NET_FIX_SCRIPT}
EOF

if [[ -n "${SSH_CONNECTION:-}" ]]; then
  read -r _ssh_client _ssh_client_port _ssh_server _ssh_server_port <<<"$SSH_CONNECTION"
  if [[ "${_ssh_server:-}" == "${USB_NET_ADDRESS%/*}" ]]; then
    echo "WARNING: 現在のSSH接続はUSB Ethernet (${_ssh_server}) 経由です。" >&2
    echo "USB device-mode serviceの再起動中に接続が一時切断される可能性があります。" >&2
  fi
fi

sudo systemctl daemon-reload
sudo systemctl restart "$USB_NET_MODE_UNIT"
sudo systemctl restart "$USB_NET_RUNTIME_UNIT"

# ExecStartPostが適用済みでも、現在のinterfaceへ即時・冪等に再適用する。
sudo "$USB_NET_FIX_SCRIPT"

USB_NET_MASTER="$(basename "$(readlink -f "/sys/class/net/${USB_NET_IFACE}/master" 2>/dev/null || true)")"
[[ "$USB_NET_MASTER" == "$USB_NET_BRIDGE" ]] \
  || fail "$USB_NET_IFACE が $USB_NET_BRIDGE に接続されていません: ${USB_NET_MASTER:-none}"
ip -4 -o address show dev "$USB_NET_BRIDGE" | grep -Fq "$USB_NET_ADDRESS" \
  || fail "$USB_NET_BRIDGE に $USB_NET_ADDRESS が設定されていません"

echo "========================================================================"
echo "Jetson USB device-mode network: OK"
echo "Interface: $USB_NET_IFACE"
echo "Bridge:    $USB_NET_BRIDGE"
echo "Address:   $USB_NET_ADDRESS"
echo "Drop-in:   $USB_NET_DROPIN_FILE"
echo "========================================================================"

# 最終確認（USBケーブル未接続時はcarrier=0でも設定自体は正常）。
ip -br link show "$USB_NET_IFACE"
bridge link show dev "$USB_NET_IFACE"
ip -br address show "$USB_NET_BRIDGE"
if [[ -r "/sys/class/net/${USB_NET_IFACE}/carrier" ]]; then
  printf '%s carrier: ' "$USB_NET_IFACE"
  cat "/sys/class/net/${USB_NET_IFACE}/carrier"
else
  echo "$USB_NET_IFACE carrier: unavailable"
fi

echo
echo "Persistent output wheel/log directory: $WHEEL_DIR"
echo "Temporary workspace scheduled for deletion: $TMP"
echo "========================================================================"
echo "Installation completed"
echo "Conda:       $(conda --version)"
echo "Environment: $TARGET_ENV ($TARGET_PREFIX)"
echo "Python:      $TARGET_PYTHON_VERSION"
echo "LeRobot:     $(python -c 'import importlib.metadata as m; print(m.version("lerobot"))')"
echo "LeRobot src: $LEROBOT_SRC"
echo "PyTorch:     $(python -c 'import torch; print(torch.__version__)')"
echo "OpenCV:      $(python -c 'import importlib.metadata as m; print(m.version("opencv-python-headless"))')"
echo "USB network: ${USB_NET_ADDRESS} via USB gadget"
echo "========================================================================"

"""


def _bool_env(value: bool) -> str:
    return "1" if value else "0"


def _env_assignment(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("--env は KEY=VALUE 形式で指定してください")
    key, val = value.split("=", 1)
    if not key or not key.replace("_", "a").isalnum() or key[0].isdigit():
        raise argparse.ArgumentTypeError(f"無効な環境変数名です: {key!r}")
    return key, val


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "JetPack 7.2.x / Jetson AGX Thor (Orin対応)へLeRobot 0.6.0、PyTorch cu130、"
            "CUDA+GStreamer対応OpenCVを導入します。"
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--target-env", default="lerobot", help="Conda環境名")
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 2, help="OpenCVビルド並列数")
    parser.add_argument(
        "--miniconda-dir",
        type=Path,
        default=Path.home() / "miniconda",
        help="Minicondaのインストール先",
    )
    parser.add_argument(
        "--wheel-dir",
        type=Path,
        default=Path.home() / "wheels/opencv-jp72-py313-v3",
        help="OpenCV Wheelとログの永続保存先",
    )
    parser.add_argument(
        "--lerobot-src",
        type=Path,
        default=Path.home() / "src/lerobot-0.6.0-cu130",
        help="LeRobot v0.6.0のGit clone先",
    )
    parser.add_argument(
        "--tmp-parent",
        type=Path,
        default=Path(os.environ.get("TMPDIR", "/tmp")),
        help="一時作業ディレクトリの親",
    )
    parser.add_argument(
        "--cuda-home-override",
        type=Path,
        help="CUDA 13.2の場所を明示（例: /usr/local/cuda-13.2）",
    )
    parser.add_argument(
        "--cuda-arch-bin",
        help="GPU compute capabilityを明示（Thor: 11.0, Orin: 8.7）。省略時は自動検出",
    )
    parser.add_argument(
        "--reuse-opencv-wheel",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="既存のCUDA+GStreamer対応OpenCV Wheelを再利用",
    )
    parser.add_argument(
        "--reuse-pytorch-cu130",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="既存のPyTorch 2.10.0+cu130環境を再利用",
    )
    parser.add_argument(
        "--usb-audio-sink-pattern",
        help="複数USB音声出力がある場合の優先正規表現",
    )
    parser.add_argument(
        "--usb-audio-autoselect",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="USBスピーカーを既定出力へ自動選択",
    )
    parser.add_argument(
        "--usb-audio-warmup",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="USB出力変更時に音声確認を実行",
    )
    parser.add_argument(
        "--usb-net-iface", default="usb1", help="USB gadgetネットワークinterface"
    )
    parser.add_argument(
        "--usb-net-bridge", default="l4tbr0", help="USB gadget bridge"
    )
    parser.add_argument(
        "--usb-net-address",
        default="192.168.55.1/24",
        help="Jetson側USB Ethernetアドレス",
    )
    parser.add_argument(
        "--cwd",
        type=Path,
        default=Path.home(),
        help="インストーラー実行時の作業ディレクトリ",
    )
    parser.add_argument(
        "--env",
        action="append",
        default=[],
        type=_env_assignment,
        metavar="KEY=VALUE",
        help="追加の環境変数。複数回指定可能",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="設定と実行方法だけを表示し、変更を行わない",
    )
    parser.add_argument(
        "--print-bash",
        action="store_true",
        help="内蔵Bashインストーラーを標準出力へ表示して終了",
    )
    return parser


def build_environment(args: argparse.Namespace) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "TARGET_ENV": args.target_env,
            "JOBS": str(args.jobs),
            "MINICONDA_DIR": str(args.miniconda_dir.expanduser().resolve()),
            "WHEEL_DIR": str(args.wheel_dir.expanduser().resolve()),
            "LEROBOT_SRC": str(args.lerobot_src.expanduser().resolve()),
            "TMP_PARENT": str(args.tmp_parent.expanduser().resolve()),
            "REUSE_OPENCV_WHEEL": _bool_env(args.reuse_opencv_wheel),
            "REUSE_PYTORCH_CU130": _bool_env(args.reuse_pytorch_cu130),
            "USB_AUDIO_AUTOSELECT": _bool_env(args.usb_audio_autoselect),
            "USB_AUDIO_WARMUP": _bool_env(args.usb_audio_warmup),
            "USB_NET_IFACE": args.usb_net_iface,
            "USB_NET_BRIDGE": args.usb_net_bridge,
            "USB_NET_ADDRESS": args.usb_net_address,
        }
    )
    if args.cuda_home_override:
        env["CUDA_HOME_OVERRIDE"] = str(args.cuda_home_override.expanduser().resolve())
    if args.cuda_arch_bin:
        env["CUDA_ARCH_BIN"] = args.cuda_arch_bin
    if args.usb_audio_sink_pattern:
        env["USB_AUDIO_SINK_PATTERN"] = args.usb_audio_sink_pattern
    for key, value in args.env:
        env[key] = value
    return env


def _summary(env: dict[str, str], cwd: Path) -> str:
    keys = (
        "TARGET_ENV",
        "JOBS",
        "MINICONDA_DIR",
        "WHEEL_DIR",
        "LEROBOT_SRC",
        "TMP_PARENT",
        "CUDA_HOME_OVERRIDE",
        "CUDA_ARCH_BIN",
        "REUSE_OPENCV_WHEEL",
        "REUSE_PYTORCH_CU130",
        "USB_AUDIO_AUTOSELECT",
        "USB_AUDIO_WARMUP",
        "USB_AUDIO_SINK_PATTERN",
        "USB_NET_IFACE",
        "USB_NET_BRIDGE",
        "USB_NET_ADDRESS",
    )
    lines = [f"Installer v{INSTALLER_VERSION}", f"cwd={cwd}"]
    lines.extend(f"{key}={env[key]}" for key in keys if key in env)
    return "\n".join(lines)


def run_installer(env: dict[str, str], cwd: Path) -> int:
    cwd = cwd.expanduser().resolve()
    if not cwd.is_dir():
        raise FileNotFoundError(f"作業ディレクトリがありません: {cwd}")

    tmp_parent = Path(env["TMP_PARENT"])
    tmp_parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="lerobot-skill-launcher.", dir=tmp_parent) as td:
        bash_path = Path(td) / f"install_lerobot_v{INSTALLER_VERSION}.sh"
        bash_path.write_text(INSTALLER_BASH.lstrip("\n"), encoding="utf-8")
        bash_path.chmod(0o755)

        print(_summary(env, cwd), flush=True)
        print(f"exec: {shlex.join(['/usr/bin/env', 'bash', str(bash_path)])}", flush=True)

        proc = subprocess.Popen(
            ["/usr/bin/env", "bash", str(bash_path)],
            cwd=cwd,
            env=env,
        )

        def forward(sig: int, _frame: object) -> None:
            if proc.poll() is None:
                proc.send_signal(sig)

        old_handlers: dict[int, signal.Handlers] = {}
        for sig in (signal.SIGINT, signal.SIGTERM):
            old_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, forward)

        try:
            return proc.wait()
        finally:
            for sig, handler in old_handlers.items():
                signal.signal(sig, handler)


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.jobs < 1:
        parser.error("--jobs は1以上で指定してください")

    if args.print_bash:
        sys.stdout.write(INSTALLER_BASH.lstrip("\n"))
        return 0

    env = build_environment(args)
    cwd = args.cwd.expanduser().resolve()

    if args.dry_run:
        print(_summary(env, cwd))
        print("dry-run: システム変更は行っていません。")
        return 0

    try:
        return run_installer(env, cwd)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
