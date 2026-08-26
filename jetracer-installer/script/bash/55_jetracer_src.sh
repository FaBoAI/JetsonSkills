# ===== FaBo jetracer (jetpack7.2) の導入 =====
# FaBoPlatform/jetracer jetpack7.2ブランチのclone と editable install。
# 既存cloneはff更新のみでデータセットを保持する。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ===== FaBo jetracer (jetpack7.2) install =====
mkdir -p "$(dirname "$JETRACER_SRC")"
if [[ -d "$JETRACER_SRC/.git" ]]; then
  # 既存cloneはデータセット等を保持するため、reset --hard / clean は行わない。
  echo "既存のjetracer cloneを更新します: $JETRACER_SRC"
  git -C "$JETRACER_SRC" fetch origin "$JETRACER_GIT_BRANCH"
  if git -C "$JETRACER_SRC" diff --quiet 2>/dev/null \
     && git -C "$JETRACER_SRC" diff --cached --quiet 2>/dev/null; then
    git -C "$JETRACER_SRC" checkout "$JETRACER_GIT_BRANCH"
    git -C "$JETRACER_SRC" merge --ff-only "origin/$JETRACER_GIT_BRANCH" \
      || echo "WARNING: fast-forwardできないため、ローカルの状態を維持します。" >&2
  else
    # ローカル変更を壊さないため、ブランチ切替もmergeも行わない。
    CURRENT_BRANCH="$(git -C "$JETRACER_SRC" branch --show-current 2>/dev/null || echo unknown)"
    echo "WARNING: $JETRACER_SRC に未コミットの変更があるため、ブランチ切替をスキップします。" >&2
    echo "WARNING: 現在のブランチ($CURRENT_BRANCH)のまま継続します(要求: $JETRACER_GIT_BRANCH)。" >&2
  fi
else
  [[ ! -e "$JETRACER_SRC" ]] \
    || fail "jetracer source pathがgit repositoryではありません: $JETRACER_SRC"
  git clone --branch "$JETRACER_GIT_BRANCH" "$JETRACER_GIT_URL" "$JETRACER_SRC"
fi

# ip_status.service用のwifi_stats.py。FaBoリポジトリのファイルは改変しない方針のため、
# 常にshareディレクトリへコピーし、コピーに対して修正を当てて使う。
WIFI_STATS_SRC="$JETRACER_SRC/utils/wifi_stats.py"
WIFI_STATS="$JETRACER_SHARE_DIR/wifi_stats.py"
if [[ -f "$WIFI_STATS_SRC" ]]; then
  cp "$WIFI_STATS_SRC" "$WIFI_STATS"
else
  echo "utils/wifi_stats.py が現在のcheckoutに無いため、origin/$JETRACER_GIT_BRANCH から抽出します。"
  git -C "$JETRACER_SRC" show "origin/$JETRACER_GIT_BRANCH:utils/wifi_stats.py" \
    > "$WIFI_STATS" \
    || fail "origin/$JETRACER_GIT_BRANCH から utils/wifi_stats.py を取得できません"
fi
# find_ifaceがプレフィックスの優先順を無視するバグの修正: /sys/class/netの列挙順で
# usb0がl4tbr0より先に返ると、IPv4を持たないusb0が選ばれOLEDのUSB行がN/Aになる
# (JetsonのUSBガジェットIP 192.168.55.1はブリッジl4tbr0側に付く。2026-08-10実機確認)。
python - "$WIFI_STATS" <<'PY'
import sys
path = sys.argv[1]
src = open(path).read()
old = '''    for dev in os.listdir("/sys/class/net"):
        if any(dev.startswith(p) for p in prefixes):
            return dev
    return None'''
new = '''    devs = sorted(os.listdir("/sys/class/net"))
    for pfx in prefixes:
        for dev in devs:
            if dev.startswith(pfx):
                return dev
    return None'''
if new in src:
    print("find_iface: 既に修正済み")
elif old in src:
    open(path, "w").write(src.replace(old, new))
    print("find_iface: プレフィックス優先順を尊重するよう修正しました")
else:
    print("WARNING: find_ifaceの既知パターンが見つかりません(上流変更の可能性)。手動確認してください。", file=sys.stderr)
PY
echo "wifi_stats.py: $WIFI_STATS"

# JupyterLabの初期フォルダはFaBoJetRacerのnotebooks(jetpack7.2のハンズオン一式)にする。
JETRACER_NOTEBOOKS="$JETRACER_SRC/notebooks"
if [[ ! -d "$JETRACER_NOTEBOOKS" ]]; then
  echo "WARNING: $JETRACER_NOTEBOOKS がありません。JupyterLabのrootは $JETRACER_SRC にします。" >&2
  JETRACER_NOTEBOOKS="$JETRACER_SRC"
fi
echo "JupyterLab root: $JETRACER_NOTEBOOKS"

# setup.pyのinstall_requires(adafruit-circuitpython-servokit)は導入済みのため--no-deps。
python -m pip uninstall -y jetracer >/dev/null 2>&1 || true
python -m pip install \
  --editable "$JETRACER_SRC" \
  --no-deps \
  --no-build-isolation

JETRACER_EXPECTED_SRC="$JETRACER_SRC" python -P - <<'PY'
from pathlib import Path
import os
import jetracer
from jetracer.nvidia_racecar import NvidiaRacecar

source_root = Path(os.environ["JETRACER_EXPECTED_SRC"]).resolve()
module_path = Path(jetracer.__file__).resolve()
print("jetracer module:", module_path)
if source_root not in module_path.parents:
    raise RuntimeError(f"jetracerがgit cloneから読み込まれていません: {module_path}")
print("NvidiaRacecar import: OK (instantiation requires PCA9685 hardware)")
PY

