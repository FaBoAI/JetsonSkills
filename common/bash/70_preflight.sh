# ===== OpenCVビルド前の最終確認 =====
# GStreamer疎通 (nvarguscamerasrcは情報表示のみ) / ツールチェーン版数 /
# SM 8.7ネイティブCUDAカーネルのコンパイル・実行。
#
# このファイルは共通/固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ----- GStreamer 事前確認 -----

/usr/bin/pkg-config --exists gstreamer-1.0 gstreamer-app-1.0 gstreamer-video-1.0 \
  || fail "GStreamer開発パッケージをpkg-configで検出できません"
gst-inspect-1.0 videotestsrc >/dev/null
gst-inspect-1.0 appsink >/dev/null
gst-launch-1.0 -q videotestsrc num-buffers=2 ! videoconvert ! fakesink

# CSIカメラ(nvarguscamerasrc)はJetPackのカメラスタック依存のため警告のみ。
# USBカメラ(v4l2src)はどちらでも動作する。
if gst-inspect-1.0 nvarguscamerasrc >/dev/null 2>&1; then
  echo "nvarguscamerasrc: OK (CSI camera pipeline available)"
else
  echo "WARNING: nvarguscamerasrcが見つかりません。CSIカメラ(IMX219)は使用できない可能性があります。" >&2
  echo "WARNING: nvidia-l4t-gstreamer導入状況とカメラスタックを確認してください。USBカメラは影響ありません。" >&2
fi

echo "CUDA_HOME: $CUDA_HOME"
"$NVCC" --version
/usr/bin/gcc --version | head -n 1
/usr/bin/pkg-config --modversion gstreamer-1.0

# OpenCVビルド前に、SM 8.7向けネイティブCUDAカーネルを1つコンパイル・実行して確認する。
CUDA_TEST_DIR="$(mktemp -d)"
cat > "$CUDA_TEST_DIR/test.cu" <<'CU'
#include <cuda_runtime.h>
#include <cstdio>
__global__ void add_one(int* x) { *x += 1; }
int main() {
    int h = 41;
    int* d = nullptr;
    if (cudaMalloc(&d, sizeof(int)) != cudaSuccess) return 2;
    if (cudaMemcpy(d, &h, sizeof(int), cudaMemcpyHostToDevice) != cudaSuccess) return 3;
    add_one<<<1,1>>>(d);
    if (cudaDeviceSynchronize() != cudaSuccess) return 4;
    if (cudaMemcpy(&h, d, sizeof(int), cudaMemcpyDeviceToHost) != cudaSuccess) return 5;
    cudaFree(d);
    std::printf("CUDA SM87 preflight result: %d\n", h);
    return h == 42 ? 0 : 6;
}
CU
"$NVCC" -ccbin /usr/bin/g++ -arch=sm_87 \
  "$CUDA_TEST_DIR/test.cu" -o "$CUDA_TEST_DIR/test"
"$CUDA_TEST_DIR/test"
rm -rf "$CUDA_TEST_DIR"
CUDA_TEST_DIR=""
