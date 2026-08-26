#!/usr/bin/env python3
"""LeRobot 0.6.0 installer launcher for JetPack 7.2 / Jetson Orin.

このPythonエントリポイントは、検証済みBashインストーラーを組み立てて実行する。
インストーラー本体は3つの部品を連結して生成される:

1. INSTALLER_HEAD_BASH        - shebang / エラーハンドラ / LeRobot固有の変数
2. common/bootstrap_conda_cuda_opencv_pytorch.sh
                              - jetracer-installerと共有する共通基盤
                                (Miniconda / JetPack 7.2確認 / CUDA 13.2 /
                                 CUDA+GStreamer対応OpenCVカスタムWheel /
                                 PyTorch cu130)
3. INSTALLER_TAIL_BASH        - LeRobot固有処理 (ソースclone・patch、依存導入、
                                USBオーディオ/ネットワーク設定 等)

共通基盤はjetracer-installerと同一ファイルを参照するため、片方だけを修正して
もう片方が取り残される事故を防げる。OpenCV Wheelの保存先も共有するため、
どちらかで構築済みならビルドはスキップされる。

インストーラーの環境変数は主要なものをコマンドラインオプションとして公開し、
生成したBashを一時ファイルへ書き出して、シグナル転送付きで実行する。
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

INSTALLER_VERSION = "13"

# jetracer-installerと共有するインストール基盤。レポジトリルートからの相対パス。
BOOTSTRAP_RELATIVE_PATH = Path("common") / "bootstrap_conda_cuda_opencv_pytorch.sh"

# 共通基盤テンプレート内のプレースホルダー置換表。
BOOTSTRAP_PLACEHOLDERS = {
    "@@TARGET_ENV_DEFAULT@@": "lerobot",
    "@@TMP_LABEL@@": "lerobot-jp72",
    "@@BASHRC_LABEL@@": "lerobot",
}

INSTALLER_HEAD_BASH = r"""
#!/usr/bin/env bash
# JetPack 7.2 / Jetson Orin / CUDA 13.2 / Conda Python 3.13
# LeRobot 0.6.0 installer (共通基盤 + LeRobot固有処理)。
# v13: 共通基盤を common/bootstrap_conda_cuda_opencv_pytorch.sh へ分離し、
#      jetracer-installer と共有する。pip wheelのERRトラップ処理も統一。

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
LERO_VERSION="${LERO_VERSION:-0.6.0}"
LEROBOT_GIT_URL="${LEROBOT_GIT_URL:-https://github.com/huggingface/lerobot.git}"
LEROBOT_GIT_TAG="${LEROBOT_GIT_TAG:-v${LERO_VERSION}}"
LEROBOT_SRC="${LEROBOT_SRC:-$HOME/src/lerobot-${LERO_VERSION}-cu130}"
"""

INSTALLER_TAIL_BASH = r"""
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
            "JetPack 7.2 / Jetson OrinへLeRobot 0.6.0、PyTorch cu130、"
            "CUDA+GStreamer対応OpenCVを導入します。"
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--target-env", default="lerobot", help="Conda環境名")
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


def run_installer(installer_bash: str, env: dict[str, str], cwd: Path) -> int:
    cwd = cwd.expanduser().resolve()
    if not cwd.is_dir():
        raise FileNotFoundError(f"作業ディレクトリがありません: {cwd}")

    tmp_parent = Path(env["TMP_PARENT"])
    tmp_parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="lerobot-skill-launcher.", dir=tmp_parent) as td:
        bash_path = Path(td) / "install_lerobot_v12.sh"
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
