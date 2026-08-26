# ===== 実行モードとエラーハンドラ =====
# strict mode / source禁止ガード / ERRトラップ / fail()。
# 最初に連結すること。以降のすべてのフラグメントがfail()に依存する。
#
# このファイルは共通/固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

set -Eeuo pipefail
shopt -s inherit_errexit 2>/dev/null || true
umask 022

if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
  echo "ERROR: このスクリプトは source せず、bash $0 または ./$0 で実行してください。" >&2
  return 2
fi

on_error() {
  local rc=$?
  echo >&2
  echo "ERROR: line ${BASH_LINENO[0]:-${LINENO}}: ${BASH_COMMAND}" >&2
  echo "終了コード: ${rc}" >&2
  exit "$rc"
}
trap on_error ERR

fail() {
  echo "ERROR: $*" >&2
  exit 1
}
