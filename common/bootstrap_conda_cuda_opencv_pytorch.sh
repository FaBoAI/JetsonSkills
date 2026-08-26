# jetracer-installer と lerobot-installer で共有するインストール基盤 (テンプレート)。
#
# このファイルは直接実行しない。install_jetracer.py / install_lerobot.py が
# ビルド時に読み込み、@@...@@ プレースホルダーを置換したうえで、各インストーラー
# 自身のヘッダー（shebang, set -Eeuo pipefail, on_error/fail(), 呼び出し元固有の
# 変数）に続けて1本のbashスクリプトへ連結する。呼び出し元は連結前に以下を
# 満たすこと:
#   - set -Eeuo pipefail 済み / on_error・fail() 定義済み
#   - 以下のプレースホルダーを置換済み:
#       @@TARGET_ENV_DEFAULT@@  Conda環境名のデフォルト値 (例: jetracer)
#       @@TMP_LABEL@@           一時ワークスペースの prefix (例: jetracer-jp72)
#       @@BASHRC_LABEL@@        ~/.bashrc 自動activateブロックのラベル
#   - EXTRA_APT_PACKAGES (任意, スペース区切り) を必要に応じ事前に export
#
# 内容: Miniconda / JetPack 7.2確認 / システム依存パッケージ / CUDA 13.2検出 /
# GStreamer疎通確認 / CUDA+GStreamer対応OpenCVカスタムWheelのビルド・検証 /
# PyTorch cu130の導入・検証・constraintファイル出力、まで。プロジェクト固有の処理
# (LeRobotソースのclone、JetRacerのJupyterLab/GPIO/カメラ設定 等) は
# 各install_*.py側の「tail」に残す。

TARGET_ENV="${TARGET_ENV:-@@TARGET_ENV_DEFAULT@@}"
JOBS="${JOBS:-2}"
MINICONDA_DIR="${MINICONDA_DIR:-$HOME/miniconda}"
MINICONDA_INSTALLER="${MINICONDA_INSTALLER:-Miniconda3-py313_26.5.3-1-Linux-aarch64.sh}"
MINICONDA_URL="${MINICONDA_URL:-https://repo.anaconda.com/miniconda/$MINICONDA_INSTALLER}"
MINICONDA_SHA256="${MINICONDA_SHA256:-4eaf1f2d83ede3ad010afa6ad19bef69893ca4667ba5996f51efb3080c08a70d}"
PYTORCH_INDEX_URL="${PYTORCH_INDEX_URL:-https://download.pytorch.org/whl/cu130}"
TORCH_VERSION="${TORCH_VERSION:-2.10.0+cu130}"
TORCHVISION_VERSION="${TORCHVISION_VERSION:-0.25.0+cu130}"
REUSE_OPENCV_WHEEL="${REUSE_OPENCV_WHEEL:-1}"
REUSE_PYTORCH_CU130="${REUSE_PYTORCH_CU130:-1}"
ORIGINAL_LD_LIBRARY_PATH="${LD_LIBRARY_PATH-}"
OPENCV_TAG="4.13.0"
OPENCV_PY_TAG="92"
PACKAGE_VERSION="4.13.0.92+jp72cuda132"

# ----- 一時アーティファクト用のワークスペース (使い捨て) -----
# 最終的なcustom wheelとログはWHEEL_DIR配下に残す。ソースツリー、インストーラー、
# pip/conda/npmキャッシュ、テスト用root、buildビルド用conda envはここに置く。
TMP_PARENT="${TMP_PARENT:-${TMPDIR:-/tmp}}"
mkdir -p "$TMP_PARENT"
TMP="$(mktemp -d "$TMP_PARENT/@@TMP_LABEL@@.XXXXXXXX")"
export TMPDIR="$TMP"
export PIP_CACHE_DIR="$TMP/pip-cache"
export CONDA_PKGS_DIRS="$TMP/conda-pkgs"
export npm_config_cache="$TMP/npm-cache"
mkdir -p "$PIP_CACHE_DIR" "$CONDA_PKGS_DIRS" "$npm_config_cache"

WORK_ROOT="${WORK_ROOT:-$TMP/opencv-jp72-py313-v2}"
REPO="$WORK_ROOT/opencv-python"
BUILD_ENV_PREFIX="${BUILD_ENV_PREFIX:-$TMP/conda-opencv-build313}"
WHEEL_DIR="${WHEEL_DIR:-$HOME/wheels/opencv-jp72-py313-v2}"
BUILD_LOG="$WHEEL_DIR/build.log"
TEST_ROOT=""
CUDA_TEST_DIR=""
SUDO_PID=""
WHEEL=""
BUILD_PREFIX=""
TEMP_SWAPFILE=""

