# ===== CUDA 13.2 の検出と修復 =====
# nvcc実体の探索 → 不足時のみ cuda-toolkit-13-2 を追加導入。
# CUDA PATHを ~/.bashrc へ永続化する。
# 提供: NVCC / CUDA_HOME / CUDA_TARGET
#
# このファイルは共通/固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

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
