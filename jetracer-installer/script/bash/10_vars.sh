# ===== JetRacer固有の設定変数と対象ユーザー確認 =====
# Git URL / ブランチ / 機能トグル / I2C / JupyterLab / 対象ユーザー。
# EXTRA_APT_PACKAGES で共通のapt依存へJetRacer向けパッケージを追加する。
# 提供: JETRACER_HOME
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。


JETRACER_GIT_URL="${JETRACER_GIT_URL:-https://github.com/FaBoPlatform/jetracer.git}"
JETRACER_GIT_BRANCH="${JETRACER_GIT_BRANCH:-jetpack7.2}"
JETRACER_SRC="${JETRACER_SRC:-$HOME/jetracer}"
JETCAM_GIT_URL="${JETCAM_GIT_URL:-https://github.com/NVIDIA-AI-IOT/jetcam.git}"
# FaBo公式JP6スクリプトと同じtokk-nvフォーク(dev-ipywidgets8 = ipywidgets 8対応)。
# 本家jaybdub側にはdev-ipywidgets8ブランチが存在しない(実機検証で確認)。
CLICKABLE_GIT_URL="${CLICKABLE_GIT_URL:-https://github.com/tokk-nv/jupyter_clickable_image_widget.git}"
CLICKABLE_GIT_REF="${CLICKABLE_GIT_REF:-dev-ipywidgets8}"
FABO_PCA9685_GIT_URL="${FABO_PCA9685_GIT_URL:-https://github.com/FaBoPlatform/FaBoPWM-PCA9685-Python.git}"
TORCH2TRT_GIT_URL="${TORCH2TRT_GIT_URL:-https://github.com/NVIDIA-AI-IOT/torch2trt.git}"
NVIDIA_PIP_INDEX="${NVIDIA_PIP_INDEX:-https://pypi.nvidia.com}"

WITH_TENSORRT="${WITH_TENSORRT:-1}"
WITH_SERVICES="${WITH_SERVICES:-1}"
WITH_CAMERA="${WITH_CAMERA:-1}"
CAMERA_OVERLAY_NAME="${CAMERA_OVERLAY_NAME:-tegra234-p3767-camera-p3768-imx219-dual.dtbo}"
# 40ピンヘッダI2C(バス7)のクロック。JP7.2既定の400kHzではJetRacerの
# SSD1306が不安定(ACKするが表示不能/ウェッジ)。JP6と同じ100kHzで安定する
# ことを実機確認済み。0で変更しない。
I2C7_CLOCK="${I2C7_CLOCK:-100000}"
I2C7_NODE="${I2C7_NODE:-/bus@0/i2c@c250000}"
JUPYTER_PORT="${JUPYTER_PORT:-8888}"
JUPYTER_PASSWORD="${JUPYTER_PASSWORD:-jetson}"
JETSON_MODEL_NAME_VALUE="${JETSON_MODEL_NAME_VALUE:-JETSON_ORIN_NANO}"
JETRACER_USER="${JETRACER_USER:-jetson}"

# 共通基盤のシステム依存パッケージへ追加するJetRacer向けパッケージ。
# i2c-tools / libi2c-dev は smbus のビルドとI2C診断、
# device-tree-compiler はカメラ用DTBのマージに使う。
export EXTRA_APT_PACKAGES="${EXTRA_APT_PACKAGES:-i2c-tools libi2c-dev device-tree-compiler}"

# JETRACER_USERの事前確認。共通基盤より前に行う(TMP/cleanupに依存しない)。
id "$JETRACER_USER" >/dev/null 2>&1 || fail "対象ユーザーが見つかりません: $JETRACER_USER"
if [[ "$(id -un)" != "$JETRACER_USER" ]]; then
  echo "WARNING: 実行ユーザー $(id -un) と対象ユーザー $JETRACER_USER が異なります。" >&2
  echo "Conda環境とjetracerソースは $(id -un) のHOMEに作成されます。" >&2
fi
JETRACER_HOME="$(getent passwd "$JETRACER_USER" | cut -d: -f6)"
[[ -n "$JETRACER_HOME" ]] || fail "対象ユーザーのHOMEを取得できません: $JETRACER_USER"
