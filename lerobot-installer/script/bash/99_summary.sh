# ===== LeRobot固有の完了サマリ =====
# 共通のepilogueに続けて連結する。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

echo "Conda:       $(conda --version)"
echo "Environment: $TARGET_ENV ($TARGET_PREFIX)"
echo "Python:      $TARGET_PYTHON_VERSION"
echo "LeRobot:     $(python -c 'import importlib.metadata as m; print(m.version("lerobot"))')"
echo "LeRobot src: $LEROBOT_SRC"
echo "PyTorch:     $(python -c 'import torch; print(torch.__version__)')"
echo "OpenCV:      $(python -c 'import importlib.metadata as m; print(m.version("opencv-python-headless"))')"
echo "USB network: ${USB_NET_ADDRESS} via USB gadget"
echo "========================================================================"
