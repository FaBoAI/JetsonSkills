# ===== Node.js LTS + Claude Code =====
# jupyter_clickable_image_widgetのビルドでnpmを使う可能性があるため先に導入する。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ===== Node.js LTS + Claude Code =====
# jupyter_clickable_image_widgetのビルドでnpmを使う可能性があるため先に導入する。
curl -fsSL https://deb.nodesource.com/setup_lts.x | sudo -E bash -
sudo apt-get install -y nodejs
sudo npm install -g @anthropic-ai/claude-code
node --version
npm --version

