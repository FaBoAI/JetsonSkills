#!/usr/bin/env python3
"""LeRobot 0.6.0 installer launcher for JetPack 7.2 / Jetson Orin.

このファイルは「LeRobotを入れるとはどういうことか」をデータとして宣言するだけ。
CLIの組み立て、環境変数への変換、Bashの連結・実行はすべて
common/jetson_installer.py の `InstallerApp` が行う。

インストーラー本体は SPEC.fragments の順にBashフラグメントを連結して生成される:

- `common:` … common/bash/ 配下。jetracer-installerと共有する基盤
              (Miniconda / JetPack 7.2確認 / CUDA 13.2 /
               CUDA+GStreamer対応OpenCVカスタムWheel / PyTorch cu130 /
               USB device-modeネットワーク)
- `skill:`  … script/bash/ 配下。LeRobot固有処理
              (ソースclone・patch、依存導入、USBオーディオ設定 等)

OpenCV Wheelの保存先はjetracer-installerと共有するため、どちらかで構築済みなら
ビルドはスキップされる。生成結果は `--print-bash` で確認できる。
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path


def _load_framework():
    """common/jetson_installer.py を sys.path を汚さずに読み込む。"""
    here = Path(__file__).resolve()
    override = os.environ.get("JETSON_INSTALLER_COMMON_DIR")
    if override:
        # 明示指定された場合は、それだけを候補にする（暗黙のフォールバックはしない）。
        roots = [Path(override).expanduser()]
    else:
        roots = [parent / "common" for parent in here.parents]

    for root in roots:
        module_path = root / "jetson_installer.py"
        if module_path.is_file():
            spec = importlib.util.spec_from_file_location(
                "jetson_installer", module_path
            )
            assert spec is not None and spec.loader is not None
            module = importlib.util.module_from_spec(spec)
            # dataclassの型解決が sys.modules を参照するため、実行前に登録する。
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            return module

    searched = "\n".join(f"  - {root / 'jetson_installer.py'}" for root in roots)
    raise SystemExit(
        "共通モジュール common/jetson_installer.py が見つかりません。\n"
        "JetsonSkillsレポジトリ全体をcloneして実行するか、"
        "JETSON_INSTALLER_COMMON_DIR で common/ の場所を指定してください。\n"
        f"探索したパス:\n{searched}"
    )


ji = _load_framework()

SPEC = ji.InstallerSpec(
    name="lerobot",
    version="14",
    description=(
        "JetPack 7.2 / Jetson OrinへLeRobot 0.6.0、PyTorch cu130、"
        "CUDA+GStreamer対応OpenCVを導入します。"
    ),
    fragments=(
        "skill:00_header.sh",
        "common:00_prelude.sh",
        "skill:10_vars.sh",
        "common:10_config.sh",
        "common:20_workspace.sh",
        "common:30_conda.sh",
        "common:40_jetpack.sh",
        "common:50_apt_deps.sh",
        "common:60_cuda.sh",
        "common:70_preflight.sh",
        "common:80_opencv_wheel.sh",
        "common:85_opencv_install.sh",
        "common:90_pytorch.sh",
        "common:95_constraints.sh",
        "skill:20_lerobot_src.sh",
        "skill:30_deps.sh",
        "skill:40_ttyacm_udev.sh",
        "skill:50_usb_audio.sh",
        "common:97_usb_net.sh",
        "common:98_epilogue.sh",
        "skill:99_summary.sh",
    ),
    options=(
        ji.PathOption(
            "--lerobot-src",
            "LEROBOT_SRC",
            "LeRobot v0.6.0のGit clone先",
            Path.home() / "src/lerobot-0.6.0-cu130",
        ),
        ji.StrOption(
            "--usb-audio-sink-pattern",
            "USB_AUDIO_SINK_PATTERN",
            "複数USB音声出力がある場合の優先正規表現",
            None,
        ),
        ji.BoolOption(
            "--usb-audio-autoselect",
            "USB_AUDIO_AUTOSELECT",
            "USBスピーカーを既定出力へ自動選択",
            True,
        ),
        ji.BoolOption(
            "--usb-audio-warmup",
            "USB_AUDIO_WARMUP",
            "USB出力変更時に音声確認を実行",
            True,
        ),
    ),
    summary_keys=(
        "LEROBOT_SRC",
        "USB_AUDIO_AUTOSELECT",
        "USB_AUDIO_WARMUP",
        "USB_AUDIO_SINK_PATTERN",
        "USB_NET_IFACE",
        "USB_NET_BRIDGE",
        "USB_NET_ADDRESS",
    ),
)


if __name__ == "__main__":
    raise SystemExit(ji.run(SPEC, Path(__file__)))
