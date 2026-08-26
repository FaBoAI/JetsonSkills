# ===== 実行時constraintsファイル =====
# 以降のプロジェクト固有pip installで共有するバージョン固定。
# 提供: RUNTIME_CONSTRAINTS
#
# このファイルは共通/固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

RUNTIME_CONSTRAINTS="$WHEEL_DIR/constraints-jetson-cu130.txt"
cat > "$RUNTIME_CONSTRAINTS" <<EOF_CONSTRAINTS
torch==${TORCH_VERSION}
torchvision==${TORCHVISION_VERSION}
numpy>=2.0.0,<2.3.0
opencv-python-headless==${PACKAGE_VERSION}
packaging>=24.2,<26.0
setuptools>=71.0.0,<81.0.0
EOF_CONSTRAINTS
