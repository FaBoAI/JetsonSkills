# ===== LeRobot依存パッケージと検証 =====
# core / training / dataset 依存の導入、editable install、総合検証、pip check。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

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

