#!/usr/bin/env python3
"""FaBo JetRacer (jetpack7.2) installer launcher for JetPack 7.2 / Jetson Orin.

FaBoPlatform/jetracer を JetPack 7.2 / CUDA 13.2 / Conda Python 3.13 へ移植する
インストーラー。インストーラー本体は3つの部品を連結して生成される:

1. INSTALLER_HEAD_BASH        - shebang / エラーハンドラ / JetRacer固有の変数
2. common/bootstrap_conda_cuda_opencv_pytorch.sh
                              - lerobot-installerと共有する共通基盤
                                (Miniconda / JetPack 7.2確認 / CUDA 13.2 /
                                 CUDA+GStreamer対応OpenCVカスタムWheel /
                                 PyTorch cu130)
3. INSTALLER_TAIL_BASH        - JetRacer固有処理 (下記)

共通基盤はlerobot-installerと同一ファイルを参照するため、片方だけを修正して
もう片方が取り残される事故を防げる。OpenCV Wheelの保存先も共有するため、
どちらかで構築済みならビルドはスキップされる。

JetRacer固有の追加:
- JupyterLab 4 + ipywidgets 8 + jetcam + jupyter_clickable_image_widget
- Jetson.GPIO / smbus / adafruit-circuitpython-servokit / Adafruit-SSD1306
- FaBoPWM-PCA9685-Python (Fabo_PCA9685)
- TensorRT (pip) + torch2trt (--no-tensorrt で無効化可能)
- FaBoPlatform/jetracer jetpack7.2 ブランチのeditable install
- jupyterlab.service / ip_status.service (--no-services で無効化可能)
- JetPack 7.2 CSIカメラ安定化 (nvmap udev 0660 / RTCPUサスペンド無効化 /
  jetracer-camera-revive・diag スクリプト + sudoers)
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterable

INSTALLER_VERSION = "2"

# lerobot-installerと共有するインストール基盤。レポジトリルートからの相対パス。
BOOTSTRAP_RELATIVE_PATH = Path("common") / "bootstrap_conda_cuda_opencv_pytorch.sh"

# 共通基盤テンプレート内のプレースホルダー置換表。
BOOTSTRAP_PLACEHOLDERS = {
    "@@TARGET_ENV_DEFAULT@@": "jetracer",
    "@@TMP_LABEL@@": "jetracer-jp72",
    "@@BASHRC_LABEL@@": "jetracer",
}

INSTALLER_HEAD_BASH = r"""
#!/usr/bin/env bash
# JetPack 7.2 / Jetson Orin / CUDA 13.2 / Conda Python 3.13
# FaBo JetRacer (FaBoPlatform/jetracer jetpack7.2) installer.
# 共通基盤: common/bootstrap_conda_cuda_opencv_pytorch.sh
#           (OpenCV 4.13 CUDA+GStreamer wheel / PyTorch cu130) を lerobot-installer と共有。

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
"""

INSTALLER_TAIL_BASH = r"""

# ===== Node.js LTS + Claude Code =====
# jupyter_clickable_image_widgetのビルドでnpmを使う可能性があるため先に導入する。
curl -fsSL https://deb.nodesource.com/setup_lts.x | sudo -E bash -
sudo apt-get install -y nodejs
sudo npm install -g @anthropic-ai/claude-code
node --version
npm --version

# ===== JetRacer Jupyter stack =====
# JetPack 6.x向けFaBoスクリプトのjupyterlab 3.2.9はPython 3.13非対応のため、
# JupyterLab 4 + ipywidgets 8 (jupyter_clickable_image_widget dev-ipywidgets8対応) へ更新する。
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  --upgrade-strategy only-if-needed \
  "traitlets>=5.14,<6" \
  "Pillow>=10.0.0,<13.0.0" \
  "tqdm>=4.66.0,<5.0.0" \
  "matplotlib>=3.8,<4" \
  "jupyterlab>=4.2,<5" \
  "jupyter-server>=2.14,<3" \
  "ipywidgets>=8.1,<9" \
  "jupyter-packaging>=0.12,<0.13"

# jetcam: CSI/USBカメラをtraitlets+OpenCV(GStreamer)で扱う。依存は既に導入済み。
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  --no-deps \
  "git+${JETCAM_GIT_URL}"

# jupyter_clickable_image_widget: 02_interactive_regression / 13_annotation が使用。
# pipはPythonパッケージ+旧nbextensionのみを同梱するため、JupyterLab 4用の
# federated labextensionを追加でビルドして配置する。JP7.2実機で検証済みの注意点:
# - npmは--ignore-scripts必須: prepublishフックがyarn+旧webpackを要求し、
#   スワップ0のJP7.2既定構成では実行中にOOMで本体ごとハングする
# - "@jupyter-widgets/controls" はフォークのpackage.json依存の記載漏れ
# - 同梱指定の@jupyterlab/builder@^3はlicense-webpack-pluginがNode 24と
#   非互換のため、@jupyterlab/builder@^4へ差し替えてビルドする
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  --no-build-isolation \
  "git+${CLICKABLE_GIT_URL}@${CLICKABLE_GIT_REF}"

# スワップ0の環境ではビルド中のOOMハング防止に一時swapfileを使う。
TEMP_SWAPFILE=""
if [[ "$(awk '/SwapTotal/ {print $2}' /proc/meminfo)" -lt 524288 ]]; then
  TEMP_SWAPFILE="/var/swap-jetracer-build"
  echo "スワップが少ないため一時swapfileを作成します: $TEMP_SWAPFILE"
  sudo fallocate -l 4G "$TEMP_SWAPFILE"
  sudo chmod 600 "$TEMP_SWAPFILE"
  sudo mkswap "$TEMP_SWAPFILE" >/dev/null
  sudo swapon "$TEMP_SWAPFILE"
fi

CLICKABLE_SRC="$TMP/jciw"
rm -rf "$CLICKABLE_SRC"
git clone -q -b "$CLICKABLE_GIT_REF" --depth 1 "$CLICKABLE_GIT_URL" "$CLICKABLE_SRC"
pushd "$CLICKABLE_SRC/js" >/dev/null
python - <<'PY'
import json
p = json.load(open("package.json"))
p.setdefault("jupyterlab", {})["outputDir"] = "labextension_out"
json.dump(p, open("package.json", "w"), indent=2)
PY
export NODE_OPTIONS="--max-old-space-size=2048"
nice -n 10 npm install --ignore-scripts --no-audit --no-fund \
  "@jupyter-widgets/controls@^5" "@jupyterlab/builder@^4"
rm -rf labextension_out static
# builder CLIは成果物生成後に非0を返すことがあるため、成否はremoteEntryで判定する。
nice -n 10 jupyter labextension build . || true
unset NODE_OPTIONS
compgen -G "labextension_out/static/remoteEntry.*.js" >/dev/null \
  || fail "jupyter_clickable_image_widgetのlabextensionビルドに失敗しました(remoteEntryなし)"
