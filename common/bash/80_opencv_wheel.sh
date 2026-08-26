# ===== OpenCVカスタムWheelの取得 =====
# 既存の検証済みwheelがあれば再利用し、無ければ使い捨てビルド環境で
# CUDA+GStreamer対応 OpenCV 4.13 をビルドして検証する。
# WHEEL_DIRは両スキル共通なので、片方で構築済みならビルドはスキップされる。
# 提供: WHEEL / BUILD_PREFIX
#
# このファイルは共通/固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ----- 検証済みの既存custom OpenCV wheelがあれば再利用する -----
# 他のインストーラーと同一のWHEEL_DIR/命名規則を使うため、
# どちらかで構築済みならビルドはスキップされ再利用される。
if [[ "$REUSE_OPENCV_WHEEL" == "1" ]]; then
  mapfile -t EXISTING_OPENCV_WHEELS < <(
    find "$WHEEL_DIR" -maxdepth 1 -type f \
      -name 'opencv_python_headless-4.13.0.92+jp72cuda132-cp313-*-linux_aarch64.whl' \
      -print 2>/dev/null | sort
  )
  if [[ "${#EXISTING_OPENCV_WHEELS[@]}" -eq 1 ]]; then
    WHEEL="${EXISTING_OPENCV_WHEELS[0]}"
    echo "既存のCUDA/GStreamer対応OpenCV wheelを再利用します: $WHEEL"
  elif [[ "${#EXISTING_OPENCV_WHEELS[@]}" -gt 1 ]]; then
    printf 'WARNING: 複数の既存OpenCV wheelがあるため再ビルドします:\n%s\n' \
      "${EXISTING_OPENCV_WHEELS[*]}" >&2
  fi
fi

if [[ -z "$WHEEL" ]]; then
# ----- TMP配下に作る使い捨てのPython 3.13ビルド環境 -----
# TMPと一緒に削除されるため、opencv-build*という名前のenvは後に残らない。
rm -rf "$BUILD_ENV_PREFIX"
conda create -y -p "$BUILD_ENV_PREFIX" "python=3.13" pip
conda activate "$BUILD_ENV_PREFIX"
BUILD_PREFIX="$CONDA_PREFIX"

python -m pip install --upgrade pip
python -m pip install \
  "numpy==2.1.3" \
  "setuptools==69.5.1" \
  "wheel>=0.45" \
  "packaging>=24" \
  "scikit-build==0.19.1" \
  "cmake>=3.29,<4.0"

BUILD_PYTHON="$(command -v python)"
BUILD_PY_INCLUDE="$(python -c 'import sysconfig; print(sysconfig.get_path("include"))')"
BUILD_NUMPY_INCLUDE="$(python -c 'import numpy; print(numpy.get_include())')"
BUILD_SITE="$(python -c 'import site; print(site.getsitepackages()[0])')"
BUILD_PY_LIB="$(python - <<'PY'
from pathlib import Path
import sysconfig
libdir = sysconfig.get_config_var("LIBDIR")
name = sysconfig.get_config_var("LDLIBRARY")
if libdir and name and (Path(libdir) / name).is_file():
    print(Path(libdir) / name)
PY
)"

# ----- ソースの新規checkout -----
rm -rf "$WORK_ROOT" "$WHEEL_DIR"
mkdir -p "$WORK_ROOT" "$WHEEL_DIR"
git clone --recursive --depth 1 --branch "$OPENCV_PY_TAG" \
  https://github.com/opencv/opencv-python.git "$REPO"
cd "$REPO"

# OpenCV 4.13.0はCUDA 13.2より前のリリースのため、後にupstreamへ取り込まれた修正を適用する。
OPENCV_FIX_SHA="4b031345f0c49b183d5e2b849188572984d44e10"
CONTRIB_FIX_SHA="f2854f4f5e7b67d4e073ea002ae0174d437e2962"
curl -fL --retry 4 --retry-delay 2 \
  "https://github.com/opencv/opencv/commit/${OPENCV_FIX_SHA}.patch" \
  -o "$WORK_ROOT/opencv-cuda132.patch"
curl -fL --retry 4 --retry-delay 2 \
  "https://github.com/opencv/opencv_contrib/commit/${CONTRIB_FIX_SHA}.patch" \
  -o "$WORK_ROOT/opencv-contrib-cuda132.patch"

git -C opencv apply --check "$WORK_ROOT/opencv-cuda132.patch"
git -C opencv apply "$WORK_ROOT/opencv-cuda132.patch"
git -C opencv_contrib apply --check "$WORK_ROOT/opencv-contrib-cuda132.patch"
git -C opencv_contrib apply "$WORK_ROOT/opencv-contrib-cuda132.patch"

grep -q '_CCCL_BEGIN_NAMESPACE_CUDA_STD' \
  opencv_contrib/modules/cudev/include/opencv2/cudev/ptr2d/zip.hpp \
  || fail "CUDA 13.2用cudev patchが適用されていません"

