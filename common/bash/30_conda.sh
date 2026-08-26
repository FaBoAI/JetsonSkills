# ===== Miniconda導入と対象Conda環境 =====
# conda.sh探索 / Miniconda自動導入 / ToS同意 / 対象環境の作成・Python 3.13化 /
# 基本pipパッケージ / ~/.bashrc自動activateブロック。
# プレースホルダー @@BASHRC_LABEL@@ を使用。
# 提供: TARGET_PREFIX / TARGET_PYTHON / TARGET_PYTHON_VERSION / CONDA_SH
#
# このファイルは共通/固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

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
