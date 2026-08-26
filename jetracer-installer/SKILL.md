---
name: jetracer-installer
description: Jetson OrinへFaBo JetRacer (FaBoPlatform/jetracer jetpack7.2)を導入する。JetPack 7.2向けにPython 3.13、PyTorch 2.10.0+cu130、CUDA 13.2＋GStreamer対応OpenCV 4.13、JupyterLab 4＋ipywidgets 8、jetcam、jupyter_clickable_image_widget、Jetson.GPIO/smbus/ServoKit/SSD1306/Fabo_PCA9685、TensorRT＋torch2trt、jupyterlab/ip_statusサービス、USB gadgetネットワーク192.168.55.1をセットアップする。
---

# FaBo JetRacer JetPack 7.2 Installer Skill

JetPack 7.2搭載のJetson Orinへ、FaBo JetRacer（`FaBoPlatform/jetracer` jetpack7.2ブランチ）の
実行環境を再現可能な構成で導入するスキルです。実行入口は`script/install_jetracer.py`です。

共通基盤（Miniconda Python 3.13 / CUDA 13.2 / CUDA+GStreamer対応OpenCVカスタムWheel /
PyTorch cu130）は`lerobot-installer`と**同一のファイルを共有**しています
（`common/bash/`）。片方だけを修正してもう片方が取り残されることはありません。
OpenCV Wheelも同じ保存先（`~/wheels/opencv-jp72-py313-v2/`）を共有するため、
どちらかのインストーラーで構築済みならビルドはスキップされます。

## 使用対象

- Jetson Orinファミリー（FaBo JetRacer Kit / Orin Nano想定）
- `aarch64` / JetPack 7.2 / CUDA Toolkit 13.2
- FaBoPlatform/jetracer jetpack7.2ブランチ（AI86ベース+JP7.2対応: ローカルcsi_camera.py、カメラは開始ボタンで起動・停止ボタンで解放、utils.py 4ch対応、wifi_stats find_iface修正済み）
- Python 3.13 Conda環境（環境名: `jetracer`）
- PyTorch 2.10.0+cu130 / TorchVision 0.25.0+cu130
- OpenCV `4.13.0.92+jp72cuda132`（CUDA+GStreamer）

JetPack 6.x以前はFaBo公式の`FaBoPlatform/Jetson_script`
（`jetracer/orin_nano/6.2.1/install.sh`）を使用し、このスキルは使用しません。

## JetPack 6.2.1公式スクリプトとの対応関係

| JP6.2.1 (FaBo公式) | 本スキル (JP7.2) | 備考 |
|---|---|---|
| システムPython 3.10 | Conda Python 3.13 (`jetracer`環境) | lerobot-installerと同方式 |
| torch 2.8.0 / tv 0.23.0 (Jetson AI Lab wheel) | torch 2.10.0+cu130 / tv 0.25.0+cu130 (pytorch.org) | CUDA 13対応 |
| apt `python3-libnvinfer` + torch2trtビルド | pip `tensorrt-cu13` + torch2trtビルド | conda環境からTRTを使うため |
| jupyterlab 3.2.9 | JupyterLab 4.x + ipywidgets 8.x | Py3.13対応。clickable widgetはdev-ipywidgets8 |
| OpenCV(システム) | カスタムWheel(CUDA+GStreamer) | jetcam CSI/録画用 |
| smbus / Fabo_PCA9685 / ServoKit / SSD1306 / Jetson.GPIO | 同じ | Py3.13でimport検証付き |
| `JETSON_MODEL_NAME=JETSON_ORIN_NANO` | 同じ + Blinka判定失敗時のみ`BLINKA_FORCEBOARD` | |
| jupyterlab.service / ip_status.service | 同じ（conda環境のバイナリを直接指定） | |
| ResNet18事前キャッシュ | 同じ | |
| IMX219はjetson-io手動設定 | 同じ（インストーラー末尾に案内表示） | |