cleanup() {
  local rc=$?
  trap - EXIT

  if [[ -n "$SUDO_PID" ]]; then
    kill "$SUDO_PID" >/dev/null 2>&1 || true
  fi

  # 呼び出し元がビルド用に確保した一時swapfileが残っていれば除去する。
  # (未使用のインストーラーでは空のままなので、このブロックは何もしない)
  if [[ -n "${TEMP_SWAPFILE:-}" ]]; then
    sudo -n swapoff "$TEMP_SWAPFILE" >/dev/null 2>&1 || true
    sudo -n rm -f "$TEMP_SWAPFILE" >/dev/null 2>&1 || true
  fi

  # TEST_ROOT/CUDA_TEST_DIR/buildビルド用env/source checkout/cacheはすべてTMP配下にある。
  if [[ -n "${TMP:-}" && -d "$TMP" ]]; then
    rm -rf -- "$TMP" || true
  fi

  exit "$rc"
}
trap cleanup EXIT

echo "Temporary workspace: $TMP"
echo "Temporary workspace is removed automatically on exit."

# ----- Platform / sudo 事前確認 -----
[[ "$(uname -m)" == "aarch64" ]] || fail "aarch64専用です: $(uname -m)"

sudo -v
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

# ----- Conda導入 -----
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

# ----- 対象conda環境 -----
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

# 新しい対話shellで対象conda環境を自動有効化する管理ブロック。
BASHRC_CONDA_BEGIN='# >>> @@BASHRC_LABEL@@ conda auto-activate >>>'
BASHRC_CONDA_END='# <<< @@BASHRC_LABEL@@ conda auto-activate <<<'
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

# /var/run/reboot-requiredは、無関係な過去のパッケージ更新に起因して残っている場合がある。
# 本インストーラーは自動再起動を行わず、JetPack 7.2確認済みであれば処理を停止しない。
if [[ -f /var/run/reboot-required ]]; then
  echo "WARNING: /var/run/reboot-required が存在しますが、自動再起動・停止はしません。" >&2
  cat /var/run/reboot-required.pkgs 2>/dev/null >&2 || true
  echo "JetPack 7.2パッケージ確認済みのため、そのまま処理を継続します。" >&2
fi

# ----- システム依存パッケージ -----
sudo apt-get update
SYSTEM_APT_PACKAGES=(
  build-essential git curl ca-certificates pkg-config ninja-build unzip iproute2
  zlib1g-dev libopenblas-dev liblapacke-dev libeigen3-dev libtbb-dev
  libjpeg-dev libpng-dev libtiff-dev libwebp-dev libopenjp2-7-dev libopenexr-dev
  libv4l-dev v4l-utils
  libavcodec-dev libavformat-dev libavutil-dev libavfilter-dev
  libswscale-dev libswresample-dev
  libgstreamer1.0-dev libgstreamer-plugins-base1.0-dev
  gstreamer1.0-tools gstreamer1.0-plugins-base
  gstreamer1.0-plugins-good gstreamer1.0-plugins-bad
  gstreamer1.0-plugins-ugly gstreamer1.0-libav
)
# インストーラー固有の追加apt package (例: JetRacerのi2c-tools等)。
if [[ -n "${EXTRA_APT_PACKAGES:-}" ]]; then
  read -ra EXTRA_APT_PACKAGES_ARR <<<"$EXTRA_APT_PACKAGES"
  SYSTEM_APT_PACKAGES+=("${EXTRA_APT_PACKAGES_ARR[@]}")
fi
sudo apt-get install -y "${SYSTEM_APT_PACKAGES[@]}"

# ----- CUDA 13.2 / nvcc の検出と修復 -----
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

# ----- GStreamer 事前確認 -----

/usr/bin/pkg-config --exists gstreamer-1.0 gstreamer-app-1.0 gstreamer-video-1.0 \
  || fail "GStreamer開発パッケージをpkg-configで検出できません"
gst-inspect-1.0 videotestsrc >/dev/null
gst-inspect-1.0 appsink >/dev/null
gst-launch-1.0 -q videotestsrc num-buffers=2 ! videoconvert ! fakesink

# CSIカメラ(nvarguscamerasrc)はJetPackのカメラスタック依存のため警告のみ。
# USBカメラ(v4l2src)はどちらでも動作する。
if gst-inspect-1.0 nvarguscamerasrc >/dev/null 2>&1; then
  echo "nvarguscamerasrc: OK (CSI camera pipeline available)"
else
  echo "WARNING: nvarguscamerasrcが見つかりません。CSIカメラ(IMX219)は使用できない可能性があります。" >&2
  echo "WARNING: nvidia-l4t-gstreamer導入状況とカメラスタックを確認してください。USBカメラは影響ありません。" >&2
fi

echo "CUDA_HOME: $CUDA_HOME"
"$NVCC" --version
/usr/bin/gcc --version | head -n 1
/usr/bin/pkg-config --modversion gstreamer-1.0

# OpenCVビルド前に、SM 8.7向けネイティブCUDAカーネルを1つコンパイル・実行して確認する。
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
    std::printf("CUDA SM87 preflight result: %d\n", h);
    return h == 42 ? 0 : 6;
}
CU
"$NVCC" -ccbin /usr/bin/g++ -arch=sm_87 \
  "$CUDA_TEST_DIR/test.cu" -o "$CUDA_TEST_DIR/test"
