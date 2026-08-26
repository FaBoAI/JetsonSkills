# ===== JupyterLab設定 + systemdサービス =====
# パスワードハッシュ / UI設定 / jupyterlab.service / ip_status.service。
# WITH_SERVICES=0で無効化。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ===== JupyterLab設定 + systemdサービス =====
if [[ "$WITH_SERVICES" == "1" ]]; then
  # パスワードハッシュを生成し、jupyter server設定へ書き込む。
  mkdir -p "$HOME/.jupyter"
  JUPYTER_CONFIG_JSON="$HOME/.jupyter/jupyter_server_config.json"
  JUPYTER_PASSWORD="$JUPYTER_PASSWORD" JUPYTER_CONFIG_JSON="$JUPYTER_CONFIG_JSON" python - <<'PY'
import json
import os
from pathlib import Path

from jupyter_server.auth import passwd

config_path = Path(os.environ["JUPYTER_CONFIG_JSON"])
config = {}
if config_path.is_file():
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        config = {}

hashed = passwd(os.environ["JUPYTER_PASSWORD"])
config.setdefault("IdentityProvider", {})["hashed_password"] = hashed
config["IdentityProvider"]["token"] = ""
config.setdefault("ServerApp", {})["token"] = ""

config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
print("Jupyter server config:", config_path)
PY

  # FaBo JP6スクリプト同等のUI設定: ダークテーマ + autosave無効。
  JLAB_SETTINGS_DIR="$TARGET_PREFIX/share/jupyter/lab/settings"
  mkdir -p "$JLAB_SETTINGS_DIR"
  cat > "$JLAB_SETTINGS_DIR/overrides.json" <<'EOF'
{
  "@jupyterlab/apputils-extension:themes": {
    "theme": "JupyterLab Dark"
  },
  "@jupyterlab/docmanager-extension:plugin": {
    "autosave": false
  }
}
EOF

  JUPYTER_SERVICE_ENV_BLINKA=""
  if [[ -n "$BLINKA_FORCE_LINE" ]]; then
    JUPYTER_SERVICE_ENV_BLINKA="Environment=BLINKA_FORCEBOARD=$JETSON_MODEL_NAME_VALUE"
  fi

  sudo tee /etc/systemd/system/jupyterlab.service >/dev/null <<EOF
[Unit]
Description=JupyterLab (FaBo JetRacer, conda env: $TARGET_ENV)
After=network.target

[Service]
Type=simple
User=$JETRACER_USER
Environment=JETSON_MODEL_NAME=$JETSON_MODEL_NAME_VALUE
$JUPYTER_SERVICE_ENV_BLINKA
Environment=PATH=$TARGET_PREFIX/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
WorkingDirectory=$JETRACER_NOTEBOOKS
ExecStart=$TARGET_PREFIX/bin/jupyter lab --ip=0.0.0.0 --port=$JUPYTER_PORT --no-browser --ServerApp.root_dir=$JETRACER_NOTEBOOKS
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

  sudo tee /etc/systemd/system/ip_status.service >/dev/null <<EOF
[Unit]
Description=JetRacer IP status on SSD1306 OLED
After=multi-user.target

[Service]
Type=simple
User=$JETRACER_USER
WorkingDirectory=$JETRACER_HOME
Environment=JETSON_MODEL_NAME=$JETSON_MODEL_NAME_VALUE
$JUPYTER_SERVICE_ENV_BLINKA
ExecStartPre=/bin/sleep 25
ExecStart=$TARGET_PREFIX/bin/python $IP_STATUS_WRAPPER $WIFI_STATS
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

  sudo systemctl daemon-reload
  sudo systemctl enable --now jupyterlab.service

  # JupyterLabの起動をHTTP応答で確認する。
  JUPYTER_UP=0
  for _ in $(seq 1 30); do
    if curl -sf -o /dev/null "http://127.0.0.1:$JUPYTER_PORT/api" ||
       curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$JUPYTER_PORT/" |
         grep -qE '^(200|302|303)$'; then
      JUPYTER_UP=1
      break
    fi
    sleep 2
  done
  if [[ "$JUPYTER_UP" -eq 1 ]]; then
    echo "jupyterlab.service: OK (port $JUPYTER_PORT)"
  else
    sudo systemctl status jupyterlab.service --no-pager >&2 || true
    fail "JupyterLabがport $JUPYTER_PORT で応答しません"
  fi

  # OLEDを検出済みの場合は起動成功を必須にする。未検出時は警告のみ。
  sudo systemctl enable --now ip_status.service || true
  sleep 8
  IP_STATUS_ACTIVE=0
  systemctl is-active --quiet ip_status.service && IP_STATUS_ACTIVE=1
  IP_STATUS_RESTARTS="$(systemctl show -p NRestarts --value ip_status.service 2>/dev/null || echo unknown)"
  if [[ "$IP_STATUS_ACTIVE" -eq 1 && "$IP_STATUS_RESTARTS" == "0" ]]; then
    echo "ip_status.service: OK (SSD1306 OLED, restarts=0)"
  elif [[ "$OLED_DETECTED" -eq 1 ]]; then
    sudo systemctl status ip_status.service --no-pager >&2 || true
    sudo journalctl -u ip_status.service -n 30 --no-pager >&2 || true
    fail "SSD1306(バス$OLED_BUS)を検出済みですが、ip_status.serviceが安定起動しません (active=$IP_STATUS_ACTIVE, restarts=$IP_STATUS_RESTARTS)"
  else
    echo "WARNING: ip_status.serviceが安定起動していません。OLED(SSD1306, 0x3c)の接続を確認してください。" >&2
    sudo systemctl status ip_status.service --no-pager >&2 || true
  fi
else
  echo "WITH_SERVICES=0: systemdサービス(jupyterlab / ip_status)の設定をスキップします。"
fi

