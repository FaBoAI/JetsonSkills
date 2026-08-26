# ===== JetRacerハードウェアスタック (I2C / GPIO / OLED / PCA9685) =====
# Jetson.GPIO / smbus / ServoKit / SSD1306 / Fabo_PCA9685 と
# gpio・i2cグループおよびudevルール。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ===== JetRacer hardware stack (I2C / GPIO / OLED / PCA9685) =====
# smbus2はFaBo独自のPCA9685ドライバ(jetracer/pca9685.py、JP7.x向けの
# Blinka非依存実装)が使用する。smbus(C拡張)は01_find_pwm等の旧コード用。
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  --upgrade-strategy only-if-needed \
  "Jetson.GPIO>=2.1.6" \
  "smbus==1.1.post2" \
  "smbus2>=0.4,<1.0" \
  "adafruit-circuitpython-servokit>=1.3.16,<2" \
  "Adafruit-SSD1306==1.6.2"

# FaBo PCA9685 driver (Fabo_PCA9685) — 01_find_pwm等が使用。
FABO_PCA9685_DIR="$TMP/fabo-pca9685"
git clone --depth 1 "$FABO_PCA9685_GIT_URL" "$FABO_PCA9685_DIR"
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  --no-deps \
  --no-build-isolation \
  "$FABO_PCA9685_DIR"

# I2C / GPIOアクセス権。gpio/i2cグループとudevルールを整備する。
sudo groupadd -f gpio
sudo groupadd -f i2c
sudo usermod -aG i2c,gpio,video "$JETRACER_USER"
sudo tee /etc/udev/rules.d/99-jetracer-hw.rules >/dev/null <<'EOF'
SUBSYSTEM=="gpio", KERNEL=="gpiochip[0-9]*", GROUP="gpio", MODE="0660"
KERNEL=="i2c-[0-9]*", GROUP="i2c", MODE="0660"
EOF

# JetPack 7.2の標準ルール(99-tegra-devices.rules, nvidia-l4t-init)は/dev/nvmapを
# MODE 0440にするため、非rootのargusクライアントがNvBufSurface確保に失敗する
# (NvBufSurfaceFromFd Failed / dmabuf_fd -1)。後勝ちルールで0660へ上書きする。
sudo tee /etc/udev/rules.d/99-zz-nvmap-fix.rules >/dev/null <<'EOF'
KERNEL=="nvmap", OWNER="root", GROUP="video", MODE="0660"
EOF

sudo udevadm control --reload-rules
sudo udevadm trigger
if [[ -e /dev/nvmap ]]; then
  sudo chmod 0660 /dev/nvmap
fi
echo "NOTE: i2c/gpioグループ変更は再ログインまたは再起動後に反映されます。"