## 重要な副作用

このインストーラーはシステムを変更します。実行前にユーザーの承認を得てください。

- `sudo apt`でパッケージを導入（i2c-tools等を含む）
- Minicondaと`jetracer`環境を作成・更新
- `~/jetracer`へFaBoPlatform/jetracer jetpack7.2をclone（既存cloneは`reset --hard`せずff更新のみ。データセットは保持）
- PyTorch／TorchVisionをCUDA 13系へ置換、OpenCVカスタムWheelを導入
- TensorRT(pip)とtorch2trtを導入（`--no-with-tensorrt`で無効化）
- `~/.bashrc`を更新（conda自動activate / CUDA PATH / JETSON_MODEL_NAME）
- `gpio`/`i2c`グループ追加、`/etc/udev/rules.d/99-jetracer-hw.rules`を配置
- `/etc/udev/rules.d/99-zz-nvmap-fix.rules`を配置（JP7.2標準ルールが`/dev/nvmap`を0440にするため0660へ上書き。非rootのカメラバッファ確保に必須）
- `/etc/tmpfiles.d/rtcpu-no-suspend.conf`を配置しカメラRTCPU(RCE)のランタイムサスペンドを無効化（サスペンドを挟むとセッション終了後にセンサが電源復帰せず、再起動までカメラ不能になる問題の恒久対策）
- `/usr/local/bin/jetracer-camera-revive`・`jetracer-camera-diag`を配置し、`/etc/sudoers.d/jetracer-camera`でNOPASSWD実行を許可
- Node.jsとClaude Codeを導入
- `jupyterlab.service`／`ip_status.service`を作成・起動（`--no-with-services`で無効化）
- Jetson USB device-modeサービスを再起動し、`usb1`→`l4tbr0`、`192.168.55.1/24`を設定

USB Ethernet経由のSSH接続は、最後のサービス再起動で一時切断される可能性があります。
`tmux`内での実行を推奨します。

## 基本実行

```bash
tmux new -s jetracer-install
python3 script/install_jetracer.py
```

設定確認のみ:

```bash
python3 script/install_jetracer.py --dry-run
```

生成されるBashの確認（実行はしない）:

```bash
python3 script/install_jetracer.py --print-bash > /tmp/install_jetracer.sh
```

構文チェックだけ行う:

```bash
python3 script/install_jetracer.py --print-bash | bash -n
```

## ディレクトリ構成とメンテナンス方針

インストーラーは「データ宣言」「共通ロジック」「インストール手順」の3層に分離しています。
1ファイルに全部入っていないため、変更したい関心事のファイルだけを開けば済みます。

```
JetsonSkills/
├── common/
│   ├── jetson_installer.py     共通フレームワーク（CLI組み立て・連結・実行）
│   └── bash/                   lerobot-installerと共有するインストール手順
│       ├── README.md           フラグメントの連結規約と責務一覧
│       ├── 00_prelude.sh       strict mode / ERRトラップ / fail()
│       ├── 10_config.sh 〜 95_constraints.sh
│       │                       Miniconda / JetPack確認 / CUDA 13.2 /
│       │                       OpenCVカスタムWheel / PyTorch cu130
│       ├── 97_usb_net.sh       USB device-modeネットワーク
│       └── 98_epilogue.sh      完了メッセージ共通部
└── jetracer-installer/script/
    ├── install_jetracer.py     ★入口。InstallerSpecを宣言するだけ
    └── bash/                   JetRacer固有のインストール手順
        ├── 10_vars.sh          固有変数・対象ユーザー確認
        ├── 30_jupyter.sh       JupyterLab / ipywidgets / jetcam
        ├── 40_hardware.sh      GPIO / I2C / OLED / PCA9685
        ├── 45_camera_fixes.sh  nvmap udev / RTCPUサスペンド無効化
        ├── 50_ssd1306.sh       SSD1306 I2Cペーシングラッパー
        ├── 55_jetracer_src.sh  jetracer本体のclone・editable install
        ├── 60_camera_overlay.sh CSIカメラDTオーバーレイ（FDTマージ）
        ├── 65_tensorrt.sh      TensorRT + torch2trt
        ├── 75_verify.sh        依存関係の総合検証
        ├── 80_services.sh      jupyterlab / ip_status サービス
        └── 99_summary.sh       完了サマリ
```

