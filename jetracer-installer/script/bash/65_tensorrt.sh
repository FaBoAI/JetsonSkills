# ===== TensorRT + torch2trt =====
# 03_optimize_model / 16_convert ノートブック用。WITH_TENSORRT=0で無効化。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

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

