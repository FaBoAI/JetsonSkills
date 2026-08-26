# ===== JetPack 7.2 CSIカメラ安定化 =====
# nvmap udev 0660 / RTCPUランタイムサスペンド無効化 /
# jetracer-camera-revive・diag スクリプトと sudoers。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ----- JetPack 7.2 CSI camera stability fixes -----
# カメラRTCPU(RCE)がランタイムサスペンドすると、argusセッション終了後の
# センサ電源再投入が失敗し(IMX219がI2C NACK・SOF出力なし)、以後は再起動まで
# カメラが復活しない。power/control=on固定でサスペンドを禁止する。
RTCPU_PM_CONTROL=""
for rtcpu_candidate in \
  /sys/devices/platform/*rtcpu/power/control \
  /sys/devices/platform/bus@0/*rtcpu/power/control; do
  if [[ -f "$rtcpu_candidate" ]]; then
    RTCPU_PM_CONTROL="$rtcpu_candidate"
    break
  fi
done
if [[ -n "$RTCPU_PM_CONTROL" ]]; then
  echo on | sudo tee "$RTCPU_PM_CONTROL" >/dev/null
  sudo tee /etc/tmpfiles.d/rtcpu-no-suspend.conf >/dev/null <<EOF
w $RTCPU_PM_CONTROL - - - - on
EOF
  echo "Camera RTCPU runtime suspend: disabled ($RTCPU_PM_CONTROL = on)"
else
  echo "WARNING: rtcpu power controlが見つかりません。2回目以降のカメラオープンが失敗する場合があります。" >&2
fi

# 復旧スクリプト: センサが電源断のまま固まった場合にドライバ再バインドで
# プローブ時の電源シーケンスを再実行し、argusデーモンも再起動する。
sudo tee /usr/local/bin/jetracer-camera-revive >/dev/null <<'EOF'
#!/bin/bash
# JetRacer JP7.2: IMX219の電源再投入(ドライバ再バインド)+ nvargus-daemon再起動
set -u
SENSOR_DEV="9-0010"
if [[ -e "/sys/bus/i2c/devices/$SENSOR_DEV" && -d /sys/bus/i2c/drivers/imx219 ]]; then
  echo "$SENSOR_DEV" > /sys/bus/i2c/drivers/imx219/unbind 2>/dev/null || true
  sleep 0.5
  echo "$SENSOR_DEV" > /sys/bus/i2c/drivers/imx219/bind 2>/dev/null || true
fi
systemctl restart nvargus-daemon
EOF
sudo chmod 755 /usr/local/bin/jetracer-camera-revive

# 診断スクリプト: カメラ関連のクロック/GPIO/レギュレータ状態を読み取り専用でダンプ。
sudo tee /usr/local/bin/jetracer-camera-diag >/dev/null <<'EOF'
#!/bin/bash
# JetRacer JP7.2: カメラ関連のクロック/GPIO状態ダンプ(読み取りのみ)
echo "=== clk (extperiph/cam) ==="
grep -iE "extperiph|cam" /sys/kernel/debug/clk/clk_summary 2>/dev/null
echo "=== gpio (cam) ==="
grep -iE "cam" /sys/kernel/debug/gpio 2>/dev/null
echo "=== regulator summary (cam lines) ==="
grep -iE "cam|avdd|dvdd|iovdd" /sys/kernel/debug/regulator/regulator_summary 2>/dev/null
EOF
sudo chmod 755 /usr/local/bin/jetracer-camera-diag

# 上記2スクリプトのみパスワード無しで実行可能にする(構文検証後に配置)。
CAMERA_SUDOERS_TMP="$TMP/jetracer-camera-sudoers"
cat > "$CAMERA_SUDOERS_TMP" <<EOF
$JETRACER_USER ALL=(root) NOPASSWD: /usr/local/bin/jetracer-camera-revive
$JETRACER_USER ALL=(root) NOPASSWD: /usr/local/bin/jetracer-camera-diag
EOF
sudo visudo -c -f "$CAMERA_SUDOERS_TMP"
sudo install -m 440 -o root -g root "$CAMERA_SUDOERS_TMP" /etc/sudoers.d/jetracer-camera
echo "Camera recovery helpers: jetracer-camera-revive / jetracer-camera-diag (sudo, NOPASSWD)"

# Jetson.GPIO/BlinkaのJetsonモデル判定。
# まず素の状態で判定し、失敗した場合のみBLINKA_FORCEBOARDを永続化する。
export JETSON_MODEL_NAME="$JETSON_MODEL_NAME_VALUE"
BLINKA_FORCE_LINE=""
BOARD_DETECT_RC=0
python -P -c 'import board; print("board:", board.board_id)' || BOARD_DETECT_RC=$?
if [[ "$BOARD_DETECT_RC" -ne 0 ]]; then
  echo "Blinkaのboard自動判定に失敗したため、BLINKA_FORCEBOARD=$JETSON_MODEL_NAME_VALUE を設定します。"
  export BLINKA_FORCEBOARD="$JETSON_MODEL_NAME_VALUE"
  python -P -c 'import board; print("board (forced):", board.board_id)' \
    || fail "BLINKA_FORCEBOARD=$JETSON_MODEL_NAME_VALUE でもboardを判定できません"
  BLINKA_FORCE_LINE="export BLINKA_FORCEBOARD=\"$JETSON_MODEL_NAME_VALUE\""
fi

# JetRacer用ハードウェア環境変数の管理ブロック。
BASHRC_HW_BEGIN='# >>> jetracer hardware env >>>'
BASHRC_HW_END='# <<< jetracer hardware env <<<'
BASHRC_HW_TMP="$(mktemp)"
awk -v begin="$BASHRC_HW_BEGIN" -v end="$BASHRC_HW_END" '
  $0 == begin { skip = 1; next }
  $0 == end   { skip = 0; next }
  skip        { next }
  { print }
' "$HOME/.bashrc" > "$BASHRC_HW_TMP"
cat "$BASHRC_HW_TMP" > "$HOME/.bashrc"
rm -f "$BASHRC_HW_TMP"
{
  echo "$BASHRC_HW_BEGIN"
  echo "export JETSON_MODEL_NAME=\"$JETSON_MODEL_NAME_VALUE\""
  if [[ -n "$BLINKA_FORCE_LINE" ]]; then
    echo "$BLINKA_FORCE_LINE"
  fi
  echo "$BASHRC_HW_END"
} >> "$HOME/.bashrc"

python -P - <<'PY'
from importlib.metadata import version
import Jetson.GPIO as GPIO
import smbus
import adafruit_servokit
import Adafruit_SSD1306
import Fabo_PCA9685

print("Jetson.GPIO:", version("Jetson.GPIO"))
print("smbus import: OK")
print("adafruit-circuitpython-servokit:", version("adafruit-circuitpython-servokit"))
print("Adafruit-SSD1306:", version("Adafruit-SSD1306"))
print("Fabo_PCA9685 import: OK")
PY

# I2Cバス上のPCA9685(0x40)とSSD1306(0x3c)を走査する（未接続でも失敗にしない）。
# SSD1306を検出した場合は、後段でip_status.serviceの起動成功を必須条件にする。
OLED_DETECTED=0
OLED_BUS=""
if compgen -G "/dev/i2c-*" >/dev/null; then
  ls -l /dev/i2c-*
  for dev in /dev/i2c-*; do
    bus="${dev#/dev/i2c-}"
    FOUND="$(sudo i2cdetect -y -r "$bus" 2>/dev/null | awk '
      NR > 1 {
        for (i = 2; i <= NF; i++) {
          if ($i == "40") print "PCA9685@0x40"
          if ($i == "3c") print "SSD1306@0x3c"
        }
      }' | sort -u | paste -sd, - || true)"
    if [[ -n "$FOUND" ]]; then
      echo "I2C bus $bus: $FOUND"
      if [[ "$FOUND" == *SSD1306* && -z "$OLED_BUS" ]]; then
        OLED_DETECTED=1
        OLED_BUS="$bus"
      fi
    fi
  done
else
  echo "WARNING: /dev/i2c-* が見つかりません。I2C有効化状況を確認してください。" >&2
fi
if [[ "$OLED_DETECTED" -eq 1 ]]; then
  echo "SSD1306 OLED: detected on I2C bus $OLED_BUS"
else
  echo "SSD1306 OLED: not detected (ip_status.serviceは警告のみで継続します)"
fi

