# ===== LeRobot v0.6.0のcloneとCUDA 13向けpatch =====
# pyproject.tomlのtorch/torchvision/indexをcu130へ書き換え、
# aarch64ではtorchcodecを外してPyAV fallbackを使う。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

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