"$CUDA_TEST_DIR/test"
rm -rf "$CUDA_TEST_DIR"
CUDA_TEST_DIR=""

# ----- 検証済みの既存custom OpenCV wheelがあれば再利用する -----
# 他のインストーラーと同一のWHEEL_DIR/命名規則を使うため、
# どちらかで構築済みならビルドはスキップされ再利用される。
if [[ "$REUSE_OPENCV_WHEEL" == "1" ]]; then
  mapfile -t EXISTING_OPENCV_WHEELS < <(
    find "$WHEEL_DIR" -maxdepth 1 -type f \
      -name 'opencv_python_headless-4.13.0.92+jp72cuda132-cp313-*-linux_aarch64.whl' \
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
# ----- TMP配下に作る使い捨てのPython 3.13ビルド環境 -----
# TMPと一緒に削除されるため、opencv-build*という名前のenvは後に残らない。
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

# ----- ソースの新規checkout -----
rm -rf "$WORK_ROOT" "$WHEEL_DIR"
mkdir -p "$WORK_ROOT" "$WHEEL_DIR"
git clone --recursive --depth 1 --branch "$OPENCV_PY_TAG" \
  https://github.com/opencv/opencv-python.git "$REPO"
cd "$REPO"

# OpenCV 4.13.0はCUDA 13.2より前のリリースのため、後にupstreamへ取り込まれた修正を適用する。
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

# CPython 3.13専用の拡張としてビルドする。upstreamのwrapperは既定でabi3を使う設定になっている。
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

# custom packageを区別できるよう、PEP 440のlocal versionを付与する。
cat > cv2/version.py <<PYVER
opencv_version = "${PACKAGE_VERSION}"
contrib = True
headless = True
rolling = False
ci_build = False
PYVER

# setup.pyがpatch済みsubmoduleをリセットしたりversion.pyを再生成したりしないようにする。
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

# CUDA DNN/cuDNNはここでは意図的に無効化している。cv2.cuda自体はcuDNNを必要としない。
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
  -DCMAKE_CUDA_ARCHITECTURES=87
  -DCUDA_ARCH_BIN=8.7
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
# pipefail有効のため、if条件のpipeline全体でpipの終了コードを検査できる
# （ERRトラップは条件コンテキストでは発火しない）。
if python -m pip wheel . \
  --verbose --no-deps --no-cache-dir --no-build-isolation \
  --wheel-dir "$WHEEL_DIR" 2>&1 | tee "$BUILD_LOG"; then
  BUILD_RC=0
else
  BUILD_RC=$?
fi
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
[[ "$(basename "$WHEEL")" == *jp72cuda132* ]] \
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
  [[ "$(basename "$WHEEL")" == *jp72cuda132* ]] \
    || fail "既存wheelにcustom versionがありません: $WHEEL"
  sha256sum "$WHEEL" | tee "$WHEEL.sha256"
fi

# ----- cv2を置き換える前に、実際の対象Pythonでwheelを検証する -----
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

# ----- 事前テストがすべて通った後にのみ、公開/CPU版cv2を置き換える -----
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

# 環境全体のpip checkは、呼び出し元のプロジェクト固有パッケージを導入した後まで保留する。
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

# ===== PyTorch CUDA 13.0 =====
# NOTE: ERRトラップは `set +e` でも発火するため、失敗を許容する検査は
# `if` の条件式として実行する（条件コンテキストはERRトラップ対象外）。
PYTORCH_REUSE_OK=0
if [[ "$REUSE_PYTORCH_CU130" == "1" ]]; then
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
    PYTORCH_REUSE_OK=1
    echo "既存のPyTorch 2.10.0+cu130環境を再利用します。"
  else
    echo "既存環境はPyTorch 2.10.0+cu130の要件を満たさないため、再インストールします。"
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

  # PyTorch indexから入るnumpyが呼び出し元の上限を越えないよう、最後に固定する。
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

# CUDA availabilityだけでなく、Orin上でGEMMと畳み込みを実行する。
x = torch.randn((512, 512), device="cuda")
y = x @ x
conv = torch.nn.Conv2d(3, 16, 3, padding=1, device="cuda")
z = conv(torch.randn((1, 3, 64, 64), device="cuda"))
torch.cuda.synchronize()
if not torch.isfinite(y).all() or not torch.isfinite(z).all():
    raise RuntimeError("PyTorch CUDA演算でNaN/Infを検出しました")

print("GPU:", torch.cuda.get_device_name(0))
print("GPU capability:", torch.cuda.get_device_capability(0))
print("PyTorch CUDA 13 kernels: OK")
PY

RUNTIME_CONSTRAINTS="$WHEEL_DIR/constraints-jetson-cu130.txt"
cat > "$RUNTIME_CONSTRAINTS" <<EOF_CONSTRAINTS
torch==${TORCH_VERSION}
torchvision==${TORCHVISION_VERSION}
numpy>=2.0.0,<2.3.0
opencv-python-headless==${PACKAGE_VERSION}
packaging>=24.2,<26.0
setuptools>=71.0.0,<81.0.0
EOF_CONSTRAINTS