- **入れるものを変えたい**（バージョン・既定値・オプション追加）
  → `install_jetracer.py` の `SPEC` だけを編集する。
- **JetRacer固有の手順を変えたい** → `script/bash/` の該当ファイルだけを編集する。
- **共通基盤を変えたい** → `common/bash/` を編集する。**lerobot-installerにも影響する**。
- 連結順は `SPEC.fragments` の記述順。規約は `common/bash/README.md` を参照。
- フラグメントは構文的に完結させること（`if`/`fi`やヒアドキュメントを分断しない）。

`common/` はレポジトリ全体をcloneしていれば自動で見つかります。
別の場所に置く場合は `JETSON_INSTALLER_COMMON_DIR` で指定してください。

## 主なオプション

```text
--target-env NAME          Conda環境名。既定: jetracer
--jobs N                   OpenCVビルド並列数。既定: 2（Orin Nanoは1推奨）
--wheel-dir PATH           OpenCV Wheel保存先（lerobotと共有）
--jetracer-src PATH        jetracer clone先。既定: ~/jetracer
--jetracer-branch NAME     既定: jetpack7.2
--user NAME                サービス実行ユーザー。既定: jetson
--jetson-model NAME        JETSON_MODEL_NAME値。既定: JETSON_ORIN_NANO
--jupyter-port N           既定: 8888
--jupyter-password PW      既定: jetson
--no-with-tensorrt         TensorRT/torch2trtを省略（03/16ノートブック不可になる）
--no-with-services         systemdサービスを設定しない
--no-with-camera           CSIカメラのDTオーバーレイを設定しない
--no-reuse-opencv-wheel    OpenCVを強制再ビルド
--no-reuse-pytorch-cu130   PyTorchを再インストール
```

## 導入される主要構成

- Miniconda Python 3.13（`jetracer`環境）
- FaBoPlatform/jetracer jetpack7.2 editable install（`~/jetracer`）
- PyTorch `2.10.0+cu130` / TorchVision `0.25.0+cu130`
- OpenCV `4.13.0.92+jp72cuda132`（CUDA 13.2 + GStreamer）
- JupyterLab 4 + ipywidgets 8 + ダークテーマ + autosave無効 + パスワードログイン
- `jetcam`（CSI/USBカメラ）、`jupyter_clickable_image_widget`（dev-ipywidgets8）
- `Jetson.GPIO` / `smbus` / `adafruit-circuitpython-servokit` / `Adafruit-SSD1306` / `Fabo_PCA9685`
- `tensorrt`(pip, cu13) + `torch2trt`（実GPUでfp16変換を検証）
- ResNet18 ImageNet重みの事前キャッシュ
- `jupyterlab.service`（port 8888, boot起動）/ `ip_status.service`（OLED IP表示）
- USB gadgetネットワーク `192.168.55.1/24`

## インストール後の確認

```bash
source "$HOME/miniconda/etc/profile.d/conda.sh"
conda activate jetracer

python -P - <<'PY'
from importlib.metadata import version
import cv2, torch, jetcam, traitlets, ipywidgets
from jetracer.nvidia_racecar import NvidiaRacecar

print("PyTorch:", torch.__version__, "CUDA:", torch.cuda.is_available())
print("OpenCV:", version("opencv-python-headless"),
      "CUDA devices:", cv2.cuda.getCudaEnabledDeviceCount())
print("jetracer/jetcam/widgets: OK")
PY
```

