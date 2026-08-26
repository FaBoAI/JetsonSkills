# ===== Jetson USB device-mode ネットワークの恒久修復 =====
# usb1をl4tbr0へ戻し、Jetson側USB Ethernetアドレスを設定する。
# USB Ethernet経由のSSHを一時切断する可能性があるため、
# 長時間処理がすべて完了した最後に連結する。
#
# このファイルは共通/固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ===== Jetson USB device-mode network permanent repair =====
# nv-l4t-usb-device-mode-runtime.serviceの起動後に、usb1をl4tbr0へ戻し、
# Jetson側のUSB Ethernetアドレスを192.168.55.1/24へ設定する。
# この処理はUSB Ethernet経由のSSH接続を一時的に切断する可能性があるため、
# 長時間のOpenCVビルド等がすべて完了した最後に実行する。
USB_NET_IFACE="${USB_NET_IFACE:-usb1}"
USB_NET_BRIDGE="${USB_NET_BRIDGE:-l4tbr0}"
USB_NET_ADDRESS="${USB_NET_ADDRESS:-192.168.55.1/24}"
USB_NET_FIX_SCRIPT="/usr/local/sbin/fix-l4t-usb1.sh"
USB_NET_RUNTIME_UNIT="nv-l4t-usb-device-mode-runtime.service"
USB_NET_MODE_UNIT="nv-l4t-usb-device-mode.service"
USB_NET_DROPIN_DIR="/etc/systemd/system/${USB_NET_RUNTIME_UNIT}.d"
USB_NET_DROPIN_FILE="${USB_NET_DROPIN_DIR}/10-usb1-fix.conf"

command -v ip >/dev/null 2>&1 || fail "ipコマンドがありません。iproute2を確認してください"
command -v bridge >/dev/null 2>&1 || fail "bridgeコマンドがありません。iproute2を確認してください"

for unit in "$USB_NET_MODE_UNIT" "$USB_NET_RUNTIME_UNIT"; do
  systemctl cat "$unit" >/dev/null 2>&1 \
    || fail "Jetson USB device-mode unitが見つかりません: $unit"
done

sudo tee "$USB_NET_FIX_SCRIPT" >/dev/null <<EOF
#!/bin/sh
set -u
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

USB_IFACE="${USB_NET_IFACE}"
USB_BRIDGE="${USB_NET_BRIDGE}"
USB_ADDRESS="${USB_NET_ADDRESS}"

for i in \$(seq 1 20); do
    if [ -e "/sys/class/net/\$USB_IFACE" ] &&
       [ -e "/sys/class/net/\$USB_BRIDGE" ]; then

        ip link set "\$USB_IFACE" nomaster 2>/dev/null || true
        ip address del "\$USB_ADDRESS" dev "\$USB_IFACE" 2>/dev/null || true
        ip link set "\$USB_IFACE" master "\$USB_BRIDGE"
        ip link set "\$USB_IFACE" up

        ip link set "\$USB_BRIDGE" up
        ip address replace "\$USB_ADDRESS" dev "\$USB_BRIDGE"

        MASTER_PATH="\$(readlink -f "/sys/class/net/\$USB_IFACE/master" 2>/dev/null || true)"
        MASTER_NAME="\${MASTER_PATH##*/}"
        if [ "\$MASTER_NAME" = "\$USB_BRIDGE" ] &&
           ip -4 -o address show dev "\$USB_BRIDGE" | grep -Fq "\$USB_ADDRESS"; then
            logger -t fix-l4t-usb1 "\$USB_IFACE attached to \$USB_BRIDGE with \$USB_ADDRESS"
            exit 0
        fi
    fi

    sleep 1
done

logger -t fix-l4t-usb1 "failed to configure \$USB_IFACE -> \$USB_BRIDGE (\$USB_ADDRESS)"
exit 1
EOF

sudo chmod 0755 "$USB_NET_FIX_SCRIPT"

sudo mkdir -p "$USB_NET_DROPIN_DIR"
sudo tee "$USB_NET_DROPIN_FILE" >/dev/null <<EOF
[Service]
ExecStartPost=${USB_NET_FIX_SCRIPT}
EOF

if [[ -n "${SSH_CONNECTION:-}" ]]; then
  read -r _ssh_client _ssh_client_port _ssh_server _ssh_server_port <<<"$SSH_CONNECTION"
  if [[ "${_ssh_server:-}" == "${USB_NET_ADDRESS%/*}" ]]; then
    echo "WARNING: 現在のSSH接続はUSB Ethernet (${_ssh_server}) 経由です。" >&2
    echo "USB device-mode serviceの再起動中に接続が一時切断される可能性があります。" >&2
  fi
fi

sudo systemctl daemon-reload
sudo systemctl restart "$USB_NET_MODE_UNIT"
sudo systemctl restart "$USB_NET_RUNTIME_UNIT"

# ExecStartPostが適用済みでも、現在のinterfaceへ即時・冪等に再適用する。
sudo "$USB_NET_FIX_SCRIPT"

USB_NET_MASTER="$(basename "$(readlink -f "/sys/class/net/${USB_NET_IFACE}/master" 2>/dev/null || true)")"
[[ "$USB_NET_MASTER" == "$USB_NET_BRIDGE" ]] \
  || fail "$USB_NET_IFACE が $USB_NET_BRIDGE に接続されていません: ${USB_NET_MASTER:-none}"
ip -4 -o address show dev "$USB_NET_BRIDGE" | grep -Fq "$USB_NET_ADDRESS" \
  || fail "$USB_NET_BRIDGE に $USB_NET_ADDRESS が設定されていません"

echo "========================================================================"
echo "Jetson USB device-mode network: OK"
echo "Interface: $USB_NET_IFACE"
echo "Bridge:    $USB_NET_BRIDGE"
echo "Address:   $USB_NET_ADDRESS"
echo "Drop-in:   $USB_NET_DROPIN_FILE"
echo "========================================================================"

# 最終確認（USBケーブル未接続時はcarrier=0でも設定自体は正常）。
ip -br link show "$USB_NET_IFACE"
bridge link show dev "$USB_NET_IFACE"
ip -br address show "$USB_NET_BRIDGE"
if [[ -r "/sys/class/net/${USB_NET_IFACE}/carrier" ]]; then
  printf '%s carrier: ' "$USB_NET_IFACE"
  cat "/sys/class/net/${USB_NET_IFACE}/carrier"
else
  echo "$USB_NET_IFACE carrier: unavailable"
fi
