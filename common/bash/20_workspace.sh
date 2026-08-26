# ===== 一時ワークスペースと事前確認 =====
# TMP作成 / cleanupトラップ / aarch64確認 / sudoキープアライブ /
# Miniconda取得に必要な最小aptパッケージ。
# プレースホルダー @@TMP_LABEL@@ を使用。
#
# このファイルは共通/固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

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
