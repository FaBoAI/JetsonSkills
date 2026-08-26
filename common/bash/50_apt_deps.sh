# ===== システム依存パッケージ =====
# OpenCVビルドと実行に必要なaptパッケージ。
# EXTRA_APT_PACKAGES (スペース区切り) を事前にexportすると追加できる。
#
# このファイルは共通/固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ----- システム依存パッケージ -----
sudo apt-get update
SYSTEM_APT_PACKAGES=(
  build-essential git curl ca-certificates pkg-config ninja-build unzip iproute2
  zlib1g-dev libopenblas-dev liblapacke-dev libeigen3-dev libtbb-dev
  libjpeg-dev libpng-dev libtiff-dev libwebp-dev libopenjp2-7-dev libopenexr-dev
  libv4l-dev v4l-utils
  libavcodec-dev libavformat-dev libavutil-dev libavfilter-dev
  libswscale-dev libswresample-dev
  libgstreamer1.0-dev libgstreamer-plugins-base1.0-dev
  gstreamer1.0-tools gstreamer1.0-plugins-base
  gstreamer1.0-plugins-good gstreamer1.0-plugins-bad
  gstreamer1.0-plugins-ugly gstreamer1.0-libav
)
# インストーラー固有の追加apt package (例: JetRacerのi2c-tools等)。
if [[ -n "${EXTRA_APT_PACKAGES:-}" ]]; then
  read -ra EXTRA_APT_PACKAGES_ARR <<<"$EXTRA_APT_PACKAGES"
  SYSTEM_APT_PACKAGES+=("${EXTRA_APT_PACKAGES_ARR[@]}")
fi
sudo apt-get install -y "${SYSTEM_APT_PACKAGES[@]}"
