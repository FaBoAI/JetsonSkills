# ===== JetPack 7.2 メタパッケージ確認 =====
# 不足時のみ nvidia-jetpack を導入。バージョンが7.2系でなければ失敗させる。
# 自動再起動は行わない。
#
# このファイルは共通/固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ----- JetPack 7.2 full meta package -----
# 既にJetPack 7.2 full meta packageが入っている場合は確認だけ行い、
# apt upgradeや再起動要求は行わない。不足時のみnvidia-jetpackを導入する。
JETPACK_PACKAGES=(
  nvidia-jetpack
  nvidia-jetpack-dev
  nvidia-jetpack-runtime
)
MISSING_JETPACK_PACKAGES=()

for package in "${JETPACK_PACKAGES[@]}"; do
  if ! dpkg-query -W -f='${Status}' "$package" 2>/dev/null |
       grep -q '^install ok installed$'; then
    MISSING_JETPACK_PACKAGES+=("$package")
  fi
done

if (( ${#MISSING_JETPACK_PACKAGES[@]} > 0 )); then
  echo "JetPack拡張パッケージが不足しています: ${MISSING_JETPACK_PACKAGES[*]}"
  echo "nvidia-jetpackをインストールします。"

  sudo apt-get update
  sudo env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a \
    apt-get install -y nvidia-jetpack
else
  echo "JetPack full meta package: already installed (upgrade/reboot skipped)"
fi

for package in "${JETPACK_PACKAGES[@]}"; do
  dpkg-query -W -f='${Package}\t${Version}\t${Status}\n' "$package" \
    || fail "JetPack packageを確認できません: $package"
done

JETPACK_VERSION="$(dpkg-query -W -f='${Version}' nvidia-jetpack 2>/dev/null || true)"
[[ "$JETPACK_VERSION" == 7.2* ]] \
  || fail "JetPack 7.2が必要です。検出: ${JETPACK_VERSION:-not installed}"

# /var/run/reboot-requiredは、無関係な過去のパッケージ更新に起因して残っている場合がある。
# 本インストーラーは自動再起動を行わず、JetPack 7.2確認済みであれば処理を停止しない。
if [[ -f /var/run/reboot-required ]]; then
  echo "WARNING: /var/run/reboot-required が存在しますが、自動再起動・停止はしません。" >&2
  cat /var/run/reboot-required.pkgs 2>/dev/null >&2 || true
  echo "JetPack 7.2パッケージ確認済みのため、そのまま処理を継続します。" >&2
fi
