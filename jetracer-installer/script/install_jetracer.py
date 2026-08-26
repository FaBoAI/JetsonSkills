#!/usr/bin/env python3
"""FaBo JetRacer (jetpack7.2) installer launcher for JetPack 7.2 / Jetson Orin.

このファイルは「JetRacerを入れるとはどういうことか」をデータとして宣言するだけ。
CLIの組み立て、環境変数への変換、Bashの連結・実行はすべて
common/jetson_installer.py の `InstallerApp` が行う。

インストーラー本体は SPEC.fragments の順にBashフラグメントを連結して生成される:

- `common:` … common/bash/ 配下。lerobot-installerと共有する基盤
              (Miniconda / JetPack 7.2確認 / CUDA 13.2 /
               CUDA+GStreamer対応OpenCVカスタムWheel / PyTorch cu130 /
               USB device-modeネットワーク)
- `skill:`  … script/bash/ 配下。JetRacer固有処理
              (Jupyterスタック、GPIO/I2C、CSIカメラ、TensorRT、systemdサービス 等)

OpenCV Wheelの保存先はlerobot-installerと共有するため、どちらかで構築済みなら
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
    name="jetracer",
    version="3",
    description=(
        "JetPack 7.2 / Jetson OrinへFaBo JetRacer (FaBoPlatform/jetracer "
        "jetpack7.2)、PyTorch cu130、CUDA+GStreamer対応OpenCVを導入します。"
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
        "skill:20_nodejs.sh",
        "skill:30_jupyter.sh",
        "skill:40_hardware.sh",
        "skill:45_camera_fixes.sh",
        "skill:50_ssd1306.sh",
        "skill:55_jetracer_src.sh",
        "skill:60_camera_overlay.sh",
        "skill:65_tensorrt.sh",
        "skill:70_resnet_cache.sh",
        "skill:75_verify.sh",
        "skill:80_services.sh",
        "common:97_usb_net.sh",
        "common:98_epilogue.sh",
        "skill:99_summary.sh",
    ),
    options=(
        ji.PathOption(
            "--jetracer-src",
            "JETRACER_SRC",
            "FaBoPlatform/jetracerのGit clone先",
            Path.home() / "jetracer",
        ),
        ji.StrOption(
            "--jetracer-git-url",
            "JETRACER_GIT_URL",
            "jetracerリポジトリURL",
            "https://github.com/FaBoPlatform/jetracer.git",
        ),
        ji.StrOption(
            "--jetracer-branch",
            "JETRACER_GIT_BRANCH",
            "jetracerブランチ",
            "jetpack7.2",
        ),
        ji.StrOption(
            "--user",
            "JETRACER_USER",
            "サービス実行・キャッシュ配置の対象ユーザー",
            "jetson",
        ),
        ji.StrOption(
            "--jetson-model",
            "JETSON_MODEL_NAME_VALUE",
            "Jetson.GPIO/BlinkaのJETSON_MODEL_NAME値",
            "JETSON_ORIN_NANO",
        ),
        ji.IntOption("--jupyter-port", "JUPYTER_PORT", "JupyterLabポート", 8888),
        ji.StrOption(
            "--jupyter-password",
            "JUPYTER_PASSWORD",
            "JupyterLabログインパスワード",
            "jetson",
        ),
        ji.BoolOption(
            "--with-tensorrt",
            "WITH_TENSORRT",
            "TensorRT(pip)とtorch2trtを導入(03/16ノートブック用)",
            True,
        ),
        ji.BoolOption(
            "--with-services",
            "WITH_SERVICES",
            "jupyterlab.service / ip_status.service を設定",
            True,
        ),
        ji.BoolOption(
            "--with-camera",
            "WITH_CAMERA",
            "CSIカメラ(IMX219)のDTオーバーレイをFDTマージ方式で設定(要再起動)",
            True,
        ),
        ji.StrOption(
            "--camera-overlay",
            "CAMERA_OVERLAY_NAME",
            "/boot内のカメラoverlay dtboファイル名",
            "tegra234-p3767-camera-p3768-imx219-dual.dtbo",
        ),
        ji.IntOption(
            "--i2c7-clock",
            "I2C7_CLOCK",
            "40ピンヘッダI2C(バス7)のクロックHz。"
            "JP7.2既定400kHzはSSD1306が不安定。0で変更しない",
            100000,
        ),
    ),
    summary_keys=(
        "JETRACER_SRC",
        "JETRACER_GIT_URL",
        "JETRACER_GIT_BRANCH",
        "JETRACER_USER",
        "JETSON_MODEL_NAME_VALUE",
        "JUPYTER_PORT",
        "WITH_TENSORRT",
        "WITH_SERVICES",
        "WITH_CAMERA",
        "CAMERA_OVERLAY_NAME",
        "I2C7_CLOCK",
        "USB_NET_IFACE",
        "USB_NET_BRIDGE",
        "USB_NET_ADDRESS",
    ),
)


if __name__ == "__main__":
    raise SystemExit(ji.run(SPEC, Path(__file__)))
