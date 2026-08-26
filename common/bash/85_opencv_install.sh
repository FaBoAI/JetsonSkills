# ===== OpenCVカスタムWheelの検証と導入 =====
# 対象Pythonでwheelを事前検証 → 既存cv2を除去 → 導入 → 導入後再検証。
# 事前検証がすべて通るまで既存cv2は置き換えない。
# 最後にビルド用 LD_LIBRARY_PATH を元へ戻す。
#
# このファイルは共通/固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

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
