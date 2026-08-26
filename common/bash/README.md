# common/bash — 共有インストール基盤フラグメント

`jetracer-installer` と `lerobot-installer` が共有するBashフラグメント群です。
どのファイルも**単体では実行しません**。各スキルの `install_*.py` が
`InstallerSpec.fragments` の順に連結して、1本のBashインストーラーを生成します。

```
install_jetracer.py / install_lerobot.py   ← 何を入れるか（データ宣言のみ）
        ↓ InstallerSpec.fragments
common/jetson_installer.py                 ← どう連結・実行するか
        ↓
common/bash/*.sh  +  <skill>/script/bash/*.sh   ← 実際のインストール手順
```

## 連結の規約

- フラグメント参照は `common:<file>` / `skill:<file>` の2種類。
  それぞれ `common/bash/` と `<skill>/script/bash/` を指す。
- 連結順は `InstallerSpec.fragments` の記述順がそのまま実行順になる。
- **各フラグメントは構文的に完結していること**（`if`/`fi`、ヒアドキュメント等を
  ファイル境界で分断しない）。分断すると生成物が `bash -n` を通らない。
- プレースホルダーは `install_*.py` の `InstallerSpec` が置換する。
  未置換のまま残っていると連結時にエラーになる。

| プレースホルダー | 意味 |
|---|---|
| `@@TARGET_ENV_DEFAULT@@` | Conda環境名の既定値 |
| `@@TMP_LABEL@@` | 一時ワークスペース名の接頭辞 |
| `@@BASHRC_LABEL@@` | `~/.bashrc` 管理ブロックのラベル |

## 標準的な連結順と各フラグメントの責務

| # | ファイル | 責務 | 主な提供物 |
|---|---|---|---|
| 1 | `<skill>:00_header.sh` | shebang とスキル名バナー | — |
| 2 | `00_prelude.sh` | strict mode / `source` 禁止ガード / ERRトラップ / `fail()` | `fail()` |
| 3 | `<skill>:10_vars.sh` | スキル固有の設定変数、`EXTRA_APT_PACKAGES` | — |
| 4 | `10_config.sh` | 共通設定変数（Conda名・並列数・各バージョン） | `TARGET_ENV` `WHEEL_DIR` `PACKAGE_VERSION` |
| 5 | `20_workspace.sh` | 一時ワークスペース / cleanupトラップ / aarch64確認 / sudoキープアライブ | `TMP` |
| 6 | `30_conda.sh` | Miniconda導入と対象Conda環境、`~/.bashrc` 自動activate | `TARGET_PREFIX` `TARGET_PYTHON` `CONDA_SH` |
| 7 | `40_jetpack.sh` | JetPack 7.2 メタパッケージの確認（不足時のみ導入） | — |
| 8 | `50_apt_deps.sh` | システム依存パッケージ（`EXTRA_APT_PACKAGES` を追加可） | — |
| 9 | `60_cuda.sh` | CUDA 13.2 / nvcc の検出と修復、PATH永続化 | `NVCC` `CUDA_HOME` `CUDA_TARGET` |
| 10 | `70_preflight.sh` | GStreamer疎通 / ツールチェーン版数 / SM 8.7カーネル実行 | — |
| 11 | `80_opencv_wheel.sh` | OpenCVカスタムWheelの取得（再利用またはビルド＋検証） | `WHEEL` `BUILD_PREFIX` |
| 12 | `85_opencv_install.sh` | Wheelの事前検証 → cv2置換 → 導入後検証 | — |
| 13 | `90_pytorch.sh` | PyTorch cu130 の導入と実機検証 | — |
| 14 | `95_constraints.sh` | 実行時constraintsファイルの生成 | `RUNTIME_CONSTRAINTS` |
| … | `<skill>:*` | スキル固有処理（依存導入・サービス設定など） | — |
| 15 | `97_usb_net.sh` | Jetson USB device-modeネットワークの恒久修復 | — |
| 16 | `98_epilogue.sh` | 完了メッセージの共通部 | — |
| 17 | `<skill>:99_summary.sh` | スキル固有の完了サマリ | — |

`97_usb_net.sh` はUSB Ethernet経由のSSHを一時切断する可能性があるため、
必ず長時間処理がすべて完了した**最後**に連結します。

## 変更時の確認手順

生成されるBashは実行せずに確認できます。

```bash
python3 jetracer-installer/script/install_jetracer.py --print-bash | bash -n
```

連結内容とフラグメントの解決結果は `--dry-run` で確認できます。

```bash
python3 jetracer-installer/script/install_jetracer.py --dry-run
```

## 注意

- OpenCV Wheelの保存先（`WHEEL_DIR`）は2スキルで共有します。
  どちらかで構築済みなら `80_opencv_wheel.sh` はビルドをスキップして再利用します。
- 失敗を許容する検査は `set +e` ではなく `if` の条件式として書きます。
  ERRトラップは `set +e` でも発火するため、条件コンテキスト（トラップ対象外）に
  置く必要があります。