ブラウザで `http://<JetsonのIP>:8888/`（パスワード: jetson）を開き、
`~/jetracer/notebooks` が見えることを確認します。

## ハードウェア依存の注意

- **CSIカメラ(IMX219) — インストーラーが自動設定（要再起動）**: JetPack 7.2では`jetson-io.py`が「No DTB found」で**動作しない**（実機確認済み）。さらに`extlinux.conf`の`OVERLAYS`行はFDT行なしではUEFIランチャーに無視される。本インストーラーは(1)`/proc/device-tree/compatible`第1要素と一致するベースDTBを`/boot`から一意特定、(2)`fdtoverlay`でIMX219 dualオーバーレイを事前マージ、(3)`FDT /boot/kernel_<base>-jetracer-camera.dtb`行を`extlinux.conf`へ追加する（バックアップ作成、独自FDT行がある場合は安全のためスキップ）。**再起動後に`/dev/video0`が出現**（Orin Nano Super + JP7.2実機で検証済み）。`--no-with-camera`で無効化、`--camera-overlay`でdtbo変更可。USBカメラは設定不要。
- **PCA9685(0x40)/OLED(0x3c)**: インストール中にI2Cバスを走査して検出状況を表示する。Orin Nanoでは40ピンヘッダのI2C1＝バス7に両デバイスが載る（0x40は内蔵INA電力モニタとして他バスにも見えるので注意）。`NvidiaRacecar()`の実体化はPCA9685接続時のみ可能。
- **SSD1306の400kHz問題（JetPack 7.2実機で確定・修正済み）**: JP7.2はヘッダI2C（バス7）を400kHzで駆動する（JP6は100kHz）。400kHzだとSSD1306は（1）フレームバッファ連続書き込みが`Errno 110/121`でウェッジ、（2）さらに深刻な形として**ACKは全て返るのに初期化コマンドがビット化けし「エラーゼロ・リスタート0のまま真っ暗」**になる（一晩で再発を実測）。**本命の修正はDTBのI2C7クロックを100kHzへ戻すこと**で、インストーラーがカメラ用マージDTBに`fdtput`で恒久適用する（`--i2c7-clock`、既定100000、0で無効。要再起動）。100kHz化直後に表示が復活することを実機確認済み。加えて防御層として`ip_status_paced.py`ラッパーを`$CONDA_PREFIX/share/jetracer/`へ生成し、`ip_status.service`はラッパー経由で`wifi_stats.py`を実行する（FaBoリポジトリのファイルは改変しない）: ①1.5msペーシング＋リトライ（コマンド/データ両方、`SSD1306_I2C_PACE_S`/`SSD1306_I2C_RETRIES`）②コントラスト0xFF（`SSD1306_CONTRAST`）③**クラシックbitmapフォント＋全行2px上シフト** — このフォントはセル内インクが+2px開始のため、`draw.text`を2px上へずらすと4行（8pxピッチ）が128x32にピクセル単位で収まる（ユーザー視認確認済み）。TTF size8は1bitパネルで線が細く崩れて見えるため不採用。`SSD1306_FONT=default`で無効化 ④電源モード表示 — `nvpmodel -q`のモード名を4行目`PWR:`に表示（表示は`MAXN-SUPER`のように`_`→`-`置換。`_`と小文字`p`のディセンダだけが最下段からはみ出すため。`SSD1306_SHOW_POWER=0`で無効化）⑤**60秒毎のフル再初期化**（自己修復、`SSD1306_REINIT_FRAMES`）⑥**低頻度更新＋二度書き**（`SSD1306_UPDATE_S`=10秒毎にのみパネル書き込み、`SSD1306_WRITE_PASSES`=2回連続書き込みで化けバイトを上書き修復。バス7にセンサー等を追加するとプルアップ並列化でDCマージンが崩れ、ACKされたままビット化けする転送が発生する — 実測でセンサー追加時にエラー率0%→2.8%。書き込みパス失敗はフレーム単位で吸収しサービスは落とさない）。unitには`ExecStartPre=/bin/sleep 10`のboot安定待ちも入る。**バス7へのセンサー追加時の推奨はモジュール側プルアップの無効化**（合成プルアップは基板3.3k∥キャリア2.2k≒1.3kΩで既に十分強い）、または別バス（ピン27/28=i2c-1）への移設。
- **i2c/gpioグループ**: 反映には再ログインまたは再起動が必要（systemdサービスは起動時にグループ解決されるため影響なし）。
- **ip_status.service**: `Restart=always`（FaBo公式JP6スクリプトと同じ）。インストール時にOLED(0x3c)を検出した場合はサービスの安定起動（active かつ restarts=0）を必須条件とし、未検出時は警告のみで続行する。

