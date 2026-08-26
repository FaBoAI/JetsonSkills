# ===== JetRacer固有の完了サマリ =====
# 共通のepilogueに続けて連結する。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

echo "Conda:        $(conda --version)"
echo "Environment:  $TARGET_ENV ($TARGET_PREFIX)"
echo "Python:       $TARGET_PYTHON_VERSION"
echo "JetRacer src: $JETRACER_SRC (branch: $(git -C "$JETRACER_SRC" branch --show-current 2>/dev/null || echo "$JETRACER_GIT_BRANCH"))"
echo "PyTorch:      $(python -c 'import torch; print(torch.__version__)')"
echo "OpenCV:       $(python -c 'import importlib.metadata as m; print(m.version("opencv-python-headless"))')"
if [[ "$WITH_TENSORRT" == "1" ]]; then
  echo "TensorRT:     $(python -c 'import tensorrt; print(tensorrt.__version__)' 2>/dev/null || echo unknown)"
  echo "torch2trt:    installed"
else
  echo "TensorRT:     skipped (--no-tensorrt)"
fi
if [[ "$WITH_SERVICES" == "1" ]]; then
  echo "JupyterLab:   http://<jetson-ip>:$JUPYTER_PORT/ (password: $JUPYTER_PASSWORD)"
  echo "Services:     jupyterlab.service / ip_status.service"
fi
echo "USB network:  ${USB_NET_ADDRESS} via USB gadget"
if [[ "$WITH_CAMERA" == "1" ]]; then
  if [[ "$CAMERA_REBOOT_REQUIRED" -eq 1 ]]; then
    echo "CSI camera:   configured (FDT merged DTB) — 再起動後に /dev/video0 が出現します"
  elif compgen -G "/dev/video*" >/dev/null; then
    echo "CSI camera:   OK ($(ls /dev/video* 2>/dev/null | tr '\n' ' '))"
  else
    echo "CSI camera:   NOT configured (上記WARNINGを確認してください)"
  fi
  echo "Camera fixes: nvmap udev 0660 / rtcpu no-suspend / jetracer-camera-revive"
fi
echo "------------------------------------------------------------------------"
if [[ "$CAMERA_REBOOT_REQUIRED" -eq 1 ]]; then
  echo "NOTE: IMX219を有効化するため再起動してください: sudo reboot"
fi
echo "NOTE: JetPack 7.2ではjetson-io.pyは動作しません(No DTB found)。カメラ設定は"
echo "      本インストーラーのFDTマージ方式を使用します(--camera-overlayで変更可)。"
echo "NOTE: i2c/gpioグループ変更は再ログイン後に有効になります。"
echo "========================================================================"
