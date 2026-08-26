# ===== ResNet18 ImageNet学習済み重みのキャッシュ =====
# 初回ノートブック実行時のダウンロード待ちを避けるため事前取得する。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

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