CLICKABLE_EXT_NAME="$(python -c 'import json; print(json.load(open("labextension_out/package.json"))["name"])')"
CLICKABLE_DEST="$TARGET_PREFIX/share/jupyter/labextensions/$CLICKABLE_EXT_NAME"
rm -rf "$CLICKABLE_DEST"
mkdir -p "$CLICKABLE_DEST"
cp -r labextension_out/* "$CLICKABLE_DEST/"
popd >/dev/null
echo "clickable widget labextension: $CLICKABLE_DEST"

if [[ -n "$TEMP_SWAPFILE" ]]; then
  sudo swapoff "$TEMP_SWAPFILE" || true
  sudo rm -f "$TEMP_SWAPFILE"
  TEMP_SWAPFILE=""
fi

python -P - <<'PY'
from importlib.metadata import version
import traitlets
import ipywidgets
import jetcam
from jetcam.utils import bgr8_to_jpeg
import jupyter_clickable_image_widget
import PIL

print("traitlets:", version("traitlets"))
print("ipywidgets:", version("ipywidgets"))
print("jupyterlab:", version("jupyterlab"))
print("jetcam import: OK")
print("jupyter_clickable_image_widget import: OK")
print("Pillow:", version("Pillow"))
PY

jupyter lab --version
JLAB_EXT_LOG="$TMP/labextension-list.log"
jupyter labextension list >"$JLAB_EXT_LOG" 2>&1 || true
cat "$JLAB_EXT_LOG"
grep -q '@jupyter-widgets/jupyterlab-manager' "$JLAB_EXT_LOG" \
  || fail "ipywidgets 8のJupyterLab拡張(@jupyter-widgets/jupyterlab-manager)が見つかりません"
grep -qi 'clickable' "$JLAB_EXT_LOG" \
  || fail "jupyter_clickable_image_widgetのlabextensionが一覧に見つかりません"

# ===== JetRacer hardware stack (I2C / GPIO / OLED / PCA9685) =====
# smbus2はFaBo独自のPCA9685ドライバ(jetracer/pca9685.py、JP7.x向けの
# Blinka非依存実装)が使用する。smbus(C拡張)は01_find_pwm等の旧コード用。
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  --upgrade-strategy only-if-needed \
  "Jetson.GPIO>=2.1.6" \
  "smbus==1.1.post2" \
  "smbus2>=0.4,<1.0" \
  "adafruit-circuitpython-servokit>=1.3.16,<2" \
  "Adafruit-SSD1306==1.6.2"

# FaBo PCA9685 driver (Fabo_PCA9685) — 01_find_pwm等が使用。
FABO_PCA9685_DIR="$TMP/fabo-pca9685"
git clone --depth 1 "$FABO_PCA9685_GIT_URL" "$FABO_PCA9685_DIR"
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  --no-deps \
  --no-build-isolation \
  "$FABO_PCA9685_DIR"

# I2C / GPIOアクセス権。gpio/i2cグループとudevルールを整備する。
sudo groupadd -f gpio
sudo groupadd -f i2c
sudo usermod -aG i2c,gpio,video "$JETRACER_USER"
sudo tee /etc/udev/rules.d/99-jetracer-hw.rules >/dev/null <<'EOF'
SUBSYSTEM=="gpio", KERNEL=="gpiochip[0-9]*", GROUP="gpio", MODE="0660"
KERNEL=="i2c-[0-9]*", GROUP="i2c", MODE="0660"
EOF

# JetPack 7.2の標準ルール(99-tegra-devices.rules, nvidia-l4t-init)は/dev/nvmapを
# MODE 0440にするため、非rootのargusクライアントがNvBufSurface確保に失敗する
# (NvBufSurfaceFromFd Failed / dmabuf_fd -1)。後勝ちルールで0660へ上書きする。
sudo tee /etc/udev/rules.d/99-zz-nvmap-fix.rules >/dev/null <<'EOF'
KERNEL=="nvmap", OWNER="root", GROUP="video", MODE="0660"
EOF

sudo udevadm control --reload-rules
sudo udevadm trigger
if [[ -e /dev/nvmap ]]; then
  sudo chmod 0660 /dev/nvmap
fi
echo "NOTE: i2c/gpioグループ変更は再ログインまたは再起動後に反映されます。"

# ----- JetPack 7.2 CSI camera stability fixes -----
# カメラRTCPU(RCE)がランタイムサスペンドすると、argusセッション終了後の
# センサ電源再投入が失敗し(IMX219がI2C NACK・SOF出力なし)、以後は再起動まで
# カメラが復活しない。power/control=on固定でサスペンドを禁止する。
RTCPU_PM_CONTROL=""
for rtcpu_candidate in \
  /sys/devices/platform/*rtcpu/power/control \
  /sys/devices/platform/bus@0/*rtcpu/power/control; do
  if [[ -f "$rtcpu_candidate" ]]; then
    RTCPU_PM_CONTROL="$rtcpu_candidate"
    break
  fi
done
if [[ -n "$RTCPU_PM_CONTROL" ]]; then
  echo on | sudo tee "$RTCPU_PM_CONTROL" >/dev/null
  sudo tee /etc/tmpfiles.d/rtcpu-no-suspend.conf >/dev/null <<EOF
w $RTCPU_PM_CONTROL - - - - on
EOF
  echo "Camera RTCPU runtime suspend: disabled ($RTCPU_PM_CONTROL = on)"
else
  echo "WARNING: rtcpu power controlが見つかりません。2回目以降のカメラオープンが失敗する場合があります。" >&2
fi

# 復旧スクリプト: センサが電源断のまま固まった場合にドライバ再バインドで
# プローブ時の電源シーケンスを再実行し、argusデーモンも再起動する。
sudo tee /usr/local/bin/jetracer-camera-revive >/dev/null <<'EOF'
#!/bin/bash
# JetRacer JP7.2: IMX219の電源再投入(ドライバ再バインド)+ nvargus-daemon再起動
set -u
SENSOR_DEV="9-0010"
if [[ -e "/sys/bus/i2c/devices/$SENSOR_DEV" && -d /sys/bus/i2c/drivers/imx219 ]]; then
  echo "$SENSOR_DEV" > /sys/bus/i2c/drivers/imx219/unbind 2>/dev/null || true
  sleep 0.5
  echo "$SENSOR_DEV" > /sys/bus/i2c/drivers/imx219/bind 2>/dev/null || true
fi
systemctl restart nvargus-daemon
EOF
sudo chmod 755 /usr/local/bin/jetracer-camera-revive

# 診断スクリプト: カメラ関連のクロック/GPIO/レギュレータ状態を読み取り専用でダンプ。
sudo tee /usr/local/bin/jetracer-camera-diag >/dev/null <<'EOF'
#!/bin/bash
# JetRacer JP7.2: カメラ関連のクロック/GPIO状態ダンプ(読み取りのみ)
echo "=== clk (extperiph/cam) ==="
grep -iE "extperiph|cam" /sys/kernel/debug/clk/clk_summary 2>/dev/null
echo "=== gpio (cam) ==="
grep -iE "cam" /sys/kernel/debug/gpio 2>/dev/null
echo "=== regulator summary (cam lines) ==="
grep -iE "cam|avdd|dvdd|iovdd" /sys/kernel/debug/regulator/regulator_summary 2>/dev/null
EOF
sudo chmod 755 /usr/local/bin/jetracer-camera-diag

# 上記2スクリプトのみパスワード無しで実行可能にする(構文検証後に配置)。
CAMERA_SUDOERS_TMP="$TMP/jetracer-camera-sudoers"
cat > "$CAMERA_SUDOERS_TMP" <<EOF
$JETRACER_USER ALL=(root) NOPASSWD: /usr/local/bin/jetracer-camera-revive
$JETRACER_USER ALL=(root) NOPASSWD: /usr/local/bin/jetracer-camera-diag
EOF
sudo visudo -c -f "$CAMERA_SUDOERS_TMP"
sudo install -m 440 -o root -g root "$CAMERA_SUDOERS_TMP" /etc/sudoers.d/jetracer-camera
echo "Camera recovery helpers: jetracer-camera-revive / jetracer-camera-diag (sudo, NOPASSWD)"

# Jetson.GPIO/BlinkaのJetsonモデル判定。
# まず素の状態で判定し、失敗した場合のみBLINKA_FORCEBOARDを永続化する。
export JETSON_MODEL_NAME="$JETSON_MODEL_NAME_VALUE"
BLINKA_FORCE_LINE=""
BOARD_DETECT_RC=0
python -P -c 'import board; print("board:", board.board_id)' || BOARD_DETECT_RC=$?
if [[ "$BOARD_DETECT_RC" -ne 0 ]]; then
  echo "Blinkaのboard自動判定に失敗したため、BLINKA_FORCEBOARD=$JETSON_MODEL_NAME_VALUE を設定します。"
  export BLINKA_FORCEBOARD="$JETSON_MODEL_NAME_VALUE"
  python -P -c 'import board; print("board (forced):", board.board_id)' \
    || fail "BLINKA_FORCEBOARD=$JETSON_MODEL_NAME_VALUE でもboardを判定できません"
  BLINKA_FORCE_LINE="export BLINKA_FORCEBOARD=\"$JETSON_MODEL_NAME_VALUE\""
fi

# JetRacer用ハードウェア環境変数の管理ブロック。
BASHRC_HW_BEGIN='# >>> jetracer hardware env >>>'
BASHRC_HW_END='# <<< jetracer hardware env <<<'
BASHRC_HW_TMP="$(mktemp)"
awk -v begin="$BASHRC_HW_BEGIN" -v end="$BASHRC_HW_END" '
  $0 == begin { skip = 1; next }
  $0 == end   { skip = 0; next }
  skip        { next }
  { print }
' "$HOME/.bashrc" > "$BASHRC_HW_TMP"
cat "$BASHRC_HW_TMP" > "$HOME/.bashrc"
rm -f "$BASHRC_HW_TMP"
{
  echo "$BASHRC_HW_BEGIN"
  echo "export JETSON_MODEL_NAME=\"$JETSON_MODEL_NAME_VALUE\""
  if [[ -n "$BLINKA_FORCE_LINE" ]]; then
    echo "$BLINKA_FORCE_LINE"
  fi
  echo "$BASHRC_HW_END"
} >> "$HOME/.bashrc"

python -P - <<'PY'
from importlib.metadata import version
import Jetson.GPIO as GPIO
import smbus
import adafruit_servokit
import Adafruit_SSD1306
import Fabo_PCA9685

print("Jetson.GPIO:", version("Jetson.GPIO"))
print("smbus import: OK")
print("adafruit-circuitpython-servokit:", version("adafruit-circuitpython-servokit"))
print("Adafruit-SSD1306:", version("Adafruit-SSD1306"))
print("Fabo_PCA9685 import: OK")
PY

# I2Cバス上のPCA9685(0x40)とSSD1306(0x3c)を走査する（未接続でも失敗にしない）。
# SSD1306を検出した場合は、後段でip_status.serviceの起動成功を必須条件にする。
OLED_DETECTED=0
OLED_BUS=""
if compgen -G "/dev/i2c-*" >/dev/null; then
  ls -l /dev/i2c-*
  for dev in /dev/i2c-*; do
    bus="${dev#/dev/i2c-}"
    FOUND="$(sudo i2cdetect -y -r "$bus" 2>/dev/null | awk '
      NR > 1 {
        for (i = 2; i <= NF; i++) {
          if ($i == "40") print "PCA9685@0x40"
          if ($i == "3c") print "SSD1306@0x3c"
        }
      }' | sort -u | paste -sd, - || true)"
    if [[ -n "$FOUND" ]]; then
      echo "I2C bus $bus: $FOUND"
      if [[ "$FOUND" == *SSD1306* && -z "$OLED_BUS" ]]; then
        OLED_DETECTED=1
        OLED_BUS="$bus"
      fi
    fi
  done
else
  echo "WARNING: /dev/i2c-* が見つかりません。I2C有効化状況を確認してください。" >&2
fi
if [[ "$OLED_DETECTED" -eq 1 ]]; then
  echo "SSD1306 OLED: detected on I2C bus $OLED_BUS"
else
  echo "SSD1306 OLED: not detected (ip_status.serviceは警告のみで継続します)"
fi

# ----- SSD1306 I2Cペーシングラッパー (JetPack 7.2実機で検証済み) -----
# JetPack 7.2はヘッダI2C(バス7)を400kHzで駆動するため、SSD1306への
# フレームバッファ連続書き込み(17バイト×64回のバースト)が数回目で
# ETIMEDOUT/EREMOTEIO (Errno 110/121) になる。JP6は100kHzで問題が出ない。
# FaBoのwifi_stats.pyを改変せず、Adafruit_PureIOのブロック書き込みへ
# 1.5msのペーシングとリトライを注入するラッパー経由で実行する。
# (実測: ペーシング無し=8転送目で失敗 / 1.5msペーシング=320転送連続成功)
JETRACER_SHARE_DIR="$TARGET_PREFIX/share/jetracer"
IP_STATUS_WRAPPER="$JETRACER_SHARE_DIR/ip_status_paced.py"
mkdir -p "$JETRACER_SHARE_DIR"
cat > "$IP_STATUS_WRAPPER" <<'WRAPPER'
#!/usr/bin/env python3
# Run wifi_stats.py with JetPack 7.2 compatibility patches (verified on a
# real Orin Nano Super + JetFormer board):
# 1. Paced+retried SSD1306 I2C writes (block AND byte) — JP7.2 drives the
#    header I2C bus at 400kHz; unpaced bursts wedge the SSD1306
#    (Errno 110 then 121). ~1.5ms pacing is stable.
# 2. Max contrast after init — JetFormer Rev.BETA lacks the VCOMH capacitor
#    (design bug); readable only at high contrast. SSD1306_CONTRAST env.
# 3. Classic small bitmap font (Pillow >= 10.1 default font is too large).
# 4. Power-mode line (nvpmodel) as 4th display line. SSD1306_SHOW_POWER=0.
# 5. Periodic self-healing re-init — if the boot-time init raced an
#    unstable rail (or the panel wedged), frames keep ACKing but the panel
#    stays dark forever; re-running the init sequence every N frames
#    recovers it. SSD1306_REINIT_FRAMES (default 60, 0 to disable).
# 6. Throttled double-write updates — when the bus is shared with sensors,
#    ACKed-but-corrupted bytes appear on the panel. Writing each frame
#    SSD1306_WRITE_PASSES times (default 2) makes the second pass repair
#    the first pass corruption (p^2), and updating only every
#    SSD1306_UPDATE_S seconds (default 10) frees the bus for sensors.
#    Set SSD1306_UPDATE_S=0 for every-frame updates.
#
# Usage: python ip_status_paced.py /path/to/wifi_stats.py
import os
import runpy
import subprocess
import sys
import time

from Adafruit_PureIO import smbus
import Adafruit_SSD1306
from PIL import ImageDraw, ImageFont

_PACE_S = float(os.environ.get("SSD1306_I2C_PACE_S", "0.0015"))
_RETRIES = int(os.environ.get("SSD1306_I2C_RETRIES", "5"))
_CONTRAST = int(os.environ.get("SSD1306_CONTRAST", "255"))
_FONT_MODE = os.environ.get("SSD1306_FONT", "small")
_SHOW_POWER = os.environ.get("SSD1306_SHOW_POWER", "1") != "0"
_PWR_REFRESH_S = float(os.environ.get("SSD1306_PWR_REFRESH_S", "10"))
_REINIT_FRAMES = int(os.environ.get("SSD1306_REINIT_FRAMES", "60"))
_UPDATE_S = float(os.environ.get("SSD1306_UPDATE_S", "10"))
_WRITE_PASSES = max(1, int(os.environ.get("SSD1306_WRITE_PASSES", "2")))


def _paced(orig):
    def call(self, *args, **kwargs):
        last_error = None
        for _ in range(_RETRIES):
            try:
                result = orig(self, *args, **kwargs)
                time.sleep(_PACE_S)
                return result
            except OSError as exc:
                last_error = exc
                time.sleep(0.15)
        raise last_error
    return call


smbus.SMBus.write_i2c_block_data = _paced(smbus.SMBus.write_i2c_block_data)
smbus.SMBus.write_byte_data = _paced(smbus.SMBus.write_byte_data)

_orig_begin = Adafruit_SSD1306.SSD1306Base.begin


def _begin_bright(self, *args, **kwargs):
    # boot直後の電源過渡でチャージポンプが中途半端な状態に入ると、
    # 通常の再初期化(pump ONの再送)では回復しないことがある。
    # 一度表示OFF+ポンプOFFにしてから初期化し、ポンプをソフトスタートし直す。
    try:
        self.command(0xAE)
        self.command(0x8D)
        self.command(0x10)
        time.sleep(0.1)
    except Exception:
        pass
    result = _orig_begin(self, *args, **kwargs)
    try:
        # 0x2E=スクロール停止。化けたコマンドが偶然スクロール開始(0x2F等)に
        # 化けた場合の残留スクロール(表示スライド)を確実に解除する。
        self.command(0x2E)
        self.set_contrast(_CONTRAST)
    except Exception:
        pass
    return result


Adafruit_SSD1306.SSD1306Base.begin = _begin_bright

if _FONT_MODE == "small":
    # クラシックbitmapフォント(6x11セル)が最も鮮明。ただしインクはセル内で
    # +2pxから始まるため、全draw.textを2px上へシフトすると4行(8pxピッチ)が
    # 128x32にちょうど収まる(実機プレビューでbbox検証済み)。
    _orig_load_default = ImageFont.load_default

    def _small_default(*args, **kwargs):
        try:
            return ImageFont.load_default_imagefont()
        except Exception:
            try:
                return _orig_load_default(size=int(os.environ.get("SSD1306_FONT_SIZE", "8")))
            except TypeError:
                return _orig_load_default()

    ImageFont.load_default = _small_default

    _orig_draw_text = ImageDraw.ImageDraw.text

    def _text_shifted(self, xy, *args, **kwargs):
        try:
            x, y = xy
            xy = (x, y - 2)
        except Exception:
            pass
        return _orig_draw_text(self, xy, *args, **kwargs)

    ImageDraw.ImageDraw.text = _text_shifted

_pwr_cache = {"t": 0.0, "text": ""}


def _power_mode_text():
    now = time.monotonic()
    if now - _pwr_cache["t"] > _PWR_REFRESH_S or not _pwr_cache["t"]:
        _pwr_cache["t"] = now
        mode = ""
        try:
            out = subprocess.check_output(
                ["nvpmodel", "-q"], stderr=subprocess.DEVNULL, timeout=3
            ).decode(errors="replace")
            for line in out.splitlines():
                if "NV Power Mode" in line:
                    mode = line.split(":", 1)[1].strip()
                    break
        except Exception:
            mode = ""
        _pwr_cache["text"] = mode
    return _pwr_cache["text"]


_frame_counter = {"n": 0}
_orig_image = Adafruit_SSD1306.SSD1306Base.image


def _image_patched(self, image):
    # 定期フル再初期化: boot直後の初期化空振りやパネルのウェッジから自己回復する。
    if _REINIT_FRAMES > 0:
        n = _frame_counter["n"]
        _frame_counter["n"] = n + 1
        # boot直後は電源過渡で初期化に失敗しやすいため前倒しで複数回リトライし、
        # 以降は_REINIT_FRAMES間隔で自己修復する。
        if n in (5, 15, 30) or n % _REINIT_FRAMES == 0:
            try:
                _begin_bright(self)
                _last_panel_write["t"] = 0.0
            except Exception:
                pass
    if _SHOW_POWER:
        try:
            mode = _power_mode_text()
            if mode and image.size[1] >= 32:
                # wifi_stats.pyが毎フレーム全面クリアするため、ここでの消去は不要
                # (消去矩形はusb行の下端を削る副作用があった)。
                draw = ImageDraw.Draw(image)
                # "_"はbitmapフォントで最下行からはみ出すため"-"で表示する。
                mode_disp = mode.replace("_", "-")
                draw.text((0, 24), f"PWR:  {mode_disp}"[:21], font=ImageFont.load_default(), fill=255)
        except Exception:
            pass
    return _orig_image(self, image)


Adafruit_SSD1306.SSD1306Base.image = _image_patched

# 低頻度更新+多重書き込み: 化けたバイトを2回目の書き込みで上書き修復し、
# 更新間はバスをセンサーに明け渡す。
_last_panel_write = {"t": 0.0}
_orig_display = Adafruit_SSD1306.SSD1306Base.display


def _display_throttled(self, *args, **kwargs):
    now = time.monotonic()
    if _UPDATE_S > 0 and (now - _last_panel_write["t"]) < _UPDATE_S:
        return
    _last_panel_write["t"] = now
    try:
        self.command(0x2E)
    except Exception:
        pass
    # バス共有時はリトライを突破するバーストエラーが起こり得る。
    # パス単位で吸収し、全パス失敗時は次回を早める(サービスは落とさない)。
    ok = False
    for _ in range(_WRITE_PASSES):
        try:
            _orig_display(self, *args, **kwargs)
            ok = True
        except OSError:
            pass
    if not ok and _UPDATE_S > 0:
        _last_panel_write["t"] = now - _UPDATE_S + 2.0


Adafruit_SSD1306.SSD1306Base.display = _display_throttled

if len(sys.argv) < 2:
    raise SystemExit("usage: ip_status_paced.py <wifi_stats.py> [args...]")
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
WRAPPER
chmod 0755 "$IP_STATUS_WRAPPER"
echo "SSD1306 pacing wrapper: $IP_STATUS_WRAPPER"

# ===== FaBo jetracer (jetpack7.2) install =====
mkdir -p "$(dirname "$JETRACER_SRC")"
if [[ -d "$JETRACER_SRC/.git" ]]; then
  # 既存cloneはデータセット等を保持するため、reset --hard / clean は行わない。
  echo "既存のjetracer cloneを更新します: $JETRACER_SRC"
  git -C "$JETRACER_SRC" fetch origin "$JETRACER_GIT_BRANCH"
  if git -C "$JETRACER_SRC" diff --quiet 2>/dev/null \
     && git -C "$JETRACER_SRC" diff --cached --quiet 2>/dev/null; then
    git -C "$JETRACER_SRC" checkout "$JETRACER_GIT_BRANCH"
    git -C "$JETRACER_SRC" merge --ff-only "origin/$JETRACER_GIT_BRANCH" \
      || echo "WARNING: fast-forwardできないため、ローカルの状態を維持します。" >&2
  else
    # ローカル変更を壊さないため、ブランチ切替もmergeも行わない。
    CURRENT_BRANCH="$(git -C "$JETRACER_SRC" branch --show-current 2>/dev/null || echo unknown)"
    echo "WARNING: $JETRACER_SRC に未コミットの変更があるため、ブランチ切替をスキップします。" >&2
    echo "WARNING: 現在のブランチ($CURRENT_BRANCH)のまま継続します(要求: $JETRACER_GIT_BRANCH)。" >&2
  fi
else
  [[ ! -e "$JETRACER_SRC" ]] \
    || fail "jetracer source pathがgit repositoryではありません: $JETRACER_SRC"
  git clone --branch "$JETRACER_GIT_BRANCH" "$JETRACER_GIT_URL" "$JETRACER_SRC"
fi

# ip_status.service用のwifi_stats.py。FaBoリポジトリのファイルは改変しない方針のため、
# 常にshareディレクトリへコピーし、コピーに対して修正を当てて使う。
WIFI_STATS_SRC="$JETRACER_SRC/utils/wifi_stats.py"
WIFI_STATS="$JETRACER_SHARE_DIR/wifi_stats.py"
if [[ -f "$WIFI_STATS_SRC" ]]; then
  cp "$WIFI_STATS_SRC" "$WIFI_STATS"
else
  echo "utils/wifi_stats.py が現在のcheckoutに無いため、origin/$JETRACER_GIT_BRANCH から抽出します。"
  git -C "$JETRACER_SRC" show "origin/$JETRACER_GIT_BRANCH:utils/wifi_stats.py" \
    > "$WIFI_STATS" \
    || fail "origin/$JETRACER_GIT_BRANCH から utils/wifi_stats.py を取得できません"
fi
# find_ifaceがプレフィックスの優先順を無視するバグの修正: /sys/class/netの列挙順で
# usb0がl4tbr0より先に返ると、IPv4を持たないusb0が選ばれOLEDのUSB行がN/Aになる
# (JetsonのUSBガジェットIP 192.168.55.1はブリッジl4tbr0側に付く。2026-08-10実機確認)。
python - "$WIFI_STATS" <<'PY'
import sys
path = sys.argv[1]
src = open(path).read()
old = '''    for dev in os.listdir("/sys/class/net"):
        if any(dev.startswith(p) for p in prefixes):
            return dev
    return None'''
new = '''    devs = sorted(os.listdir("/sys/class/net"))
    for pfx in prefixes:
        for dev in devs:
            if dev.startswith(pfx):
                return dev
    return None'''
if new in src:
    print("find_iface: 既に修正済み")
elif old in src:
    open(path, "w").write(src.replace(old, new))
    print("find_iface: プレフィックス優先順を尊重するよう修正しました")
else:
    print("WARNING: find_ifaceの既知パターンが見つかりません(上流変更の可能性)。手動確認してください。", file=sys.stderr)
PY
echo "wifi_stats.py: $WIFI_STATS"

# JupyterLabの初期フォルダはFaBoJetRacerのnotebooks(jetpack7.2のハンズオン一式)にする。
JETRACER_NOTEBOOKS="$JETRACER_SRC/notebooks"
if [[ ! -d "$JETRACER_NOTEBOOKS" ]]; then
  echo "WARNING: $JETRACER_NOTEBOOKS がありません。JupyterLabのrootは $JETRACER_SRC にします。" >&2
  JETRACER_NOTEBOOKS="$JETRACER_SRC"
fi
echo "JupyterLab root: $JETRACER_NOTEBOOKS"

# setup.pyのinstall_requires(adafruit-circuitpython-servokit)は導入済みのため--no-deps。
python -m pip uninstall -y jetracer >/dev/null 2>&1 || true
python -m pip install \
  --editable "$JETRACER_SRC" \
  --no-deps \
  --no-build-isolation

JETRACER_EXPECTED_SRC="$JETRACER_SRC" python -P - <<'PY'
from pathlib import Path
import os
import jetracer
from jetracer.nvidia_racecar import NvidiaRacecar

source_root = Path(os.environ["JETRACER_EXPECTED_SRC"]).resolve()
module_path = Path(jetracer.__file__).resolve()
print("jetracer module:", module_path)
if source_root not in module_path.parents:
    raise RuntimeError(f"jetracerがgit cloneから読み込まれていません: {module_path}")
print("NvidiaRacecar import: OK (instantiation requires PCA9685 hardware)")
PY

# ===== CSI camera (IMX219) device-tree overlay =====
# JetPack 7.2ではjetson-io.pyが「No DTB found」で動作しない（実機確認済み）。
# また、extlinux.confのOVERLAYS行はFDT行なしではUEFIランチャーに無視される。
# そこでfdtoverlayでベースDTB+カメラoverlayを事前マージし、FDT行で直接指定する
# （Orin Nano Super + JP7.2実機でこの方式によりIMX219が/dev/video0として認識）。
CAMERA_REBOOT_REQUIRED=0
if [[ "$WITH_CAMERA" == "1" ]]; then
  # I2Cクロックが既に希望値かどうかも「設定済み」判定に含める。
  I2C7_CLOCK_CURRENT=""
  if [[ -f "/proc/device-tree${I2C7_NODE}/clock-frequency" ]]; then
    I2C7_CLOCK_CURRENT="$(od -An -tu4 --endian=big "/proc/device-tree${I2C7_NODE}/clock-frequency" 2>/dev/null | tr -d ' ')"
  fi
  I2C7_CLOCK_OK=1
  if [[ "$I2C7_CLOCK" != "0" && -n "$I2C7_CLOCK_CURRENT" && "$I2C7_CLOCK_CURRENT" != "$I2C7_CLOCK" ]]; then
    I2C7_CLOCK_OK=0
  fi
  if compgen -G "/dev/video*" >/dev/null && lsmod | grep -q '^nv_imx219' && [[ "$I2C7_CLOCK_OK" -eq 1 ]]; then
    echo "CSI camera + I2C clock: already configured (/dev/video* present, i2c7=${I2C7_CLOCK_CURRENT:-unknown}Hz)"
  else
    EXTLINUX_CONF=/boot/extlinux/extlinux.conf
    CAMERA_DTBO="/boot/$CAMERA_OVERLAY_NAME"
    CAMERA_STAGE_OK=1

    if [[ ! -f "$EXTLINUX_CONF" ]]; then
      echo "WARNING: $EXTLINUX_CONF がないため、カメラoverlay設定をスキップします。" >&2
      CAMERA_STAGE_OK=0
    fi
    if [[ "$CAMERA_STAGE_OK" -eq 1 && ! -f "$CAMERA_DTBO" ]]; then
      echo "WARNING: カメラoverlayが見つかりません: $CAMERA_DTBO" >&2
      echo "利用可能なcamera overlay:" >&2
      ls /boot/*camera*.dtbo 2>/dev/null >&2 || true
      CAMERA_STAGE_OK=0
    fi
    command -v fdtoverlay >/dev/null 2>&1 || CAMERA_STAGE_OK=0
    command -v fdtget >/dev/null 2>&1 || CAMERA_STAGE_OK=0

    if [[ "$CAMERA_STAGE_OK" -eq 1 ]]; then
      # 実行中システムのcompatible第1要素と一致するベースDTBを一意に特定する。
      SYSTEM_COMPAT="$(tr '\0' '\n' < /proc/device-tree/compatible | head -n 1)"
      BASE_DTB=""
      BASE_DTB_MATCHES=0
      for dtb in /boot/tegra*.dtb; do
        [[ -f "$dtb" ]] || continue
        case "$(basename "$dtb")" in kernel_*) continue ;; esac
        DTB_COMPAT="$(fdtget "$dtb" / compatible 2>/dev/null | awk '{print $1}')"
        if [[ "$DTB_COMPAT" == "$SYSTEM_COMPAT" ]]; then
          BASE_DTB="$dtb"
          BASE_DTB_MATCHES=$((BASE_DTB_MATCHES + 1))
        fi
      done

      if [[ -z "$BASE_DTB" || "$BASE_DTB_MATCHES" -ne 1 ]]; then
        echo "WARNING: システムcompatible($SYSTEM_COMPAT)に一致するベースDTBを一意に特定できません(matches=$BASE_DTB_MATCHES)。" >&2
        echo "WARNING: ブート破損を避けるため、カメラoverlay設定をスキップします。" >&2
      else
        echo "Camera base DTB: $BASE_DTB (compatible: $SYSTEM_COMPAT)"
        MERGED_DTB="/boot/kernel_$(basename "${BASE_DTB%.dtb}")-jetracer-camera.dtb"
        MERGED_TMP="$TMP/merged-camera.dtb"

        fdtoverlay -i "$BASE_DTB" -o "$MERGED_TMP" "$CAMERA_DTBO"
        IMX_NODES="$(dtc -I dtb -O dts "$MERGED_TMP" 2>/dev/null | grep -c imx219 || true)"
        [[ "$IMX_NODES" -gt 0 ]] \
          || fail "マージ後DTBにimx219ノードがありません: $MERGED_TMP"
        echo "Merged DTB: imx219 nodes = $IMX_NODES"

        # 40ピンヘッダI2C(バス7)のクロックをJP6相当の100kHzへ変更する。
        # JP7.2既定の400kHzではSSD1306がACKを返しつつ表示不能になる(実機確認)。
        if [[ "$I2C7_CLOCK" != "0" ]]; then
          if fdtget "$MERGED_TMP" "$I2C7_NODE" clock-frequency >/dev/null 2>&1; then
            fdtput -t u "$MERGED_TMP" "$I2C7_NODE" clock-frequency "$I2C7_CLOCK"
            echo "I2C7 clock patched: $(fdtget "$MERGED_TMP" "$I2C7_NODE" clock-frequency) Hz ($I2C7_NODE)"
          else
            echo "WARNING: DTBに $I2C7_NODE が見つからないため、I2Cクロック変更をスキップします。" >&2
          fi
        fi

        # 既存のFDT行が当インストーラー由来でない場合は上書きしない。
        EXISTING_FDT="$(awk '/^LABEL primary/,/^$/ { if ($1 == "FDT") print $2 }' "$EXTLINUX_CONF" | head -n 1)"
        if [[ -n "$EXISTING_FDT" && "$EXISTING_FDT" != /boot/kernel_*-jetracer-camera.dtb ]]; then
          echo "WARNING: extlinux.confに独自のFDT設定があります: $EXISTING_FDT" >&2
          echo "WARNING: 上書きせずカメラ設定をスキップします。手動でoverlayを統合してください。" >&2
        else
          sudo cp "$MERGED_TMP" "$MERGED_DTB"
          sudo cp -a "$EXTLINUX_CONF" "$EXTLINUX_CONF.bak.jetracer.$(date +%Y%m%d%H%M%S)"
          if [[ -n "$EXISTING_FDT" ]]; then
            sudo sed -i "s|^\(\s*FDT\).*|\1 $MERGED_DTB|" "$EXTLINUX_CONF"
          else
            sudo sed -i "/^      INITRD \/boot\/initrd$/a\\      FDT $MERGED_DTB" "$EXTLINUX_CONF"
          fi
          grep -q "FDT $MERGED_DTB" "$EXTLINUX_CONF" \
            || fail "extlinux.confへのFDT行追加に失敗しました"
          CAMERA_REBOOT_REQUIRED=1
          echo "CSI camera overlay configured: $MERGED_DTB"
          echo "NOTE: カメラ有効化には再起動が必要です（このインストーラーは再起動しません）。"
        fi
      fi
    fi
  fi
else
  echo "WITH_CAMERA=0: CSIカメラoverlay設定をスキップします。"
fi

# ===== TensorRT + torch2trt (03_optimize_model / 16_convert 用) =====
if [[ "$WITH_TENSORRT" == "1" ]]; then
  echo "TensorRT (pip) + torch2trt を導入します。失敗時は --no-tensorrt で再実行できます。"

  # JetPack 7系のTensorRTはSBSA CUDA stackを使うため、pipのcu13系wheelを導入する。
  # TRT 11はINT8キャリブレータAPI(CalibrationAlgoType等)が削除されており
  # torch2trt 0.5.0がimportできないため、10系に固定する(実機検証済み: 10.16でOK)。
  # 失敗を許容する1回目はif条件として実行する（ERRトラップ対象外）。
  if python -m pip install \
    --constraint "$RUNTIME_CONSTRAINTS" \
    --extra-index-url "$NVIDIA_PIP_INDEX" \
    "tensorrt-cu13<11"; then
    echo "tensorrt-cu13 (<11): OK"
  else
    echo "tensorrt-cu13の導入に失敗したため、tensorrtメタパッケージを試します。"
    python -m pip install \
      --constraint "$RUNTIME_CONSTRAINTS" \
      --extra-index-url "$NVIDIA_PIP_INDEX" \
      "tensorrt<11"
  fi

  python -P - <<'PY'
import tensorrt as trt

print("TensorRT:", trt.__version__)
major = int(trt.__version__.split(".")[0])
if major < 10:
    raise RuntimeError(f"TensorRT 10以降を想定しています: {trt.__version__}")
logger = trt.Logger(trt.Logger.WARNING)
builder = trt.Builder(logger)
if builder is None:
    raise RuntimeError("TensorRT Builderを作成できません")
print("TensorRT Builder: OK")
PY

  TORCH2TRT_DIR="$TMP/torch2trt"
  git clone --depth 1 "$TORCH2TRT_GIT_URL" "$TORCH2TRT_DIR"
  python -m pip install \
    --constraint "$RUNTIME_CONSTRAINTS" \
    --no-deps \
    --no-build-isolation \
    "$TORCH2TRT_DIR"

  # 実GPUで小型モデルをfp16変換し、数値一致まで確認する。
  python -P - <<'PY'
import torch
from torch2trt import torch2trt

model = torch.nn.Sequential(
    torch.nn.Conv2d(3, 8, kernel_size=3, padding=1),
    torch.nn.ReLU(),
    torch.nn.AdaptiveAvgPool2d((1, 1)),
    torch.nn.Flatten(),
    torch.nn.Linear(8, 4),
).cuda().eval()

x = torch.randn((1, 3, 64, 64), device="cuda")
model_trt = torch2trt(model, [x], fp16_mode=True)

with torch.no_grad():
    y = model(x)
    y_trt = model_trt(x)

err = float((y - y_trt).abs().max())
print("torch2trt fp16 max abs error:", err)
if err > 0.05:
    raise RuntimeError(f"torch2trt変換結果の誤差が大きすぎます: {err}")
print("torch2trt conversion: OK")
PY
else
  echo "WITH_TENSORRT=0: TensorRT/torch2trtの導入をスキップします。"
  echo "NOTE: 03_optimize_model / 16_convert ノートブックは実行できません。"
fi

# ===== ResNet18 ImageNet学習済み重みを明示的にキャッシュ =====
RESNET18_CACHE_DIR="$JETRACER_HOME/.cache/torch/hub/checkpoints"
RESNET18_FILE="$RESNET18_CACHE_DIR/resnet18-f37072fd.pth"
RESNET18_PART="$RESNET18_FILE.part"
RESNET18_URL="https://download.pytorch.org/models/resnet18-f37072fd.pth"

sudo install -d -m 0755 -o "$JETRACER_USER" -g "$JETRACER_USER" "$RESNET18_CACHE_DIR"

RESNET18_VALID=0
if [[ -s "$RESNET18_FILE" ]]; then
  RESNET18_SHA256="$(sha256sum "$RESNET18_FILE" | awk '{print $1}')"
  if [[ "$RESNET18_SHA256" == f37072fd* ]]; then
    RESNET18_VALID=1
    echo "ResNet18 weights: already cached ($RESNET18_SHA256)"
  else
    echo "WARNING: 既存のResNet18重みのSHA256が不正なため再取得します: $RESNET18_SHA256" >&2
  fi
fi

if [[ "$RESNET18_VALID" -ne 1 ]]; then
  sudo rm -f "$RESNET18_FILE" "$RESNET18_PART"
  sudo -u "$JETRACER_USER" curl -fL --retry 5 --retry-delay 3 \
    "$RESNET18_URL" -o "$RESNET18_PART"

  RESNET18_SHA256="$(sha256sum "$RESNET18_PART" | awk '{print $1}')"
  [[ "$RESNET18_SHA256" == f37072fd* ]] \
    || fail "ResNet18重みのSHA256が一致しません: $RESNET18_SHA256"

  sudo -u "$JETRACER_USER" mv "$RESNET18_PART" "$RESNET18_FILE"
  sudo chmod 0644 "$RESNET18_FILE"
  echo "ResNet18 weights downloaded: $RESNET18_SHA256"
fi

ls -lh "$RESNET18_CACHE_DIR"

TORCH_HOME="$JETRACER_HOME/.cache/torch" python -P - <<'PY'
from pathlib import Path

import torch
from torchvision.models import ResNet18_Weights, resnet18

checkpoint = (
    Path(torch.hub.get_dir())
    / "checkpoints"
    / "resnet18-f37072fd.pth"
)
if not checkpoint.is_file():
    raise RuntimeError(f"ResNet18 checkpointがありません: {checkpoint}")

model = resnet18(weights=ResNet18_Weights.IMAGENET1K_V1)
print("ResNet18 pretrained weights: OK")
print("Checkpoint:", checkpoint)
print("Parameters:", sum(parameter.numel() for parameter in model.parameters()))
PY

# ===== 依存関係の総合検証 =====
EXPECTED_OPENCV_VERSION="$PACKAGE_VERSION" WITH_TENSORRT="$WITH_TENSORRT" python -P - <<'PY'
from importlib.metadata import PackageNotFoundError, version
import os
import cv2
import torch

packages = [
    "traitlets",
    "ipywidgets",
    "jupyterlab",
    "jupyter-server",
    "Pillow",
    "tqdm",
    "matplotlib",
    "jetcam",
    "jupyter_clickable_image_widget",
    "Jetson.GPIO",
    "smbus",
    "smbus2",
    "adafruit-circuitpython-servokit",
    "Adafruit-SSD1306",
    "jetracer",
]
if os.environ.get("WITH_TENSORRT") == "1":
    packages += ["torch2trt"]

print("=" * 72)
print("JetRacer dependency verification")
for package in packages:
    try:
        print(f"{package}: {version(package)}")
    except PackageNotFoundError as exc:
        raise RuntimeError(f"Required package is missing: {package}") from exc

if os.environ.get("WITH_TENSORRT") == "1":
    # pipのTensorRTはtensorrt / tensorrt-cu13 等の複数名で配布される。
    trt_version = None
    for trt_name in ("tensorrt", "tensorrt-cu13", "tensorrt-cu12"):
        try:
            trt_version = version(trt_name)
            print(f"{trt_name}: {trt_version}")
            break
        except PackageNotFoundError:
            continue
    if trt_version is None:
        raise RuntimeError("Required package is missing: tensorrt (or tensorrt-cu13)")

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
print(cuda_feature)
print(gstreamer_feature)
print("OpenCV CUDA devices:", cv2.cuda.getCudaEnabledDeviceCount())
print("PyTorch:", torch.__version__)
print("PyTorch CUDA:", torch.cuda.is_available())

if "YES" not in cuda_feature:
    raise RuntimeError("OpenCV CUDA support is no longer enabled")
if "YES" not in gstreamer_feature:
    raise RuntimeError("OpenCV GStreamer support is no longer enabled")
if cv2.cuda.getCudaEnabledDeviceCount() < 1:
    raise RuntimeError("OpenCV cannot access a CUDA device")
if not torch.cuda.is_available():
    raise RuntimeError("PyTorch CUDA is unavailable")

print("JetRacer dependencies + CUDA/GStreamer verification: OK")
print("=" * 72)
PY

# pip check: nvidia-cusparselt-cu13のplatform判定1件だけを許容する。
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
  else
    cat "$PIP_CHECK_LOG" >&2
    fail "pip checkで許容対象以外の依存関係エラーが見つかりました"
  fi
fi

# ===== JupyterLab設定 + systemdサービス =====
if [[ "$WITH_SERVICES" == "1" ]]; then
  # パスワードハッシュを生成し、jupyter server設定へ書き込む。
  mkdir -p "$HOME/.jupyter"
  JUPYTER_CONFIG_JSON="$HOME/.jupyter/jupyter_server_config.json"
  JUPYTER_PASSWORD="$JUPYTER_PASSWORD" JUPYTER_CONFIG_JSON="$JUPYTER_CONFIG_JSON" python - <<'PY'
import json
import os
from pathlib import Path

from jupyter_server.auth import passwd

config_path = Path(os.environ["JUPYTER_CONFIG_JSON"])
config = {}
if config_path.is_file():
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        config = {}

hashed = passwd(os.environ["JUPYTER_PASSWORD"])
config.setdefault("IdentityProvider", {})["hashed_password"] = hashed
config["IdentityProvider"]["token"] = ""
config.setdefault("ServerApp", {})["token"] = ""

config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
print("Jupyter server config:", config_path)
PY

  # FaBo JP6スクリプト同等のUI設定: ダークテーマ + autosave無効。
  JLAB_SETTINGS_DIR="$TARGET_PREFIX/share/jupyter/lab/settings"
  mkdir -p "$JLAB_SETTINGS_DIR"
  cat > "$JLAB_SETTINGS_DIR/overrides.json" <<'EOF'
{
  "@jupyterlab/apputils-extension:themes": {
    "theme": "JupyterLab Dark"
  },
  "@jupyterlab/docmanager-extension:plugin": {
    "autosave": false
  }
}
EOF

  JUPYTER_SERVICE_ENV_BLINKA=""
  if [[ -n "$BLINKA_FORCE_LINE" ]]; then
    JUPYTER_SERVICE_ENV_BLINKA="Environment=BLINKA_FORCEBOARD=$JETSON_MODEL_NAME_VALUE"
  fi

  sudo tee /etc/systemd/system/jupyterlab.service >/dev/null <<EOF
[Unit]
Description=JupyterLab (FaBo JetRacer, conda env: $TARGET_ENV)
After=network.target

[Service]
Type=simple
User=$JETRACER_USER
Environment=JETSON_MODEL_NAME=$JETSON_MODEL_NAME_VALUE
$JUPYTER_SERVICE_ENV_BLINKA
Environment=PATH=$TARGET_PREFIX/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
WorkingDirectory=$JETRACER_NOTEBOOKS
ExecStart=$TARGET_PREFIX/bin/jupyter lab --ip=0.0.0.0 --port=$JUPYTER_PORT --no-browser --ServerApp.root_dir=$JETRACER_NOTEBOOKS
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

  sudo tee /etc/systemd/system/ip_status.service >/dev/null <<EOF
[Unit]
Description=JetRacer IP status on SSD1306 OLED
After=multi-user.target

[Service]
Type=simple
User=$JETRACER_USER
WorkingDirectory=$JETRACER_HOME
Environment=JETSON_MODEL_NAME=$JETSON_MODEL_NAME_VALUE
$JUPYTER_SERVICE_ENV_BLINKA
ExecStartPre=/bin/sleep 25
ExecStart=$TARGET_PREFIX/bin/python $IP_STATUS_WRAPPER $WIFI_STATS
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

  sudo systemctl daemon-reload
  sudo systemctl enable --now jupyterlab.service

  # JupyterLabの起動をHTTP応答で確認する。
  JUPYTER_UP=0
  for _ in $(seq 1 30); do
    if curl -sf -o /dev/null "http://127.0.0.1:$JUPYTER_PORT/api" ||
       curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$JUPYTER_PORT/" |
         grep -qE '^(200|302|303)$'; then
      JUPYTER_UP=1
      break
    fi
    sleep 2
  done
  if [[ "$JUPYTER_UP" -eq 1 ]]; then
    echo "jupyterlab.service: OK (port $JUPYTER_PORT)"
  else
    sudo systemctl status jupyterlab.service --no-pager >&2 || true
    fail "JupyterLabがport $JUPYTER_PORT で応答しません"
  fi

  # OLEDを検出済みの場合は起動成功を必須にする。未検出時は警告のみ。
  sudo systemctl enable --now ip_status.service || true
  sleep 8
  IP_STATUS_ACTIVE=0
  systemctl is-active --quiet ip_status.service && IP_STATUS_ACTIVE=1
  IP_STATUS_RESTARTS="$(systemctl show -p NRestarts --value ip_status.service 2>/dev/null || echo unknown)"
  if [[ "$IP_STATUS_ACTIVE" -eq 1 && "$IP_STATUS_RESTARTS" == "0" ]]; then
    echo "ip_status.service: OK (SSD1306 OLED, restarts=0)"
  elif [[ "$OLED_DETECTED" -eq 1 ]]; then
    sudo systemctl status ip_status.service --no-pager >&2 || true
    sudo journalctl -u ip_status.service -n 30 --no-pager >&2 || true
    fail "SSD1306(バス$OLED_BUS)を検出済みですが、ip_status.serviceが安定起動しません (active=$IP_STATUS_ACTIVE, restarts=$IP_STATUS_RESTARTS)"
  else
    echo "WARNING: ip_status.serviceが安定起動していません。OLED(SSD1306, 0x3c)の接続を確認してください。" >&2
    sudo systemctl status ip_status.service --no-pager >&2 || true
  fi
else
  echo "WITH_SERVICES=0: systemdサービス(jupyterlab / ip_status)の設定をスキップします。"
fi

# ===== Jetson USB device-mode network permanent repair =====
# USB Ethernet経由のSSHを一時切断する可能性があるため最後に実行する。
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
echo "========================================================================"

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
echo "Conda:        $(conda --version)"
echo "Environment:  $TARGET_ENV ($TARGET_PREFIX)"
echo "Python:       $TARGET_PYTHON_VERSION"
echo "JetRacer src: $JETRACER_SRC (branch: $(git -C "$JETRACER_SRC" branch --show-current 2>/dev/null || echo "$JETRACER_GIT_BRANCH"))"
echo "PyTorch:      $(python -c 'import torch; print(torch.__version__)')"
echo "OpenCV:       $(python -c 'import importlib.metadata as m; print(m.version("opencv-python-headless"))')"
if [[ "$WITH_TENSORRT" == "1" ]]; then
  echo "TensorRT:     $(python -c 'import tensorrt; print(tensorrt.__version__)' 2>/dev/null || echo unknown)"
  echo "torch2trt:    installed"
else
  echo "TensorRT:     skipped (--no-tensorrt)"
fi
if [[ "$WITH_SERVICES" == "1" ]]; then
  echo "JupyterLab:   http://<jetson-ip>:$JUPYTER_PORT/ (password: $JUPYTER_PASSWORD)"
  echo "Services:     jupyterlab.service / ip_status.service"
fi
echo "USB network:  ${USB_NET_ADDRESS} via USB gadget"
if [[ "$WITH_CAMERA" == "1" ]]; then
  if [[ "$CAMERA_REBOOT_REQUIRED" -eq 1 ]]; then
    echo "CSI camera:   configured (FDT merged DTB) — 再起動後に /dev/video0 が出現します"
  elif compgen -G "/dev/video*" >/dev/null; then
    echo "CSI camera:   OK ($(ls /dev/video* 2>/dev/null | tr '\n' ' '))"
  else
    echo "CSI camera:   NOT configured (上記WARNINGを確認してください)"
  fi
  echo "Camera fixes: nvmap udev 0660 / rtcpu no-suspend / jetracer-camera-revive"
fi
echo "------------------------------------------------------------------------"
if [[ "$CAMERA_REBOOT_REQUIRED" -eq 1 ]]; then
  echo "NOTE: IMX219を有効化するため再起動してください: sudo reboot"
fi
echo "NOTE: JetPack 7.2ではjetson-io.pyは動作しません(No DTB found)。カメラ設定は"
echo "      本インストーラーのFDTマージ方式を使用します(--camera-overlayで変更可)。"
echo "NOTE: i2c/gpioグループ変更は再ログイン後に有効になります。"
echo "========================================================================"
"""


def _bootstrap_candidates() -> list[Path]:
    """共通基盤スクリプトの探索候補を、優先度順に返す。"""
    candidates: list[Path] = []

    override = os.environ.get("JETSON_INSTALLER_COMMON_DIR")
    if override:
        candidates.append(Path(override).expanduser() / BOOTSTRAP_RELATIVE_PATH.name)

    # script/ → スキルディレクトリ → レポジトリルート の順に、
    # common/配下と直置きの両方を探す（単体コピーでの運用も許容する）。
    for parent in Path(__file__).resolve().parents[:4]:
        candidates.append(parent / BOOTSTRAP_RELATIVE_PATH)
        candidates.append(parent / BOOTSTRAP_RELATIVE_PATH.name)

    return candidates


def find_bootstrap_script() -> Path:
    for candidate in _bootstrap_candidates():
        if candidate.is_file():
            return candidate
    searched = "\n".join(f"  - {path}" for path in _bootstrap_candidates())
    raise FileNotFoundError(
        f"共有インストール基盤が見つかりません: {BOOTSTRAP_RELATIVE_PATH}\n"
        "JetsonSkillsレポジトリ全体をcloneして実行するか、"
        "JETSON_INSTALLER_COMMON_DIR で common/ の場所を指定してください。\n"
        f"探索したパス:\n{searched}"
    )


def build_installer_bash() -> str:
    """head + 共通基盤 + tail を連結し、実行可能な1本のBashを生成する。"""
    bootstrap = find_bootstrap_script().read_text(encoding="utf-8")

    for placeholder, value in BOOTSTRAP_PLACEHOLDERS.items():
        if placeholder not in bootstrap:
            raise ValueError(f"共有基盤にプレースホルダーがありません: {placeholder}")
        bootstrap = bootstrap.replace(placeholder, value)

    remaining = sorted(set(re.findall(r"@@[A-Z_]+@@", bootstrap)))
    if remaining:
        raise ValueError(f"共有基盤に未置換のプレースホルダーがあります: {remaining}")

    return (
        INSTALLER_HEAD_BASH.lstrip("\n")
        + "\n"
        + bootstrap
        + "\n"
        + INSTALLER_TAIL_BASH.lstrip("\n")
    )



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
            "JetPack 7.2 / Jetson OrinへFaBo JetRacer (jetpack7.2)、PyTorch cu130、"
            "CUDA+GStreamer対応OpenCV、TensorRT/torch2trtを導入します。"
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--target-env", default="jetracer", help="Conda環境名")
    parser.add_argument("--jobs", type=int, default=2, help="OpenCVビルド並列数")
    parser.add_argument(
        "--miniconda-dir",
        type=Path,
        default=Path.home() / "miniconda",
        help="Minicondaのインストール先",
    )
    parser.add_argument(
        "--wheel-dir",
        type=Path,
        default=Path.home() / "wheels/opencv-jp72-py313-v2",
        help="OpenCV Wheelとログの永続保存先(LeRobotインストーラーと共有)",
    )
    parser.add_argument(
        "--jetracer-src",
        type=Path,
        default=Path.home() / "jetracer",
        help="FaBo jetracerのGit clone先",
    )
    parser.add_argument(
        "--jetracer-git-url",
        default="https://github.com/FaBoPlatform/jetracer.git",
        help="jetracerリポジトリURL",
    )
    parser.add_argument(
        "--jetracer-branch",
        default="jetpack7.2",
        help="jetracerブランチ",
    )
    parser.add_argument(
        "--user",
        default="jetson",
        help="サービス実行・キャッシュ配置の対象ユーザー",
    )
    parser.add_argument(
        "--jetson-model",
        default="JETSON_ORIN_NANO",
        help="Jetson.GPIO/BlinkaのJETSON_MODEL_NAME値",
    )
    parser.add_argument(
        "--jupyter-port", type=int, default=8888, help="JupyterLabポート"
    )
    parser.add_argument(
        "--jupyter-password", default="jetson", help="JupyterLabログインパスワード"
    )
    parser.add_argument(
        "--with-tensorrt",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="TensorRT(pip)とtorch2trtを導入(03/16ノートブック用)",
    )
    parser.add_argument(
        "--with-services",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="jupyterlab.service / ip_status.service を設定",
    )
    parser.add_argument(
        "--with-camera",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="CSIカメラ(IMX219)のDTオーバーレイをFDTマージ方式で設定(要再起動)",
    )
    parser.add_argument(
        "--camera-overlay",
        default="tegra234-p3767-camera-p3768-imx219-dual.dtbo",
        help="/boot内のカメラoverlay dtboファイル名",
    )
    parser.add_argument(
        "--i2c7-clock",
        type=int,
        default=100000,
        help="40ピンヘッダI2C(バス7)のクロックHz。JP7.2既定400kHzはSSD1306が不安定。0で変更しない",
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
            "JETRACER_SRC": str(args.jetracer_src.expanduser().resolve()),
            "JETRACER_GIT_URL": args.jetracer_git_url,
            "JETRACER_GIT_BRANCH": args.jetracer_branch,
            "JETRACER_USER": args.user,
            "JETSON_MODEL_NAME_VALUE": args.jetson_model,
            "JUPYTER_PORT": str(args.jupyter_port),
            "JUPYTER_PASSWORD": args.jupyter_password,
            "WITH_TENSORRT": _bool_env(args.with_tensorrt),
            "WITH_SERVICES": _bool_env(args.with_services),
            "WITH_CAMERA": _bool_env(args.with_camera),
            "CAMERA_OVERLAY_NAME": args.camera_overlay,
            "I2C7_CLOCK": str(args.i2c7_clock),
            "TMP_PARENT": str(args.tmp_parent.expanduser().resolve()),
            "REUSE_OPENCV_WHEEL": _bool_env(args.reuse_opencv_wheel),
            "REUSE_PYTORCH_CU130": _bool_env(args.reuse_pytorch_cu130),
            "USB_NET_IFACE": args.usb_net_iface,
            "USB_NET_BRIDGE": args.usb_net_bridge,
            "USB_NET_ADDRESS": args.usb_net_address,
        }
    )
    if args.cuda_home_override:
        env["CUDA_HOME_OVERRIDE"] = str(args.cuda_home_override.expanduser().resolve())
    for key, value in args.env:
        env[key] = value
    return env


def _summary(env: dict[str, str], cwd: Path) -> str:
    keys = (
        "TARGET_ENV",
        "JOBS",
        "MINICONDA_DIR",
        "WHEEL_DIR",
        "JETRACER_SRC",
        "JETRACER_GIT_URL",
        "JETRACER_GIT_BRANCH",
        "JETRACER_USER",
        "JETSON_MODEL_NAME_VALUE",
        "JUPYTER_PORT",
        "WITH_TENSORRT",
        "WITH_SERVICES",
        "WITH_CAMERA",
        "CAMERA_OVERLAY_NAME",
        "I2C7_CLOCK",
        "TMP_PARENT",
        "CUDA_HOME_OVERRIDE",
        "REUSE_OPENCV_WHEEL",
        "REUSE_PYTORCH_CU130",
        "USB_NET_IFACE",
        "USB_NET_BRIDGE",
        "USB_NET_ADDRESS",
    )
    lines = [f"Installer v{INSTALLER_VERSION}", f"cwd={cwd}"]
    lines.extend(f"{key}={env[key]}" for key in keys if key in env)
    return "\n".join(lines)


def run_installer(installer_bash: str, env: dict[str, str], cwd: Path) -> int:
    cwd = cwd.expanduser().resolve()
    if not cwd.is_dir():
        raise FileNotFoundError(f"作業ディレクトリがありません: {cwd}")

    tmp_parent = Path(env["TMP_PARENT"])
    tmp_parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="jetracer-skill-launcher.", dir=tmp_parent) as td:
        bash_path = Path(td) / "install_jetracer_v1.sh"
        bash_path.write_text(installer_bash, encoding="utf-8")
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

    try:
        installer_bash = build_installer_bash()
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.print_bash:
        sys.stdout.write(installer_bash)
        return 0

    env = build_environment(args)
    cwd = args.cwd.expanduser().resolve()

    if args.dry_run:
        print(_summary(env, cwd))
        print(f"共有基盤: {find_bootstrap_script()}")
        print("dry-run: システム変更は行っていません。")
        return 0

    try:
        return run_installer(installer_bash, env, cwd)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
