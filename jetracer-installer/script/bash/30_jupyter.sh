# ===== JetRacer Jupyterスタック =====
# JupyterLab 4 / ipywidgets 8 / jetcam / jupyter_clickable_image_widget。
# widgetビルド時はスワップ不足に備えて TEMP_SWAPFILE を確保する。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ===== JetRacer Jupyter stack =====
# JetPack 6.x向けFaBoスクリプトのjupyterlab 3.2.9はPython 3.13非対応のため、
# JupyterLab 4 + ipywidgets 8 (jupyter_clickable_image_widget dev-ipywidgets8対応) へ更新する。
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  --upgrade-strategy only-if-needed \
  "traitlets>=5.14,<6" \
  "Pillow>=10.0.0,<13.0.0" \
  "tqdm>=4.66.0,<5.0.0" \
  "matplotlib>=3.8,<4" \
  "jupyterlab>=4.2,<5" \
  "jupyter-server>=2.14,<3" \
  "ipywidgets>=8.1,<9" \
  "jupyter-packaging>=0.12,<0.13"

# jetcam: CSI/USBカメラをtraitlets+OpenCV(GStreamer)で扱う。依存は既に導入済み。
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  --no-deps \
  "git+${JETCAM_GIT_URL}"

# jupyter_clickable_image_widget: 02_interactive_regression / 13_annotation が使用。
# pipはPythonパッケージ+旧nbextensionのみを同梱するため、JupyterLab 4用の
# federated labextensionを追加でビルドして配置する。JP7.2実機で検証済みの注意点:
# - npmは--ignore-scripts必須: prepublishフックがyarn+旧webpackを要求し、
#   スワップ0のJP7.2既定構成では実行中にOOMで本体ごとハングする
# - "@jupyter-widgets/controls" はフォークのpackage.json依存の記載漏れ
# - 同梱指定の@jupyterlab/builder@^3はlicense-webpack-pluginがNode 24と
#   非互換のため、@jupyterlab/builder@^4へ差し替えてビルドする
python -m pip install \
  --constraint "$RUNTIME_CONSTRAINTS" \
  --no-build-isolation \
  "git+${CLICKABLE_GIT_URL}@${CLICKABLE_GIT_REF}"

# スワップ0の環境ではビルド中のOOMハング防止に一時swapfileを使う。
TEMP_SWAPFILE=""
if [[ "$(awk '/SwapTotal/ {print $2}' /proc/meminfo)" -lt 524288 ]]; then
  TEMP_SWAPFILE="/var/swap-jetracer-build"
  echo "スワップが少ないため一時swapfileを作成します: $TEMP_SWAPFILE"
  sudo fallocate -l 4G "$TEMP_SWAPFILE"
  sudo chmod 600 "$TEMP_SWAPFILE"
  sudo mkswap "$TEMP_SWAPFILE" >/dev/null
  sudo swapon "$TEMP_SWAPFILE"
fi

CLICKABLE_SRC="$TMP/jciw"
rm -rf "$CLICKABLE_SRC"
git clone -q -b "$CLICKABLE_GIT_REF" --depth 1 "$CLICKABLE_GIT_URL" "$CLICKABLE_SRC"
pushd "$CLICKABLE_SRC/js" >/dev/null
python - <<'PY'
import json
p = json.load(open("package.json"))
p.setdefault("jupyterlab", {})["outputDir"] = "labextension_out"
json.dump(p, open("package.json", "w"), indent=2)
PY
export NODE_OPTIONS="--max-old-space-size=2048"
nice -n 10 npm install --ignore-scripts --no-audit --no-fund \
  "@jupyter-widgets/controls@^5" "@jupyterlab/builder@^4"
rm -rf labextension_out static
# builder CLIは成果物生成後に非0を返すことがあるため、成否はremoteEntryで判定する。
nice -n 10 jupyter labextension build . || true
unset NODE_OPTIONS
compgen -G "labextension_out/static/remoteEntry.*.js" >/dev/null \
  || fail "jupyter_clickable_image_widgetのlabextensionビルドに失敗しました(remoteEntryなし)"
CLICKABLE_EXT_NAME="$(python -c 'import json; print(json.load(open("labextension_out/package.json"))["name"])')"
CLICKABLE_DEST="$TARGET_PREFIX/share/jupyter/labextensions/$CLICKABLE_EXT_NAME"
rm -rf "$CLICKABLE_DEST"
mkdir -p "$CLICKABLE_DEST"
cp -r labextension_out/* "$CLICKABLE_DEST/"
popd >/dev/null
echo "clickable widget labextension: $CLICKABLE_DEST"

if [[ -n "$TEMP_SWAPFILE" ]]; then
  sudo swapoff "$TEMP_SWAPFILE" || true
  sudo rm -f "$TEMP_SWAPFILE"
  TEMP_SWAPFILE=""
fi

python -P - <<'PY'
from importlib.metadata import version
import traitlets
import ipywidgets
import jetcam
from jetcam.utils import bgr8_to_jpeg
import jupyter_clickable_image_widget
import PIL

print("traitlets:", version("traitlets"))
print("ipywidgets:", version("ipywidgets"))
print("jupyterlab:", version("jupyterlab"))
print("jetcam import: OK")
print("jupyter_clickable_image_widget import: OK")
print("Pillow:", version("Pillow"))
PY

jupyter lab --version
JLAB_EXT_LOG="$TMP/labextension-list.log"
jupyter labextension list >"$JLAB_EXT_LOG" 2>&1 || true
cat "$JLAB_EXT_LOG"
grep -q '@jupyter-widgets/jupyterlab-manager' "$JLAB_EXT_LOG" \
  || fail "ipywidgets 8のJupyterLab拡張(@jupyter-widgets/jupyterlab-manager)が見つかりません"
grep -qi 'clickable' "$JLAB_EXT_LOG" \
  || fail "jupyter_clickable_image_widgetのlabextensionが一覧に見つかりません"

