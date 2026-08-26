"""JetsonSkills インストーラー共通フレームワーク。

jetracer-installer / lerobot-installer の `install_*.py` は、このモジュールが
定義する抽象データモデル `InstallerSpec` のインスタンスを1つ提供するだけでよい。
CLIの組み立て、環境変数への変換、Bashフラグメントの連結、実行とシグナル転送は
すべて `InstallerApp` が担う。

  責務の分離
  ----------
  install_*.py   : 「何を」インストールするかのデータ（スペック）だけを宣言
  jetson_installer.py : 「どうやって」実行するかの共通ロジック
  common/bash/*.sh    : 2スキルで共有するインストール手順
  <skill>/script/bash/*.sh : スキル固有のインストール手順

  データモデル
  ------------
  InstallerSpec
    ├─ fragments : 連結するBashフラグメント参照の並び
    │              "common:<file>" = common/bash/、"skill:<file>" = script/bash/
    ├─ options   : スキル固有のCLIオプション → 環境変数のマッピング
    │              (PathOption / StrOption / IntOption / BoolOption)
    └─ 各種ラベル : Conda環境名の既定値、一時ディレクトリ名、~/.bashrcブロック名

  共通のCLIオプション（--jobs、--wheel-dir、--reuse-* 等）は
  `_common_options()` が提供するため、各スキルは差分だけを書く。
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping, Sequence

COMMON_MODULE_NAME = "jetson_installer.py"
BASH_SUBDIR = "bash"
PLACEHOLDER_PATTERN = re.compile(r"@@[A-Z_]+@@")


class FragmentError(RuntimeError):
    """Bashフラグメントの解決・連結に失敗した。"""


# ---------------------------------------------------------------------------
# CLIオプション → 環境変数 のデータモデル
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EnvOption:
    """1つのCLIオプションと、対応する環境変数の対応づけ。

    サブクラスが `add_to()` と `value_of()` を実装する。
    `value_of()` が None を返した場合、その環境変数は設定しない。
    """

    flag: str
    env: str
    help: str
    default: object = None

    @property
    def dest(self) -> str:
        return self.flag.lstrip("-").replace("-", "_")

    def add_to(self, parser: argparse.ArgumentParser) -> None:  # pragma: no cover
        raise NotImplementedError

    def value_of(self, args: argparse.Namespace) -> str | None:  # pragma: no cover
        raise NotImplementedError


@dataclass(frozen=True)
class PathOption(EnvOption):
    """パスを受け取り、展開・絶対化した文字列を環境変数へ渡す。"""

    def add_to(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            self.flag, type=Path, default=self.default, help=self.help
        )

    def value_of(self, args: argparse.Namespace) -> str | None:
        value = getattr(args, self.dest)
        if value is None:
            return None
        return str(Path(value).expanduser().resolve())


@dataclass(frozen=True)
class StrOption(EnvOption):
    def add_to(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(self.flag, default=self.default, help=self.help)

    def value_of(self, args: argparse.Namespace) -> str | None:
        value = getattr(args, self.dest)
        return None if value is None else str(value)


@dataclass(frozen=True)
class IntOption(EnvOption):
    minimum: int | None = None

    def add_to(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            self.flag, type=int, default=self.default, help=self.help
        )

    def value_of(self, args: argparse.Namespace) -> str | None:
        value = getattr(args, self.dest)
        if value is None:
            return None
        if self.minimum is not None and int(value) < self.minimum:
            raise ValueError(
                f"{self.flag} は{self.minimum}以上で指定してください: {value}"
            )
        return str(int(value))


@dataclass(frozen=True)
class BoolOption(EnvOption):
    """`--foo` / `--no-foo` を受け取り、"1" / "0" を環境変数へ渡す。"""

    def add_to(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            self.flag,
            action=argparse.BooleanOptionalAction,
            default=self.default,
            help=self.help,
        )

    def value_of(self, args: argparse.Namespace) -> str | None:
        value = getattr(args, self.dest)
        if value is None:
            return None
        return "1" if value else "0"


# ---------------------------------------------------------------------------
# インストーラーのスペック（抽象データモデル）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InstallerSpec:
    """1つのインストーラースキルを記述するデータモデル。

    name              : スキル短縮名 (例: "lerobot")。既定ラベルの元になる
    version           : インストーラーのバージョン文字列
    description       : `--help` に表示する説明
    fragments         : 連結するBashフラグメント参照の並び（順序が実行順）
    options           : スキル固有のCLIオプション（共通分は自動で追加される）
    summary_keys      : 実行前サマリに表示する環境変数名の並び
    target_env_default: Conda環境名の既定値（未指定ならnameを使う）
    tmp_label         : 一時ワークスペース名の接頭辞（未指定なら "<name>-jp72"）
    bashrc_label      : ~/.bashrc 管理ブロックのラベル（未指定ならnameを使う）
    """

    name: str
    version: str
    description: str
    fragments: Sequence[str]
    options: Sequence[EnvOption] = field(default_factory=tuple)
    summary_keys: Sequence[str] = field(default_factory=tuple)
    target_env_default: str | None = None
    tmp_label: str | None = None
    bashrc_label: str | None = None

    @property
    def conda_env(self) -> str:
        return self.target_env_default or self.name

    @property
    def workspace_label(self) -> str:
        return self.tmp_label or f"{self.name}-jp72"

    @property
    def bashrc_block(self) -> str:
        return self.bashrc_label or self.name

    @property
    def placeholders(self) -> dict[str, str]:
        return {
            "@@TARGET_ENV_DEFAULT@@": self.conda_env,
            "@@TMP_LABEL@@": self.workspace_label,
            "@@BASHRC_LABEL@@": self.bashrc_block,
        }

    @property
    def script_name(self) -> str:
        return f"install_{self.name}_v{self.version}.sh"

    @property
    def workspace_prefix(self) -> str:
        return f"{self.name}-skill-launcher."


def _common_options(spec: InstallerSpec) -> tuple[EnvOption, ...]:
    """両スキル共通のCLIオプション → 環境変数マッピング。"""
    return (
        StrOption(
            "--target-env", "TARGET_ENV", "Conda環境名", spec.conda_env
        ),
        IntOption("--jobs", "JOBS", "OpenCVビルド並列数", 2, minimum=1),
        PathOption(
            "--miniconda-dir",
            "MINICONDA_DIR",
            "Minicondaのインストール先",
            Path.home() / "miniconda",
        ),
        PathOption(
            "--wheel-dir",
            "WHEEL_DIR",
            "OpenCV Wheelとログの永続保存先",
            Path.home() / "wheels/opencv-jp72-py313-v2",
        ),
        PathOption(
            "--tmp-parent",
            "TMP_PARENT",
            "一時作業ディレクトリの親",
            Path(os.environ.get("TMPDIR", "/tmp")),
        ),
        PathOption(
            "--cuda-home-override",
            "CUDA_HOME_OVERRIDE",
            "CUDA 13.2の場所を明示（例: /usr/local/cuda-13.2）",
            None,
        ),
        BoolOption(
            "--reuse-opencv-wheel",
            "REUSE_OPENCV_WHEEL",
            "既存のCUDA+GStreamer対応OpenCV Wheelを再利用",
            True,
        ),
        BoolOption(
            "--reuse-pytorch-cu130",
            "REUSE_PYTORCH_CU130",
            "既存のPyTorch 2.10.0+cu130環境を再利用",
            True,
        ),
        StrOption(
            "--usb-net-iface",
            "USB_NET_IFACE",
            "USB gadgetネットワークinterface",
            "usb1",
        ),
        StrOption(
            "--usb-net-bridge", "USB_NET_BRIDGE", "USB gadget bridge", "l4tbr0"
        ),
        StrOption(
            "--usb-net-address",
            "USB_NET_ADDRESS",
            "Jetson側USB Ethernetアドレス",
            "192.168.55.1/24",
        ),
    )


COMMON_SUMMARY_KEYS = (
    "TARGET_ENV",
    "JOBS",
    "MINICONDA_DIR",
    "WHEEL_DIR",
    "TMP_PARENT",
    "CUDA_HOME_OVERRIDE",
    "REUSE_OPENCV_WHEEL",
    "REUSE_PYTORCH_CU130",
)


# ---------------------------------------------------------------------------
# Bashフラグメントの連結
# ---------------------------------------------------------------------------


class BashComposer:
    """Bashフラグメントを順に連結し、実行可能な1本のスクリプトを生成する。"""

    def __init__(
        self,
        *,
        common_dir: Path,
        skill_dir: Path,
        fragments: Sequence[str],
        placeholders: Mapping[str, str],
    ) -> None:
        self.common_dir = Path(common_dir)
        self.skill_dir = Path(skill_dir)
        self.fragments = tuple(fragments)
        self.placeholders = dict(placeholders)

    def resolve(self, ref: str) -> Path:
        """`"common:60_cuda.sh"` 形式の参照を実ファイルへ解決する。"""
        scope, sep, name = ref.partition(":")
        if not sep or not name:
            raise FragmentError(
                "フラグメント参照は 'common:<file>' か 'skill:<file>' の形式で"
                f"指定してください: {ref!r}"
            )
        if scope == "common":
            base = self.common_dir / BASH_SUBDIR
        elif scope == "skill":
            base = self.skill_dir / BASH_SUBDIR
        else:
            raise FragmentError(f"未知のフラグメントscopeです: {scope!r} ({ref})")

        path = base / name
        if not path.is_file():
            raise FragmentError(f"フラグメントが見つかりません: {path}")
        return path

    def resolved_fragments(self) -> list[Path]:
        return [self.resolve(ref) for ref in self.fragments]

    def compose(self) -> str:
        chunks = []
        for path in self.resolved_fragments():
            text = path.read_text(encoding="utf-8")
            chunks.append(text if text.endswith("\n") else text + "\n")

        script = "\n".join(chunks)

        for placeholder, value in self.placeholders.items():
            script = script.replace(placeholder, value)

        remaining = sorted(set(PLACEHOLDER_PATTERN.findall(script)))
        if remaining:
            raise FragmentError(f"未置換のプレースホルダーがあります: {remaining}")

        return script


# ---------------------------------------------------------------------------
# アプリケーション本体
# ---------------------------------------------------------------------------


def _env_assignment(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("--env は KEY=VALUE 形式で指定してください")
    key, val = value.split("=", 1)
    if not key or not key.replace("_", "a").isalnum() or key[0].isdigit():
        raise argparse.ArgumentTypeError(f"無効な環境変数名です: {key!r}")
    return key, val


class InstallerApp:
    """`InstallerSpec` を受け取り、CLIから実行までを駆動する。"""

    def __init__(self, spec: InstallerSpec, *, script_path: Path) -> None:
        self.spec = spec
        self.skill_dir = Path(script_path).resolve().parent
        self.common_dir = find_common_dir(self.skill_dir)
        self.options = _common_options(spec) + tuple(spec.options)

    # ----- CLI -----

    def build_parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(
            description=self.spec.description,
            formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        )
        for option in self.options:
            option.add_to(parser)

        parser.add_argument(
            "--cwd",
            type=Path,
            default=Path.home(),
            help="インストーラー実行時の作業ディレクトリ",
        )
        parser.add_argument(
            "--env",
            action="append",
            default=[],
            type=_env_assignment,
            metavar="KEY=VALUE",
            help="追加の環境変数。複数回指定可能",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="設定と実行方法だけを表示し、変更を行わない",
        )
        parser.add_argument(
            "--print-bash",
            action="store_true",
            help="生成したBashインストーラーを標準出力へ表示して終了",
        )
        return parser

    # ----- 環境変数 -----

    def build_environment(self, args: argparse.Namespace) -> dict[str, str]:
        env = os.environ.copy()
        for option in self.options:
            value = option.value_of(args)
            if value is not None:
                env[option.env] = value
        for key, value in args.env:
            env[key] = value
        return env

    # ----- 連結 -----

    def build_composer(self) -> BashComposer:
        return BashComposer(
            common_dir=self.common_dir,
            skill_dir=self.skill_dir,
            fragments=self.spec.fragments,
            placeholders=self.spec.placeholders,
        )

    def summary_keys(self) -> tuple[str, ...]:
        seen: dict[str, None] = {}
        for key in tuple(COMMON_SUMMARY_KEYS) + tuple(self.spec.summary_keys):
            seen.setdefault(key, None)
        return tuple(seen)

    def format_summary(self, env: Mapping[str, str], cwd: Path) -> str:
        lines = [f"Installer v{self.spec.version}", f"cwd={cwd}"]
        lines.extend(
            f"{key}={env[key]}" for key in self.summary_keys() if key in env
        )
        return "\n".join(lines)

    # ----- 実行 -----

    def main(self, argv: Iterable[str] | None = None) -> int:
        parser = self.build_parser()
        args = parser.parse_args(list(argv) if argv is not None else None)

        composer = self.build_composer()
        try:
            installer_bash = composer.compose()
        except FragmentError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        try:
            env = self.build_environment(args)
        except ValueError as exc:
            # オプション値の検証エラーはargparseの流儀で報告する（終了コード2）。
            parser.error(str(exc))

        if args.print_bash:
            sys.stdout.write(installer_bash)
            return 0

        cwd = args.cwd.expanduser().resolve()
        summary = self.format_summary(env, cwd)

        if args.dry_run:
            print(summary)
            print(f"共通ディレクトリ: {self.common_dir}")
            print("連結するフラグメント:")
            for path in composer.resolved_fragments():
                print(f"  - {path}")
            print("dry-run: システム変更は行っていません。")
            return 0

        try:
            return run_bash(
                installer_bash,
                env,
                cwd,
                tmp_parent=Path(env["TMP_PARENT"]),
                workspace_prefix=self.spec.workspace_prefix,
                script_name=self.spec.script_name,
                summary=summary,
            )
        except KeyboardInterrupt:
            return 130
        except (OSError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2


# ---------------------------------------------------------------------------
# ヘルパー
# ---------------------------------------------------------------------------


def find_common_dir(start: Path) -> Path:
    """`start` から上位へ辿って common/ を見つける。

    環境変数 JETSON_INSTALLER_COMMON_DIR が設定されていればそれを優先する。
    """
    override = os.environ.get("JETSON_INSTALLER_COMMON_DIR")
    if override:
        candidate = Path(override).expanduser().resolve()
        if (candidate / COMMON_MODULE_NAME).is_file():
            return candidate
        raise FragmentError(
            f"JETSON_INSTALLER_COMMON_DIR に {COMMON_MODULE_NAME} がありません: {candidate}"
        )

    for parent in Path(start).resolve().parents:
        candidate = parent / "common"
        if (candidate / COMMON_MODULE_NAME).is_file():
            return candidate

    raise FragmentError(
        "共通ディレクトリ common/ が見つかりません。\n"
        "JetsonSkillsレポジトリ全体をcloneして実行するか、"
        "JETSON_INSTALLER_COMMON_DIR で common/ の場所を指定してください。\n"
        f"探索の起点: {Path(start).resolve()}"
    )


def run(spec: InstallerSpec, script_path: Path, argv: Iterable[str] | None = None) -> int:
    """install_*.py の唯一のエントリポイント。

    `InstallerApp` の構築時に起きる設定エラー（フラグメント欠落など）も
    トレースバックではなくメッセージとして報告する。
    """
    try:
        app = InstallerApp(spec, script_path=script_path)
    except FragmentError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return app.main(argv)


def run_bash(
    installer_bash: str,
    env: Mapping[str, str],
    cwd: Path,
    *,
    tmp_parent: Path,
    workspace_prefix: str,
    script_name: str,
    summary: str | None = None,
) -> int:
    """生成したBashを一時ファイルへ書き出し、シグナル転送付きで実行する。"""
    cwd = Path(cwd).expanduser().resolve()
    if not cwd.is_dir():
        raise FileNotFoundError(f"作業ディレクトリがありません: {cwd}")

    tmp_parent = Path(tmp_parent)
    tmp_parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=workspace_prefix, dir=tmp_parent) as td:
        bash_path = Path(td) / script_name
        bash_path.write_text(installer_bash, encoding="utf-8")
        bash_path.chmod(0o755)

        if summary is not None:
            print(summary, flush=True)
        print(
            f"exec: {shlex.join(['/usr/bin/env', 'bash', str(bash_path)])}",
            flush=True,
        )

        proc = subprocess.Popen(
            ["/usr/bin/env", "bash", str(bash_path)],
            cwd=cwd,
            env=dict(env),
        )

        def forward(sig: int, _frame: object) -> None:
            if proc.poll() is None:
                proc.send_signal(sig)

        old_handlers: dict[int, object] = {}
        for sig in (signal.SIGINT, signal.SIGTERM):
            old_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, forward)

        try:
            return proc.wait()
        finally:
            for sig, handler in old_handlers.items():
                signal.signal(sig, handler)  # type: ignore[arg-type]
