---
name: lerobot-installer
description: etson OrinへLeRobot 0.6.0を導入する。JetPack7.2向けにPython 3.13、PyTorch 2.10.0+cu130、CUDA 13.2＋GStreamer対応OpenCV 4.13、SO-101用SDK、録画・学習依存関係、USB音声出力、USB gadgetネットワーク192.168.55.1をセットアップする。
---

# LeRobot JetPack 7.2 Installer Skill

JetPack 7.2搭載のJetson Orinへ、LeRobot 0.6.0実行環境を再現可能な構成で導入するスキルです。実行入口は`script/install_lerobot.py`です。

## 使用対象

このスキルを使用する条件:

- Jetson Orinファミリー
- `aarch64`
- JetPack 7.2
- CUDA Toolkit 13.2
- LeRobot 0.6.0
- Python 3.13 Conda環境
- PyTorch 2.10.0＋CUDA 13.0 Wheel
- OpenCV 4.13 CUDA 13.2＋GStreamer Wheel

JetPack 6.x、x86_64 PC、Jetson Nano世代、CUDA 12専用環境には使用しません。

## 重要な副作用

このインストーラーはシステムを変更します。実行前にユーザーの承認を得てください。

- `sudo apt`でパッケージを導入
- Minicondaと`lerobot`環境を作成・更新
- LeRobot v0.6.0をGit cloneし、CUDA 13向けに`pyproject.toml`を調整
- PyTorch／TorchVisionをCUDA 13系へ置換
- OpenCVカスタムWheelを導入
- `~/.bashrc`を更新
- `/etc/udev/rules.d/`へSO-101用ルールを追加
- Node.jsとClaude Codeを導入
- USB音声出力の自動選択を設定
- Jetson USB device-modeサービスを再起動
- `usb1`を`l4tbr0`へ接続し、`192.168.55.1/24`を設定

USB Ethernet経由のSSH接続は、最後のサービス再起動で一時切断される可能性があります。可能ならWi-Fi、有線LAN、ローカルコンソール、または`tmux`内で実行します。

## 実行前確認

```bash
uname -m
apt search nvidia-jetpack
ls -lh ~/wheels/opencv-jp72-py313-v2/*.whl 2>/dev/null || true
df -h "$HOME" /tmp
```

期待値:

- `uname -m`: `aarch64`
- `nvidia-jetpack`: `7.2-b187`相当
- OpenCVを再利用する場合、次のWheelが1個存在

```text
opencv_python_headless-4.13.0.92+jp72cuda132-cp313-cp313-linux_aarch64.whl
```

## 基本実行

スキルディレクトリをカレントにして実行します。

```bash
python3 script/install_lerobot.py
```

長時間処理を保護する場合:

```bash
tmux new -s lerobot-install
python3 script/install_lerobot.py
```

## 既存OpenCV／PyTorchを再利用

既定値で両方とも再利用します。

```bash
python3 script/install_lerobot.py \
  --reuse-opencv-wheel \
  --reuse-pytorch-cu130
```

標準保存先:

```text
~/wheels/opencv-jp72-py313-v2/
```

別の保存先を使う場合:

```bash
python3 script/install_lerobot.py \
  --wheel-dir /home/jetson/wheels/opencv-jp72-py313-v2
```

## 強制再ビルド／再インストール

```bash
python3 script/install_lerobot.py \
  --no-reuse-opencv-wheel \
  --no-reuse-pytorch-cu130 \
  --jobs 1
```

Orin Nanoでメモリ不足が起きる場合、`--jobs 1`を使用します。

## 設定確認だけ行う

```bash
python3 script/install_lerobot.py --dry-run
```

生成されるBashを確認する場合:

```bash
python3 script/install_lerobot.py --print-bash > /tmp/install_lerobot.sh
```

構文チェックだけ行う:

```bash
python3 script/install_lerobot.py --print-bash | bash -n
```

## ディレクトリ構成とメンテナンス方針

インストーラーは「データ宣言」「共通ロジック」「インストール手順」の3層に分離しています。
1ファイルに全部入っていないため、変更したい関心事のファイルだけを開けば済みます。

```
JetsonSkills/
├── common/
│   ├── jetson_installer.py     共通フレームワーク（CLI組み立て・連結・実行）
│   └── bash/                   jetracer-installerと共有するインストール手順
│       ├── README.md           フラグメントの連結規約と責務一覧
│       ├── 00_prelude.sh       strict mode / ERRトラップ / fail()
│       ├── 10_config.sh 〜 95_constraints.sh
│       │                       Miniconda / JetPack確認 / CUDA 13.2 /
│       │                       OpenCVカスタムWheel / PyTorch cu130
│       ├── 97_usb_net.sh       USB device-modeネットワーク
│       └── 98_epilogue.sh      完了メッセージ共通部
└── lerobot-installer/script/
    ├── install_lerobot.py      ★入口。InstallerSpecを宣言するだけ
    └── bash/                   LeRobot固有のインストール手順
        ├── 10_vars.sh          固有変数（バージョン・clone先）
        ├── 20_lerobot_src.sh   clone と pyproject.toml の cu130 patch
        ├── 30_deps.sh          依存導入・editable install・総合検証
        ├── 40_ttyacm_udev.sh   ttyACM0/1 を 0666 に固定
        ├── 50_usb_audio.sh     USBオーディオ出力の自動選択
        └── 99_summary.sh       完了サマリ
```