## 既知の判断・制約（すべてJP7.2実機で完走検証済み: 2026-08-08）

- **TensorRTはpip `tensorrt-cu13<11`に固定**（実機で10.16.1.11が導入され動作確認済み）。TRT 11はINT8キャリブレータAPI（`CalibrationAlgoType`等）が削除されており`torch2trt` 0.5.0がimportできない。aptのpython3-libnvinferはシステムPython用のため使わない。ディストリビューション名は`tensorrt`ではなく`tensorrt-cu13`（メタデータ検証時に注意）。失敗時は`--no-with-tensorrt`で残りを完走できる。
- **`jupyter_clickable_image_widget`はJupyterLab 4用federated labextensionをインストーラーがビルドして配置する**（`jupyter labextension list`に載るところまで検証・必須チェック）。実機で判明した罠: (1) 本家jaybdubに`dev-ipywidgets8`ブランチは無い→**tokk-nvフォーク**を使う（FaBo公式と同じ）、(2) npmは`--ignore-scripts`必須 — prepublishフックがyarn+旧webpackを要求し、**スワップ0のJP7.2既定構成では実行中にOOMで本体ごとハングする**（実際に一度クラッシュ）、(3) `@jupyter-widgets/controls`はフォークの依存記載漏れ、(4) 同梱の`@jupyterlab/builder@^3`はlicense-webpack-pluginがNode 24と非互換→**builder@^4で差し替えビルド**。スワップ0なら一時swapfileを作成して保護する。
- **`smbus2`を必ず導入**: FaBo独自のJP7.x用PCA9685ドライバ（`jetracer/pca9685.py`、Blinka非依存）が使用する。なおBlinkaの`board`自動判定自体はJP7.2で動作した（`board: JETSON_ORIN_NANO`）。
- 既存の`~/jetracer`は`reset --hard`せずff更新のみ。**未コミット変更がある場合はブランチ切替もスキップ**して現状維持（実機はmaster+ローカル改造で運用中でも完走する）。`utils/wifi_stats.py`が現ブランチに無い場合は`origin/jetpack7.2`から抽出したコピーを使用する。
- インストーラーの実行は**tmux内**で行うこと。sudoチケットはTTY単位のため、nohup/setsidのTTYなし実行では`sudo -v`が失敗する（tmux実行なら先頭で1回パスワード入力するだけ）。終盤のUSBネットワーク再起動でSSHが一時切断されてもtmuxが処理を守る。
- lerobot環境と同居する場合、`~/.bashrc`のconda自動activateは後から入れた方（jetracer）が有効になる。

## 走行時トラブルシューティング（17_run等、JP7.2実機で確定: 2026-08-08）

