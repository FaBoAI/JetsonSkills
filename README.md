# FaBo Jetson Agent Skills

JetPack 7.2 / Jetson Orin 向けのインストーラースキル集です。

## 各種Agents Skills

- **lerobot-installer** — LeRobot 0.6.0 実行環境の導入
- **jetracer-installer** — FaBo JetRacer (FaBoPlatform/jetracer jetpack7.2) 実行環境の導入

## 構成

2つのスキルは共通基盤（Miniconda Python 3.13 / JetPack 7.2確認 / CUDA 13.2 /
CUDA+GStreamer対応OpenCVカスタムWheel / PyTorch cu130 / USB device-modeネットワーク）を
`common/` で**共有**しています。片方だけを修正してもう片方が取り残されることはありません。

```
JetsonSkills/
├── common/
│   ├── jetson_installer.py   共通フレームワーク（CLI組み立て・連結・実行）
│   └── bash/                 共有インストール手順（README.md に連結規約）
├── jetracer-installer/
│   ├── SKILL.md
│   └── script/
│       ├── install_jetracer.py   入口。InstallerSpecを宣言するだけ
│       └── bash/                 JetRacer固有のインストール手順
└── lerobot-installer/
    ├── SKILL.md
    └── script/
        ├── install_lerobot.py    入口。InstallerSpecを宣言するだけ
        └── bash/                 LeRobot固有のインストール手順
```

インストーラーは3層に分離しています。

| 層 | 場所 | 責務 |
|---|---|---|
| データ宣言 | `install_*.py` の `SPEC` | 何を入れるか（バージョン・オプション・フラグメントの順序） |
| 共通ロジック | `common/jetson_installer.py` | CLIの組み立て、環境変数への変換、Bashの連結・実行 |
| インストール手順 | `common/bash/`, `<skill>/script/bash/` | 実際の処理をフラグメント単位で分割 |

変更したい関心事のファイルだけを開けば済むようになっています。詳細は
各 `SKILL.md` の「ディレクトリ構成とメンテナンス方針」と
[`common/bash/README.md`](common/bash/README.md) を参照してください。

## 使い方

各スキルディレクトリで実行します。実行前に必ず `--dry-run` で設定を確認してください。

```bash
python3 jetracer-installer/script/install_jetracer.py --dry-run
```

生成されるBashは実行せずに確認できます。

```bash
python3 jetracer-installer/script/install_jetracer.py --print-bash | bash -n
```

いずれのインストーラーもシステムを変更します（apt、Conda環境、`~/.bashrc`、
systemdサービス、udevルール等）。実行前に各 `SKILL.md` の「重要な副作用」を
確認してください。

`common/` はレポジトリ全体をcloneしていれば自動で見つかります。別の場所へ配置する
場合は環境変数 `JETSON_INSTALLER_COMMON_DIR` で指定してください。