# CPython 3.13専用の拡張としてビルドする。upstreamのwrapperは既定でabi3を使う設定になっている。
python - <<'PY'
from pathlib import Path
p = Path("setup.py")
s = p.read_text(encoding="utf-8")
old = '"-DPYTHON3_LIMITED_API=ON",'
new = '"-DPYTHON3_LIMITED_API=OFF",'
if s.count(old) != 1:
    raise SystemExit("setup.pyのPYTHON3_LIMITED_API設定を一意に特定できません")
p.write_text(s.replace(old, new), encoding="utf-8")
PY

# custom packageを区別できるよう、PEP 440のlocal versionを付与する。
cat > cv2/version.py <<PYVER
opencv_version = "${PACKAGE_VERSION}"
contrib = True
headless = True
rolling = False
ci_build = False
PYVER

# setup.pyがpatch済みsubmoduleをリセットしたりversion.pyを再生成したりしないようにする。
rm -rf .git
rm -f opencv/.git opencv_contrib/.git

export CUDA_HOME
export CUDACXX="$NVCC"
export CC=/usr/bin/gcc
export CXX=/usr/bin/g++
export PATH="$CUDA_HOME/bin:$PATH"
export LD_LIBRARY_PATH="$CUDA_TARGET/lib:$CUDA_HOME/lib64:${LD_LIBRARY_PATH:-}"
export PKG_CONFIG=/usr/bin/pkg-config
export PKG_CONFIG_EXECUTABLE=/usr/bin/pkg-config
export PKG_CONFIG_PATH="/usr/lib/aarch64-linux-gnu/pkgconfig:/usr/lib/pkgconfig:/usr/share/pkgconfig"
export PKG_CONFIG_LIBDIR="$PKG_CONFIG_PATH"
export CMAKE_GENERATOR=Ninja
export CMAKE_BUILD_PARALLEL_LEVEL="$JOBS"
export ENABLE_CONTRIB=1
export ENABLE_HEADLESS=1
export ENABLE_JAVA=0
export OPENCV_PYTHON_PACKAGE_NAME=opencv-python-headless
export OPENCV_PYTHON_SKIP_GIT_COMMANDS=1
export VERBOSE=1

# CUDA DNN/cuDNNはここでは意図的に無効化している。cv2.cuda自体はcuDNNを必要としない。
BUILD_LIST="core,imgproc,imgcodecs,videoio,highgui,video,calib3d,features2d,flann,ml,objdetect,photo,dnn,python3,cudev,cudaarithm,cudafilters,cudaimgproc,cudawarping"
CMAKE_OPTIONS=(
  -DCMAKE_BUILD_TYPE=Release
  -DCMAKE_C_COMPILER=/usr/bin/gcc
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
  "-DCMAKE_CUDA_COMPILER=$NVCC"
  -DCMAKE_CUDA_HOST_COMPILER=/usr/bin/g++
  -DCUDA_HOST_COMPILER=/usr/bin/g++
  "-DCUDA_TOOLKIT_ROOT_DIR=$CUDA_HOME"
  "-DCUDAToolkit_ROOT=$CUDA_HOME"
  "-DCUDA_TOOLKIT_TARGET_DIR=$CUDA_TARGET"
  -DCMAKE_CUDA_ARCHITECTURES=87
  -DCUDA_ARCH_BIN=8.7
  -DCUDA_ARCH_PTX=
  -DOPENCV_CMAKE_CUDA_DEBUG=ON
  -DWITH_CUDA=ON
  -DWITH_CUBLAS=ON
  -DWITH_CUFFT=ON
  -DWITH_NPP=ON
  -DWITH_CUDNN=OFF
  -DOPENCV_DNN_CUDA=OFF
  -DWITH_GSTREAMER=ON
  -DWITH_FFMPEG=ON
  -DWITH_V4L=ON
  -DWITH_LIBV4L=ON
  -DWITH_TBB=ON
  -DWITH_EIGEN=ON
  -DWITH_LAPACK=ON
  -DWITH_OPENGL=OFF
  -DWITH_QT=OFF
  -DWITH_GTK=OFF
  -DWITH_NVCUVID=OFF
  -DWITH_NVCUVENC=OFF
  -DBUILD_opencv_cudacodec=OFF
  -DBUILD_opencv_world=OFF
  -DBUILD_opencv_python3=ON
  -DBUILD_opencv_python2=OFF
  -DPYTHON3_LIMITED_API=OFF
  "-DPYTHON3_EXECUTABLE=$BUILD_PYTHON"
  "-DPYTHON_DEFAULT_EXECUTABLE=$BUILD_PYTHON"
  "-DPYTHON3_INCLUDE_DIR=$BUILD_PY_INCLUDE"
  "-DPYTHON3_NUMPY_INCLUDE_DIRS=$BUILD_NUMPY_INCLUDE"
  "-DPYTHON3_PACKAGES_PATH=$BUILD_SITE"
  -DBUILD_TESTS=OFF
  -DBUILD_PERF_TESTS=OFF
  -DBUILD_EXAMPLES=OFF
  -DBUILD_DOCS=OFF
  -DBUILD_JAVA=OFF
  -DBUILD_opencv_java=OFF
  -DOPENCV_ENABLE_NONFREE=OFF
  "-DBUILD_LIST=$BUILD_LIST"
  "-DOPENCV_EXTRA_MODULES_PATH=$REPO/opencv_contrib/modules"
)
if [[ -n "$BUILD_PY_LIB" ]]; then
  CMAKE_OPTIONS+=("-DPYTHON3_LIBRARY=$BUILD_PY_LIB")
