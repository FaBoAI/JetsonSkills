# ===== SSD1306 I2Cペーシングラッパー =====
# JetPack 7.2実機で検証済みのip_statusラッパーとWi-Fiステータス表示。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ----- SSD1306 I2Cペーシングラッパー (JetPack 7.2実機で検証済み) -----
# JetPack 7.2はヘッダI2C(バス7)を400kHzで駆動するため、SSD1306への
# フレームバッファ連続書き込み(17バイト×64回のバースト)が数回目で
# ETIMEDOUT/EREMOTEIO (Errno 110/121) になる。JP6は100kHzで問題が出ない。
# FaBoのwifi_stats.pyを改変せず、Adafruit_PureIOのブロック書き込みへ
# 1.5msのペーシングとリトライを注入するラッパー経由で実行する。
# (実測: ペーシング無し=8転送目で失敗 / 1.5msペーシング=320転送連続成功)
JETRACER_SHARE_DIR="$TARGET_PREFIX/share/jetracer"
IP_STATUS_WRAPPER="$JETRACER_SHARE_DIR/ip_status_paced.py"
mkdir -p "$JETRACER_SHARE_DIR"
cat > "$IP_STATUS_WRAPPER" <<'WRAPPER'
#!/usr/bin/env python3
# Run wifi_stats.py with JetPack 7.2 compatibility patches (verified on a
# real Orin Nano Super + JetFormer board):
# 1. Paced+retried SSD1306 I2C writes (block AND byte) — JP7.2 drives the
#    header I2C bus at 400kHz; unpaced bursts wedge the SSD1306
#    (Errno 110 then 121). ~1.5ms pacing is stable.
# 2. Max contrast after init — JetFormer Rev.BETA lacks the VCOMH capacitor
#    (design bug); readable only at high contrast. SSD1306_CONTRAST env.
# 3. Classic small bitmap font (Pillow >= 10.1 default font is too large).
# 4. Power-mode line (nvpmodel) as 4th display line. SSD1306_SHOW_POWER=0.
# 5. Periodic self-healing re-init — if the boot-time init raced an
#    unstable rail (or the panel wedged), frames keep ACKing but the panel
#    stays dark forever; re-running the init sequence every N frames
#    recovers it. SSD1306_REINIT_FRAMES (default 60, 0 to disable).
# 6. Throttled double-write updates — when the bus is shared with sensors,
#    ACKed-but-corrupted bytes appear on the panel. Writing each frame
#    SSD1306_WRITE_PASSES times (default 2) makes the second pass repair
#    the first pass corruption (p^2), and updating only every
#    SSD1306_UPDATE_S seconds (default 10) frees the bus for sensors.
#    Set SSD1306_UPDATE_S=0 for every-frame updates.
#
# Usage: python ip_status_paced.py /path/to/wifi_stats.py
import os
import runpy
import subprocess
import sys
import time

from Adafruit_PureIO import smbus
import Adafruit_SSD1306
from PIL import ImageDraw, ImageFont

_PACE_S = float(os.environ.get("SSD1306_I2C_PACE_S", "0.0015"))
_RETRIES = int(os.environ.get("SSD1306_I2C_RETRIES", "5"))
_CONTRAST = int(os.environ.get("SSD1306_CONTRAST", "255"))
_FONT_MODE = os.environ.get("SSD1306_FONT", "small")
_SHOW_POWER = os.environ.get("SSD1306_SHOW_POWER", "1") != "0"
_PWR_REFRESH_S = float(os.environ.get("SSD1306_PWR_REFRESH_S", "10"))
_REINIT_FRAMES = int(os.environ.get("SSD1306_REINIT_FRAMES", "60"))
_UPDATE_S = float(os.environ.get("SSD1306_UPDATE_S", "10"))
_WRITE_PASSES = max(1, int(os.environ.get("SSD1306_WRITE_PASSES", "2")))


def _paced(orig):
    def call(self, *args, **kwargs):
        last_error = None
        for _ in range(_RETRIES):
            try:
                result = orig(self, *args, **kwargs)
                time.sleep(_PACE_S)
                return result
            except OSError as exc:
                last_error = exc
                time.sleep(0.15)
        raise last_error
    return call


smbus.SMBus.write_i2c_block_data = _paced(smbus.SMBus.write_i2c_block_data)
smbus.SMBus.write_byte_data = _paced(smbus.SMBus.write_byte_data)

_orig_begin = Adafruit_SSD1306.SSD1306Base.begin


def _begin_bright(self, *args, **kwargs):
    # boot直後の電源過渡でチャージポンプが中途半端な状態に入ると、
    # 通常の再初期化(pump ONの再送)では回復しないことがある。
    # 一度表示OFF+ポンプOFFにしてから初期化し、ポンプをソフトスタートし直す。
    try:
        self.command(0xAE)
        self.command(0x8D)
        self.command(0x10)
        time.sleep(0.1)
    except Exception:
        pass
    result = _orig_begin(self, *args, **kwargs)
    try:
        # 0x2E=スクロール停止。化けたコマンドが偶然スクロール開始(0x2F等)に
        # 化けた場合の残留スクロール(表示スライド)を確実に解除する。
        self.command(0x2E)
        self.set_contrast(_CONTRAST)
    except Exception:
        pass
    return result


