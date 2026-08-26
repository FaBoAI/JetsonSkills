# ===== PyTorch CUDA 13.0 の導入と検証 =====
# 既存のcu130環境が要件を満たせば再利用し、満たさなければ
# cu12系配布物を除去してから cu130 の torch/torchvision を導入する。
# Orin実機でGEMMと畳み込みを実行して検証する。
#
# このファイルは共通/固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ===== PyTorch CUDA 13.0 =====
# NOTE: ERRトラップは `set +e` でも発火するため、失敗を許容する検査は
# `if` の条件式として実行する（条件コンテキストはERRトラップ対象外）。
PYTORCH_REUSE_OK=0
if [[ "$REUSE_PYTORCH_CU130" == "1" ]]; then
  if python -P - <<'PY'
from importlib.metadata import PackageNotFoundError, distributions, version
import torch
import torchvision

if torch.__version__ != "2.10.0+cu130":
    raise SystemExit(1)
if torchvision.__version__ != "0.25.0+cu130":
    raise SystemExit(1)
if not (torch.version.cuda or "").startswith("13."):
    raise SystemExit(1)
if not torch.cuda.is_available():
    raise SystemExit(1)

cuda12 = {
    (dist.metadata.get("Name") or "").strip()
    for dist in distributions()
    if (dist.metadata.get("Name") or "").lower().endswith("-cu12")
}
if cuda12:
    raise SystemExit(1)

try:
    version("nvidia-cusparselt-cu13")
except PackageNotFoundError:
    raise SystemExit(1)

x = torch.randn((256, 256), device="cuda")
y = x @ x
torch.cuda.synchronize()
if not torch.isfinite(y).all():
    raise SystemExit(1)
PY
  then
    PYTORCH_REUSE_OK=1
    echo "既存のPyTorch 2.10.0+cu130環境を再利用します。"
  else
    echo "既存環境はPyTorch 2.10.0+cu130の要件を満たさないため、再インストールします。"
  fi
fi

if [[ "$PYTORCH_REUSE_OK" -ne 1 ]]; then
  # 以前のcu12 wheelが残るとCUDA 13ライブラリと混在し、pip checkや実行時の
  # 動的リンクで問題になるため、torch本体と*-cu12配布物を先に除去する。
  python -m pip uninstall -y \
    torch torchvision torchaudio triton cuda-bindings cuda-pathfinder \
    >/dev/null 2>&1 || true

  mapfile -t CUDA12_PIP_PACKAGES < <(
    python - <<'PY'
from importlib.metadata import distributions

names = {
    (dist.metadata.get("Name") or "").strip()
    for dist in distributions()
}
for name in sorted(name for name in names if name.lower().endswith("-cu12")):
    print(name)
PY
  )
  if (( ${#CUDA12_PIP_PACKAGES[@]} > 0 )); then
    echo "既存のCUDA 12系pip packageを削除します: ${CUDA12_PIP_PACKAGES[*]}"
    python -m pip uninstall -y "${CUDA12_PIP_PACKAGES[@]}"
  fi

  PYTORCH_CONSTRAINTS="$TMP/constraints-pytorch-cu130.txt"
  cat > "$PYTORCH_CONSTRAINTS" <<EOF_CONSTRAINTS
numpy>=2.0.0,<2.3.0
packaging>=24.2,<26.0
setuptools>=71.0.0,<81.0.0
EOF_CONSTRAINTS

  python -m pip install --upgrade \
    pip \
    "setuptools>=71.0.0,<81.0.0" \
    wheel \
    "packaging>=24.2,<26.0"

  python -m pip install \
    --upgrade \
    --force-reinstall \
    --only-binary=:all: \
    --constraint "$PYTORCH_CONSTRAINTS" \
    "torch==${TORCH_VERSION}" \
    "torchvision==${TORCHVISION_VERSION}" \
    --index-url "$PYTORCH_INDEX_URL"

  # PyTorch indexから入るnumpyが呼び出し元の上限を越えないよう、最後に固定する。
  python -m pip install --upgrade \
    "numpy>=2.0.0,<2.3.0" \
    "setuptools>=71.0.0,<81.0.0" \
    "packaging>=24.2,<26.0"
fi

python -P - <<'PY'
from importlib.metadata import PackageNotFoundError, distributions, version
import torch
import torchvision

print("PyTorch:", torch.__version__)
print("Torchvision:", torchvision.__version__)
print("CUDA build:", torch.version.cuda)
print("CUDA available:", torch.cuda.is_available())
print("CUDA arch list:", torch.cuda.get_arch_list())

if torch.__version__ != "2.10.0+cu130":
    raise RuntimeError(f"Unexpected PyTorch build: {torch.__version__}")
if torchvision.__version__ != "0.25.0+cu130":
    raise RuntimeError(f"Unexpected torchvision build: {torchvision.__version__}")
if not (torch.version.cuda or "").startswith("13."):
    raise RuntimeError(f"PyTorch is not a CUDA 13 build: {torch.version.cuda}")
if not torch.cuda.is_available():
    raise RuntimeError("PyTorch CUDAが利用できません")

cuda12 = sorted({
    (dist.metadata.get("Name") or "").strip()
    for dist in distributions()
    if (dist.metadata.get("Name") or "").lower().endswith("-cu12")
})
if cuda12:
    raise RuntimeError(f"CUDA 12系pip packageが残っています: {cuda12}")

try:
    print("cuSPARSELt CUDA 13:", version("nvidia-cusparselt-cu13"))
except PackageNotFoundError as exc:
    raise RuntimeError("nvidia-cusparselt-cu13が導入されていません") from exc

# CUDA availabilityだけでなく、Orin上でGEMMと畳み込みを実行する。
x = torch.randn((512, 512), device="cuda")
y = x @ x
conv = torch.nn.Conv2d(3, 16, 3, padding=1, device="cuda")
z = conv(torch.randn((1, 3, 64, 64), device="cuda"))
torch.cuda.synchronize()
if not torch.isfinite(y).all() or not torch.isfinite(z).all():
    raise RuntimeError("PyTorch CUDA演算でNaN/Infを検出しました")

print("GPU:", torch.cuda.get_device_name(0))
print("GPU capability:", torch.cuda.get_device_capability(0))
print("PyTorch CUDA 13 kernels: OK")
PY