- **入れるものを変えたい**（バージョン・既定値・オプション追加）
  → `install_lerobot.py` の `SPEC` だけを編集する。
- **LeRobot固有の手順を変えたい** → `script/bash/` の該当ファイルだけを編集する。
- **共通基盤を変えたい** → `common/bash/` を編集する。**jetracer-installerにも影響する**。
- 連結順は `SPEC.fragments` の記述順。規約は `common/bash/README.md` を参照。
- フラグメントは構文的に完結させること（`if`/`fi`やヒアドキュメントを分断しない）。

`common/` はレポジトリ全体をcloneしていれば自動で見つかります。
別の場所に置く場合は `JETSON_INSTALLER_COMMON_DIR` で指定してください。

## 主なオプション

```text
--target-env NAME                  Conda環境名。既定: lerobot
--jobs N                          OpenCVビルド並列数。既定: 2
--miniconda-dir PATH              Minicondaの場所
--wheel-dir PATH                  OpenCV Wheel・ログ保存先
--lerobot-src PATH                LeRobot Git clone先
--tmp-parent PATH                 一時データの親ディレクトリ
--cuda-home-override PATH         CUDA 13.2の場所を明示
--reuse-opencv-wheel              既存OpenCV Wheelを再利用
--no-reuse-opencv-wheel           OpenCVを強制再ビルド
--reuse-pytorch-cu130             既存PyTorch cu130を再利用
--no-reuse-pytorch-cu130          PyTorch cu130を再インストール
--usb-audio-sink-pattern REGEX    優先USBスピーカー
--no-usb-audio-autoselect         USB音声自動選択を無効化
--no-usb-audio-warmup             音声確認を無効化
--usb-net-iface NAME              既定: usb1
--usb-net-bridge NAME             既定: l4tbr0
--usb-net-address CIDR            既定: 192.168.55.1/24
--env KEY=VALUE                   追加環境変数。複数指定可能
```

全オプション:

```bash
python3 script/install_lerobot.py --help
```

## 導入される主要構成

- Miniconda Python 3.13
- LeRobot 0.6.0 Git editable install
- PyTorch `2.10.0+cu130`
- TorchVision `0.25.0+cu130`
- OpenCV `4.13.0.92+jp72cuda132`
- OpenCV CUDA 13.2
- OpenCV GStreamer 1.24系
- `accelerate`, `wandb`
- `datasets`, `pandas`, `pyarrow`, `av`, `jsonlines`, `rerun-sdk`, `pynput`
- `deepdiff`, `pyserial`, `feetech-servo-sdk`, `dynamixel-sdk`

`torchcodec`はJetson aarch64では導入せず、LeRobotのPyAV fallbackを使用します。

## 成功確認

```bash
source "$HOME/miniconda/etc/profile.d/conda.sh"
conda activate lerobot
cd "$HOME"

python -P - <<'PY'
from importlib.metadata import version
from pathlib import Path
import cv2
import lerobot
import torch

print("LeRobot:", version("lerobot"))
print("LeRobot source:", Path(lerobot.__file__).resolve())
print("PyTorch:", torch.__version__)
print("PyTorch CUDA:", torch.version.cuda)
print("CUDA available:", torch.cuda.is_available())
print("GPU:", torch.cuda.get_device_name(0))
print("OpenCV package:", version("opencv-python-headless"))
print("OpenCV:", cv2.__version__)
print("OpenCV CUDA devices:", cv2.cuda.getCudaEnabledDeviceCount())

x = torch.randn((512, 512), device="cuda")
y = x @ x
torch.cuda.synchronize()
print("PyTorch CUDA kernel: OK", float(y.mean()))
PY
```

期待値:

```text
LeRobot: 0.6.0
PyTorch: 2.10.0+cu130
PyTorch CUDA: 13.0
CUDA available: True
OpenCV package: 4.13.0.92+jp72cuda132
OpenCV CUDA devices: 1
```

USBネットワーク確認:

```bash
ip -br link show usb1
bridge link show dev usb1
ip -br address show l4tbr0
cat /sys/class/net/usb1/carrier
```

## `pip check`の既知警告

次の1件だけは、実CUDAカーネルと共有ライブラリ実体の検証後に許容します。

```text
nvidia-cusparselt-cu13 0.8.0 is not supported on this platform
```

これ以外の`pip check`エラーは失敗として扱います。ログは次へ保存されます。

```text
~/wheels/opencv-jp72-py313-v2/pip-check.log
```

## エージェント実行手順

1. 対象がJetPack 7.2／aarch64であることを確認する。
2. システム変更、長時間処理、USB SSH切断可能性をユーザーへ伝え、実行承認を得る。
3. 既存OpenCV WheelとPyTorch cu130が正常なら、再利用オプションを維持する。
4. Orin Nanoは`--jobs 1`、AGX Orinは通常`--jobs 2`から開始する。
5. `tmux`内で実行し、終了コードと末尾ログを確認する。
6. インストール後にPyTorch CUDA、OpenCV CUDA、GStreamer、LeRobot source pathを実動確認する。
7. 失敗時は`pip-check.log`、OpenCVの`build.log`、最初のTracebackを収集して原因を切り分ける。