Adafruit_SSD1306.SSD1306Base.begin = _begin_bright

if _FONT_MODE == "small":
    # クラシックbitmapフォント(6x11セル)が最も鮮明。ただしインクはセル内で
    # +2pxから始まるため、全draw.textを2px上へシフトすると4行(8pxピッチ)が
    # 128x32にちょうど収まる(実機プレビューでbbox検証済み)。
    _orig_load_default = ImageFont.load_default

    def _small_default(*args, **kwargs):
        try:
            return ImageFont.load_default_imagefont()
        except Exception:
            try:
                return _orig_load_default(size=int(os.environ.get("SSD1306_FONT_SIZE", "8")))
            except TypeError:
                return _orig_load_default()

    ImageFont.load_default = _small_default

    _orig_draw_text = ImageDraw.ImageDraw.text

    def _text_shifted(self, xy, *args, **kwargs):
        try:
            x, y = xy
            xy = (x, y - 2)
        except Exception:
            pass
        return _orig_draw_text(self, xy, *args, **kwargs)

    ImageDraw.ImageDraw.text = _text_shifted

_pwr_cache = {"t": 0.0, "text": ""}


def _power_mode_text():
    now = time.monotonic()
    if now - _pwr_cache["t"] > _PWR_REFRESH_S or not _pwr_cache["t"]:
        _pwr_cache["t"] = now
        mode = ""
        try:
            out = subprocess.check_output(
                ["nvpmodel", "-q"], stderr=subprocess.DEVNULL, timeout=3
            ).decode(errors="replace")
            for line in out.splitlines():
                if "NV Power Mode" in line:
                    mode = line.split(":", 1)[1].strip()
                    break
        except Exception:
            mode = ""
        _pwr_cache["text"] = mode
    return _pwr_cache["text"]


_frame_counter = {"n": 0}
_orig_image = Adafruit_SSD1306.SSD1306Base.image


def _image_patched(self, image):
    # 定期フル再初期化: boot直後の初期化空振りやパネルのウェッジから自己回復する。
    if _REINIT_FRAMES > 0:
        n = _frame_counter["n"]
        _frame_counter["n"] = n + 1
        # boot直後は電源過渡で初期化に失敗しやすいため前倒しで複数回リトライし、
        # 以降は_REINIT_FRAMES間隔で自己修復する。
        if n in (5, 15, 30) or n % _REINIT_FRAMES == 0:
            try:
                _begin_bright(self)
                _last_panel_write["t"] = 0.0
            except Exception:
                pass
    if _SHOW_POWER:
        try:
            mode = _power_mode_text()
            if mode and image.size[1] >= 32:
                # wifi_stats.pyが毎フレーム全面クリアするため、ここでの消去は不要
                # (消去矩形はusb行の下端を削る副作用があった)。
                draw = ImageDraw.Draw(image)
                # "_"はbitmapフォントで最下行からはみ出すため"-"で表示する。
                mode_disp = mode.replace("_", "-")
                draw.text((0, 24), f"PWR:  {mode_disp}"[:21], font=ImageFont.load_default(), fill=255)
        except Exception:
            pass
    return _orig_image(self, image)


Adafruit_SSD1306.SSD1306Base.image = _image_patched

# 低頻度更新+多重書き込み: 化けたバイトを2回目の書き込みで上書き修復し、
# 更新間はバスをセンサーに明け渡す。
_last_panel_write = {"t": 0.0}
_orig_display = Adafruit_SSD1306.SSD1306Base.display


def _display_throttled(self, *args, **kwargs):
    now = time.monotonic()
    if _UPDATE_S > 0 and (now - _last_panel_write["t"]) < _UPDATE_S:
        return
    _last_panel_write["t"] = now
    try:
        self.command(0x2E)
    except Exception:
        pass
    # バス共有時はリトライを突破するバーストエラーが起こり得る。
    # パス単位で吸収し、全パス失敗時は次回を早める(サービスは落とさない)。
    ok = False
    for _ in range(_WRITE_PASSES):
        try:
            _orig_display(self, *args, **kwargs)
            ok = True
        except OSError:
            pass
    if not ok and _UPDATE_S > 0:
        _last_panel_write["t"] = now - _UPDATE_S + 2.0


Adafruit_SSD1306.SSD1306Base.display = _display_throttled

if len(sys.argv) < 2:
    raise SystemExit("usage: ip_status_paced.py <wifi_stats.py> [args...]")
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
WRAPPER
chmod 0755 "$IP_STATUS_WRAPPER"
echo "SSD1306 pacing wrapper: $IP_STATUS_WRAPPER"

