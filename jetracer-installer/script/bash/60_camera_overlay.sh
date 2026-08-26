# ===== CSIカメラ (IMX219) device-tree overlay =====
# JetPack 7.2ではjetson-io.pyが使えないため、FDTマージ方式で有効化する。
# 提供: CAMERA_REBOOT_REQUIRED
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ===== CSI camera (IMX219) device-tree overlay =====
# JetPack 7.2ではjetson-io.pyが「No DTB found」で動作しない（実機確認済み）。
# また、extlinux.confのOVERLAYS行はFDT行なしではUEFIランチャーに無視される。
# そこでfdtoverlayでベースDTB+カメラoverlayを事前マージし、FDT行で直接指定する
# （Orin Nano Super + JP7.2実機でこの方式によりIMX219が/dev/video0として認識）。
CAMERA_REBOOT_REQUIRED=0
if [[ "$WITH_CAMERA" == "1" ]]; then
  # I2Cクロックが既に希望値かどうかも「設定済み」判定に含める。
  I2C7_CLOCK_CURRENT=""
  if [[ -f "/proc/device-tree${I2C7_NODE}/clock-frequency" ]]; then
    I2C7_CLOCK_CURRENT="$(od -An -tu4 --endian=big "/proc/device-tree${I2C7_NODE}/clock-frequency" 2>/dev/null | tr -d ' ')"
  fi
  I2C7_CLOCK_OK=1
  if [[ "$I2C7_CLOCK" != "0" && -n "$I2C7_CLOCK_CURRENT" && "$I2C7_CLOCK_CURRENT" != "$I2C7_CLOCK" ]]; then
    I2C7_CLOCK_OK=0
  fi
  if compgen -G "/dev/video*" >/dev/null && lsmod | grep -q '^nv_imx219' && [[ "$I2C7_CLOCK_OK" -eq 1 ]]; then
    echo "CSI camera + I2C clock: already configured (/dev/video* present, i2c7=${I2C7_CLOCK_CURRENT:-unknown}Hz)"
  else
    EXTLINUX_CONF=/boot/extlinux/extlinux.conf
    CAMERA_DTBO="/boot/$CAMERA_OVERLAY_NAME"
    CAMERA_STAGE_OK=1

    if [[ ! -f "$EXTLINUX_CONF" ]]; then
      echo "WARNING: $EXTLINUX_CONF がないため、カメラoverlay設定をスキップします。" >&2
      CAMERA_STAGE_OK=0
    fi
    if [[ "$CAMERA_STAGE_OK" -eq 1 && ! -f "$CAMERA_DTBO" ]]; then
      echo "WARNING: カメラoverlayが見つかりません: $CAMERA_DTBO" >&2
      echo "利用可能なcamera overlay:" >&2
      ls /boot/*camera*.dtbo 2>/dev/null >&2 || true
      CAMERA_STAGE_OK=0
    fi
    command -v fdtoverlay >/dev/null 2>&1 || CAMERA_STAGE_OK=0
    command -v fdtget >/dev/null 2>&1 || CAMERA_STAGE_OK=0

    if [[ "$CAMERA_STAGE_OK" -eq 1 ]]; then
      # 実行中システムのcompatible第1要素と一致するベースDTBを一意に特定する。
      SYSTEM_COMPAT="$(tr '\0' '\n' < /proc/device-tree/compatible | head -n 1)"
      BASE_DTB=""
      BASE_DTB_MATCHES=0
      for dtb in /boot/tegra*.dtb; do
        [[ -f "$dtb" ]] || continue
        case "$(basename "$dtb")" in kernel_*) continue ;; esac
        DTB_COMPAT="$(fdtget "$dtb" / compatible 2>/dev/null | awk '{print $1}')"
        if [[ "$DTB_COMPAT" == "$SYSTEM_COMPAT" ]]; then
          BASE_DTB="$dtb"
          BASE_DTB_MATCHES=$((BASE_DTB_MATCHES + 1))
        fi
      done

      if [[ -z "$BASE_DTB" || "$BASE_DTB_MATCHES" -ne 1 ]]; then
        echo "WARNING: システムcompatible($SYSTEM_COMPAT)に一致するベースDTBを一意に特定できません(matches=$BASE_DTB_MATCHES)。" >&2
        echo "WARNING: ブート破損を避けるため、カメラoverlay設定をスキップします。" >&2
      else
        echo "Camera base DTB: $BASE_DTB (compatible: $SYSTEM_COMPAT)"
        MERGED_DTB="/boot/kernel_$(basename "${BASE_DTB%.dtb}")-jetracer-camera.dtb"
        MERGED_TMP="$TMP/merged-camera.dtb"

        fdtoverlay -i "$BASE_DTB" -o "$MERGED_TMP" "$CAMERA_DTBO"
        IMX_NODES="$(dtc -I dtb -O dts "$MERGED_TMP" 2>/dev/null | grep -c imx219 || true)"
        [[ "$IMX_NODES" -gt 0 ]] \
          || fail "マージ後DTBにimx219ノードがありません: $MERGED_TMP"
        echo "Merged DTB: imx219 nodes = $IMX_NODES"

        # 40ピンヘッダI2C(バス7)のクロックをJP6相当の100kHzへ変更する。
        # JP7.2既定の400kHzではSSD1306がACKを返しつつ表示不能になる(実機確認)。
        if [[ "$I2C7_CLOCK" != "0" ]]; then
          if fdtget "$MERGED_TMP" "$I2C7_NODE" clock-frequency >/dev/null 2>&1; then
            fdtput -t u "$MERGED_TMP" "$I2C7_NODE" clock-frequency "$I2C7_CLOCK"
            echo "I2C7 clock patched: $(fdtget "$MERGED_TMP" "$I2C7_NODE" clock-frequency) Hz ($I2C7_NODE)"
          else
            echo "WARNING: DTBに $I2C7_NODE が見つからないため、I2Cクロック変更をスキップします。" >&2
          fi
        fi

        # 既存のFDT行が当インストーラー由来でない場合は上書きしない。
        EXISTING_FDT="$(awk '/^LABEL primary/,/^$/ { if ($1 == "FDT") print $2 }' "$EXTLINUX_CONF" | head -n 1)"
        if [[ -n "$EXISTING_FDT" && "$EXISTING_FDT" != /boot/kernel_*-jetracer-camera.dtb ]]; then
          echo "WARNING: extlinux.confに独自のFDT設定があります: $EXISTING_FDT" >&2
          echo "WARNING: 上書きせずカメラ設定をスキップします。手動でoverlayを統合してください。" >&2
        else
          sudo cp "$MERGED_TMP" "$MERGED_DTB"
          sudo cp -a "$EXTLINUX_CONF" "$EXTLINUX_CONF.bak.jetracer.$(date +%Y%m%d%H%M%S)"
          if [[ -n "$EXISTING_FDT" ]]; then
            sudo sed -i "s|^\(\s*FDT\).*|\1 $MERGED_DTB|" "$EXTLINUX_CONF"
          else
            sudo sed -i "/^      INITRD \/boot\/initrd$/a\\      FDT $MERGED_DTB" "$EXTLINUX_CONF"
          fi
          grep -q "FDT $MERGED_DTB" "$EXTLINUX_CONF" \
            || fail "extlinux.confへのFDT行追加に失敗しました"
          CAMERA_REBOOT_REQUIRED=1
          echo "CSI camera overlay configured: $MERGED_DTB"
          echo "NOTE: カメラ有効化には再起動が必要です（このインストーラーは再起動しません）。"
        fi
      fi
    fi
  fi
else
  echo "WITH_CAMERA=0: CSIカメラoverlay設定をスキップします。"
fi

