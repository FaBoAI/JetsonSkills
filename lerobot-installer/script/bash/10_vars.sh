# ===== LeRobot固有の設定変数 =====
# バージョン / Git URL / タグ / ソースclone先。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

LERO_VERSION="${LERO_VERSION:-0.6.0}"
LEROBOT_GIT_URL="${LEROBOT_GIT_URL:-https://github.com/huggingface/lerobot.git}"
LEROBOT_GIT_TAG="${LEROBOT_GIT_TAG:-v${LERO_VERSION}}"
LEROBOT_SRC="${LEROBOT_SRC:-$HOME/src/lerobot-${LERO_VERSION}-cu130}"