- **「走行開始後、1フレーム目で固まる」＝TRTエンジンのデバイス不整合を最初に疑う**。症状: モデル読込は成功、camera.read()も返るが、`preprocess()`内の`.to(device)`（ただのGPUコピー）が永遠に返らない。ウィジェットのログには何も出ないが、**JupyterLabのLogコンソールに `[TRT] [W] Using an engine plan file across different models of devices is not supported and is likely to affect performance or even cause errors or deadlock.` が出ている**のが確定サイン。実測では**同一ハード・同一ファイルでもブートをまたぐとこの警告が出たり出なかったりする**（boot Aでビルドしたエンジンがboot Bで警告→カメラ+スレッド併走時にCUDA演算がデッドロック。単体プロセスでは警告付きでも動くことがあり、これが切り分けを難しくする）。**対処: 16_convertでエンジンを再変換する（Orin Nanoで約45秒）**。学習済みモデル(model/*.pth)はそのままでよい。エンジン(.pth=engine plan)はデバイス構成に密結合であり、別ボードへのコピーも不可。
- **固まったカーネルをkillするとカメラが「腐る」**。ウェッジしたArgusクライアント（上記デッドロック中のカーネル等）をkillすると、以後の新規クライアントは`Failed to create CaptureSession`または起動直後の`INVALID_SETTINGS`で失敗し、nvargus-daemonのジャーナルに`(Argus) Error 0x00000011: Too many pending events`が洪水する。**`sudo systemctl restart nvargus-daemon`では直らないことがある**（VI/カメラRTCPUファームウェア層に状態が残るため）— その場合は**再起動が唯一の復旧手段**。**（2026-08-16更新: 根本原因はカメラRTCPUのランタイムサスペンドによるセンサ電源復帰失敗と確定。本インストーラーはrtcpuサスペンド無効化+nvmap 0660で再発を防止し、`sudo jetracer-camera-revive`で再起動なしの復旧も可能になった。センサ生存確認は `i2ctransfer -f -y 9 w2@0x10 0x00 0x00 r2` → `0x02 0x19`が返れば生きている。未セッション時はNACKが正常＝リセット保持設計）**
- **CSIカメラのクライアントは同時に1つだけ**。複数ノートブックのカーネルが生きているとカメラの取り合いで初期化失敗・ウェッジの原因になる。走行前にJupyterLabで「Shut Down All Kernels…」を実行し、17_runだけを開くのが安全。
- **カーネル内スレッドの例外・ハングはノートブックに表示されない**。live()スレッドの死は無音。切り分けには`pip install py-spy`して`sudo py-spy dump --pid <kernel_pid>`が最速（futex待ち＝ユーザー空間ロック、nvgpu系wchan＝GPU待ちの区別もつく）。カーネルのPIDは`pgrep -af ipykernel`で特定。
- 参考: jetcamの`CSICamera(width=224,height=224,capture_fps=60)`はソースキャップ640x480@60を要求し、Argusがセンサーモード4（1280x720@60）を選んでISP縮小する。健全なデーモンなら通る（fps=60はOrin Nanoで720pモードを選ぶための指定）。
- **【要検証中】imx219-dualオーバーレイ＋実カメラ1台構成の「幽霊カメラ」問題**: JP7.2でdual DTB＋物理1台だと、Argusに実体のないmodule1が見え、クライアント接続時に`SCF: Error 0x00000004 addSourceByIndex`/`(fusa) BadValue nullptr fusaCsiStreamHandler.cpp`が出て、（注: 後者の`(fusa) BadValue nullptr`は**成功セッションでも毎回出る無害ノイズ**と確認済み〈2026-08-16〉。単独では異常のサインにならない）`Too many pending events`のイベント洪水（実測数万件/ブート）とフレーム配送不全（実測0.05fps）の疑いがある。**対処: 実カメラのポートを`ls /sys/bus/i2c/drivers/imx219/`で特定**（`10-0010`=cam_i2cmux/i2c@0=ポートA用オーバーレイ`imx219-A.dtbo`、`9-0010`=i2c@1=`imx219-C.dtbo`。readlinkでof_nodeを確認するのが確実）し、**シングル用.dtboで合成DTBを作り直してFDT行を差し替える**（fdtoverlay→fdtput i2c7 100kHz→extlinux.conf、要再起動）。カメラ2台構成のみdualを使う。インストーラーの`--camera-overlay`でdtboを指定可能。
