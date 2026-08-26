# ===== 依存関係の総合検証 =====
# JetRacerが使う全パッケージのimportとCUDA/GStreamer有効性、pip checkまで。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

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