fi
printf -v CMAKE_ARGS '%q ' "${CMAKE_OPTIONS[@]}"
export CMAKE_ARGS

echo "========================================================================"
echo "Custom OpenCV build"
echo "Package version: $PACKAGE_VERSION"
echo "Build Python:    $BUILD_PYTHON"
echo "CUDA compiler:   $NVCC"
echo "CUDA target:     $CUDA_TARGET"
echo "Parallel jobs:   $JOBS"
echo "========================================================================"
printf '%s\n' "${CMAKE_OPTIONS[@]}" | tee "$WHEEL_DIR/cmake-options.txt"

rm -rf _skbuild dist build
# pipefail有効のため、if条件のpipeline全体でpipの終了コードを検査できる
# （ERRトラップは条件コンテキストでは発火しない）。
if python -m pip wheel . \
  --verbose --no-deps --no-cache-dir --no-build-isolation \
  --wheel-dir "$WHEEL_DIR" 2>&1 | tee "$BUILD_LOG"; then
  BUILD_RC=0
else
  BUILD_RC=$?
fi
[[ "$BUILD_RC" -eq 0 ]] || fail "OpenCV wheel build failed。ログ: $BUILD_LOG"

CUDA_SUMMARY="$(grep -E 'NVIDIA CUDA:[[:space:]]+' "$BUILD_LOG" | tail -n 1 || true)"
GST_SUMMARY="$(grep -E 'GStreamer:[[:space:]]+' "$BUILD_LOG" | tail -n 1 || true)"
FFMPEG_SUMMARY="$(grep -E 'FFMPEG:[[:space:]]+' "$BUILD_LOG" | tail -n 1 || true)"
echo "${CUDA_SUMMARY:-NVIDIA CUDA summary: not found}"
echo "${GST_SUMMARY:-GStreamer summary: not found}"
echo "${FFMPEG_SUMMARY:-FFMPEG summary: not found}"
[[ "$CUDA_SUMMARY" == *YES* ]] || fail "CMake summaryでNVIDIA CUDAがYESではありません"
[[ "$GST_SUMMARY" == *YES* ]] || fail "CMake summaryでGStreamerがYESではありません"
[[ "$FFMPEG_SUMMARY" == *YES* ]] || fail "CMake summaryでFFMPEGがYESではありません"

mapfile -t CACHES < <(find "$REPO/_skbuild" -type f -name CMakeCache.txt -print)
[[ "${#CACHES[@]}" -ge 1 ]] || fail "CMakeCache.txtが見つかりません"
CACHE="${CACHES[0]}"
grep -q '^WITH_CUDA:BOOL=ON$' "$CACHE" || fail "CMakeCache: WITH_CUDA != ON"
grep -q '^WITH_GSTREAMER:BOOL=ON$' "$CACHE" || fail "CMakeCache: WITH_GSTREAMER != ON"

mapfile -t WHEELS < <(find "$WHEEL_DIR" -maxdepth 1 -type f \
  -name 'opencv_python_headless-*.whl' -print | sort)
[[ "${#WHEELS[@]}" -eq 1 ]] || {
  printf 'Found wheels:\n%s\n' "${WHEELS[*]:-none}" >&2
  fail "custom wheelを一意に特定できません"
}
WHEEL="${WHEELS[0]}"
[[ "$(basename "$WHEEL")" == *jp72cuda132* ]] \
  || fail "custom versionを含まないwheelです: $WHEEL"

python - "$WHEEL" "$PACKAGE_VERSION" <<'PY'
from pathlib import Path
import sys, zipfile
wheel = Path(sys.argv[1])
expected = sys.argv[2]
with zipfile.ZipFile(wheel) as zf:
    metadata_names = [n for n in zf.namelist() if n.endswith('.dist-info/METADATA')]
    if len(metadata_names) != 1:
        raise SystemExit(f"METADATAを一意に特定できません: {metadata_names}")
    metadata = zf.read(metadata_names[0]).decode('utf-8', 'replace')
    if f"Name: opencv-python-headless\n" not in metadata:
        raise SystemExit("package nameがopencv-python-headlessではありません")
    if f"Version: {expected}\n" not in metadata:
        raise SystemExit(f"custom version {expected} がMETADATAにありません")
print("Wheel metadata: OK")
PY
sha256sum "$WHEEL" | tee "$WHEEL.sha256"
else
  [[ "$(basename "$WHEEL")" == *jp72cuda132* ]] \
    || fail "既存wheelにcustom versionがありません: $WHEEL"
  sha256sum "$WHEEL" | tee "$WHEEL.sha256"
fi
