"""`ndf self install`・`uninstall`・`status` と、ランチャーとプラグインのランチャーの食い違いの確かめ（#5214）。

    ndf self install [--dry-run] [--no-claude-function]   # uv の tool に ndf を入れ、ndf.sh を置き、古いエントリポイントを片付ける
    ndf self uninstall [--dry-run]                         # 入れた ndf と ndf.sh・rc の 1 行を消し、古いエントリポイントを片付ける
    ndf self status                                        # 入れた ndf・ndf.sh・rc の 1 行・残っている古いエントリポイント

install と uninstall は、保存先の錠の中で、変える前の表示（標準エラー）を出してから変える。既存のファイルの中身は出さない。

ランチャー（`cli/src/ndf_cli/` のパッケージ）は入れた先へ写しが残るので、プラグインの更新で中身が変わると古いまま動く。
ランチャーが起動のたびに渡す `NDF_LAUNCHER_DIGEST`（自分のパッケージの `.py` のファイルすべてのダイジェスト）を、
プラグインの同じパッケージのダイジェストと比べる。計算はランチャーの `digest.py` の 1 か所にあり、本体はそれをパスで読んで使う。
"""

from __future__ import annotations

import argparse
import functools
import importlib
import importlib.util
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from filelock import lock_descriptor

from ndf import cli, identity
from ndf.contracts import limits, result
from ndf.domains.entry import legacy, place as places
from ndf.domains.entry.legacy import Leftover
from ndf.domains.entry.place import Owner, Place, Receipt
from ndf.domains.relay import signals

LAUNCHER_REL = Path("cli/src/ndf_cli")
# この本体と同じプラグインのランチャーの、ダイジェストの計算（標準ライブラリだけを読むモジュール）
DIGEST_MODULE = Path(__file__).resolve().parents[4] / LAUNCHER_REL / "digest.py"


@functools.cache
def _package_digest() -> Callable[[Path], str]:
    spec = importlib.util.spec_from_file_location("ndf_launcher_digest", DIGEST_MODULE)
    module = importlib.util.module_from_spec(spec)
    # 入れたプラグインのランチャーのディレクトリへ `__pycache__` を書かない（ダイジェストを計算する側が中身を変えない）
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module.package_digest


def launcher_hint(root: Path, digest: str | None, name: str, version: str) -> str | None:
    """`digest`（`_run` が環境から外した `NDF_LAUNCHER_DIGEST` の値。無ければ None）がプラグインのランチャーと違えば入れ直しの 1 行。

    `name`・`version` は、起動のときに読んだプラグインの定義の値（`PluginIdentity`）を受け取り、読み直さない。
    """
    if digest is None:
        return None
    try:
        if _package_digest()(root / LAUNCHER_REL) == digest:
            return None
    except OSError:  # noqa: NDF401 ファイル: 読めないプラグインのランチャーとは比べられないので、入れ直しの案内を出さない
        return None
    return f"{name}: 入れたランチャーがプラグイン {version} のランチャーと違う。{name} self install で入れ直す"


TOOL = cli.tool_of(__name__)
LOCK_LIMIT = "entry.self-lock"
UV_BIN_ENV = identity.env_name("uv-bin")
UV_URL = "https://docs.astral.sh/uv/getting-started/installation/"
# uv の保存先の環境変数（`uv tool install` などの子にだけ渡す）
UV_ENV = {"tool_dir": "UV_TOOL_DIR", "bin_dir": "UV_TOOL_BIN_DIR"}
EXE = identity.FIXED_WORDS["entrypoint"]
LIST_ENV = re.compile(r"^ndf-cli v\S+ \((?P<path>.+)\)$")
LIST_BIN = re.compile(r"^- ndf \((?P<path>.+)\)$")
SHARED = "この保存先は同じアカウントグループのコンテナが共有している。ほかのコンテナでも、入れ直すまで端末の ndf が動かない"
# 変える前の表示だけを出す引数の名前（`--` の後ろ）
DRY_RUN = "dry-run"
DRY_RUN_HELP = "変える前の表示だけを出し、利用者の環境を変えない"
# 表示の時点では決まらない条件（書き込み・削除の失敗、置く時に一時ファイルが受け継ぐ ACL とその確かめの失敗、読んだ後の書き換え）の注記
UNLINK_NOTE = (
    "書けなかった・消せなかったもの、置く時に ACL を受け継いだもの・受け継いだかを確かめられなかったもの、"
    "読んだ後に書き換わったものは、結果の items に kept で出る"
)


class Stop(Exception):
    """止まった結果 JSON（`result.stopped` か `result.deps_missing` で組んだもの）を持って抜ける。"""

    def __init__(self, out: dict[str, Any]) -> None:
        super().__init__(out["summary"])
        self.out = out


def _self_stop(kind: str, detail: str) -> Stop:
    return Stop(result.stopped(TOOL, kind, detail))


def _self_missing(detail: str) -> Stop:
    return Stop(result.deps_missing(TOOL, detail))


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}")
    sub = p.add_subparsers(dest="command", required=True)
    i = sub.add_parser("install", help="uv の tool に ndf を入れ、ndf.sh を置き、古いエントリポイントを片付ける")
    i.add_argument(f"--{DRY_RUN}", action="store_true", help=DRY_RUN_HELP)
    i.add_argument("--no-claude-function", action="store_true", help="ndf.sh に claude 関数を書かない")
    u = sub.add_parser("uninstall", help="入れた ndf と ndf.sh・rc の 1 行を消し、古いエントリポイントを片付ける")
    u.add_argument(f"--{DRY_RUN}", action="store_true", help=DRY_RUN_HELP)
    sub.add_parser("status", help="入れた ndf・ndf.sh・rc の 1 行・残っている古いエントリポイントを出す")
    return p


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    environ = dict(os.environ)
    try:
        if args.command == "status":
            return _self_status(environ)
        work = _Work(args, environ, Path.cwd())
        return work.run()
    except Stop as exc:
        return result.emit(exc.out)


def uv_bin(environ: Mapping[str, str]) -> str | None:
    """使う uv。`bin/ndf` が渡した `NDF_UV_BIN`、無ければ PATH の `uv`。"""
    return environ.get(UV_BIN_ENV) or shutil.which("uv")


def run_uv(
    args: Sequence[str], place: Place, environ: Mapping[str, str], python_home: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """`place` の保存先の環境変数と `python_home`（NDF の専用のディレクトリ）を足して uv を打つ。"""
    env = dict(environ)
    for field, name in UV_ENV.items():
        value = getattr(place, field)
        if value is not None:
            env[name] = str(value)
    if python_home is not None:
        env["UV_PYTHON_INSTALL_DIR"] = str(python_home)
        env["UV_PYTHON_INSTALL_BIN"] = "0"
    uv = uv_bin(environ)
    if uv is None:
        raise _self_missing(f"uv が無い。入れ方: {UV_URL}")
    return subprocess.run([uv, *args], env=env, capture_output=True, text=True, check=False)


def own_root_ok(root: Path, environ: Mapping[str, str], cwd: Path) -> bool:
    """`root` が、ランチャーの `candidates` の返す有効な導入の候補か（判定はランチャーのものをそのまま使う）。"""
    src = str(root / "cli" / "src")
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    stale = {name: sys.modules.pop(name) for name in [n for n in sys.modules if n == "ndf_cli" or n.startswith("ndf_cli.")]}
    sys.path.insert(0, src)
    sys.path_importer_cache.pop(src, None)  # 前に無かった経路の「見つからない」の記憶で読み損ねない
    try:
        found = importlib.import_module("ndf_cli.launch").candidates(environ, cwd)
    except Exception:  # noqa: BLE001, NDF401 ファイル: 読めないランチャーでは有効と確かめられないので、入れずに止める側へ倒す
        return False
    finally:
        sys.path.remove(src)
        sys.path_importer_cache.pop(src, None)
        sys.dont_write_bytecode = keep
        for name in [n for n in sys.modules if n == "ndf_cli" or n.startswith("ndf_cli.")]:
            sys.modules.pop(name)
        sys.modules.update(stale)
    real = root.resolve()
    return any(Path(r).resolve() == real for r in found)


def _uv_error(proc: subprocess.CompletedProcess[str], place: Place, rerun: str) -> str:
    """uv が失敗したことを、終了コード・実際に使った保存先・打ち直し方の固定の文で表す。

    uv の診断（標準エラー）は転記しない。uv は索引の設定値（`UV_INDEX` など）を資格情報ごと出し、その形は決まっていないので、
    伏せる処理では漏れを防げない。uv を直に打たせる案内もしない。`run_uv` が子にだけ渡す保存先が反映されず、普段の uv の
    導入物を上書き・削除しうるうえ、`ndf self` のオーナーの確かめを通らないためである。打ち直しは `rerun`（`_rerun_line` の組む、
    このプラグインの `bin/ndf` で元のサブコマンドとオプションをそのまま打つ 1 行）で、同じ確かめを通す。
    """
    where = [f"ツール {place.tool_dir or 'uv の既定'}", f"実行ファイル {place.bin_dir or 'uv の既定'}"]
    if place.python_dir is not None:
        where.append(f"Python {place.python_dir}")
    return (
        f"uv が終了コード {proc.returncode} で終わった（保存先: {'・'.join(where)}）。uv の診断は資格情報を含みうるので載せない。"
        f"ネットワークと索引の設定（UV_INDEX など）を確かめてから {rerun} を打ち直す"
    )


def _item_row(item: Leftover) -> dict[str, str]:
    return {"path": str(item.path), "action": item.action, "reason": item.reason}


class Snapshot(NamedTuple):
    """uv の直前に確かめ直す値（導入記録の状態とパス・環境の実体・各パスのオーナー）。"""

    state: str
    paths: tuple[Path, ...]
    env: tuple[int, int] | None
    owners: tuple[tuple[Path, Owner], ...]


def uv_snapshot(place: Place, receipt: Receipt, install: bool = True) -> Snapshot:
    owners = tuple((path, places.bin_owner(path, place.tool_dir, receipt)) for path in _uv_paths(place, receipt, install))
    return Snapshot(receipt.state, receipt.paths, None if receipt.entries is None else receipt.entries.env, owners)


def _uv_paths(place: Place, receipt: Receipt, install: bool) -> list[Path]:
    """uv が上書きか削除をしうる実行ファイルのパス。

    導入（`install`）は保存先の `ndf` と前の導入の記録の各パス。撤去は記録の各パスだけ（uv は記録にあるものだけを消す）。
    """
    out = [place.bin_dir / EXE] if install else []
    out += [path for path in receipt.paths if path not in out]
    return out


def recheck_uv(place: Place, before: Snapshot, install: bool = True) -> None:
    """uv の保存先の錠を待たずに取り、予告のときと同じかを確かめ直す。違えば `Stop`（precondition）。"""
    lock = place.tool_dir / ".lock"
    try:
        place.tool_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as exc:
        raise _self_stop("precondition", f"uv の保存先の錠を開けない（{lock}: {exc.strerror}）。そのパスの権限を直す") from exc
    try:
        if not lock_descriptor(fd, blocking=False):
            raise _self_stop("precondition", f"別の処理が uv の保存先（{place.tool_dir}）を使用中。終わってから打ち直す")
        now = uv_snapshot(place, places.receipt_of(place.tool_dir), install)
        if now != before:
            changed = sorted({str(p) for p, o in set(now.owners) ^ set(before.owners)} | ({"導入記録"} if now[:3] != before[:3] else set()))
            raise _self_stop("precondition", f"変える前の表示の後に変わった: {'・'.join(changed)}。打ち直す")
    finally:
        os.close(fd)


# uv の撤去を見送り、ndf-cli の環境を残したときの欠けの理由（理由の詳細は結果の要約と items の kept）
KEPT_ENV = "uv の ndf-cli の環境を残した（理由は items の kept）"
# uv の撤去を打たない、導入記録のパスのオーナーと理由（ほかの `ndf-cli`・`absent` だけなら uv に消させる）
UV_KEEP = {
    "other": "NDF が置いたものではないので uv の撤去を打たない",
    "legacy": "前のバージョンの ndf に置き換わっているので uv の撤去を打たない（古いエントリポイントの片付けの判定に任せる）",
}


# uv の撤去が失敗した後も残った、消すと予告したものの理由
UV_FAILED_LEFT = "uv tool uninstall が失敗して残った"
# uv の撤去が失敗して ndf が残ったときに、消すと予告したシェルの設定（ndf.sh・rc の 1 行）を残す理由
KEEP_SHELL = "uv の撤去が失敗して ndf が残ったので、それが使うシェルの設定を残す"


def _keep_shell(item: Leftover) -> Leftover:
    return Leftover(item.path, "kept", KEEP_SHELL) if item.action == "removed" else item


def _rerun_command() -> str:
    """撤去を打ち直すコマンドの先頭。撤去を打ったこのプラグインの `bin/ndf` の絶対パス（自分の根を自分で決める）。

    ndf.sh を消した後の新しい端末では PATH の ndf に頼れない。残した uv の環境の中の `ndf` は、NDF の導入物と
    確かめていない（導入記録が読めない・記録のパスを利用者のファイルが占める）ことがあるので案内しない。
    """
    return shlex.quote(str(identity.ROOT / "bin" / EXE))


def _rerun_line(args: argparse.Namespace) -> str:
    """元の `ndf self` を、サブコマンドとオプション（`--dry-run`・`--no-claude-function`）を保ってシェル向けに引用した 1 行。"""
    flags = [f"--{DRY_RUN}"] if args.dry_run else []
    flags += ["--no-claude-function"] if getattr(args, "no_claude_function", False) else []
    return " ".join([_rerun_command(), *map(shlex.quote, ["self", args.command, *flags])])


def _cleanup_counts(cleanup: list[Leftover]) -> str:
    """シェルの設定・古いエントリポイント・Python の片付けで、実際に消した数と残した数（一律に「片付けた」と書かない）。"""
    removed = sum(1 for item in cleanup if item.action == "removed")
    kept = sum(1 for item in cleanup if item.action == "kept")
    return f"シェルの設定・古いエントリポイント・Python は {removed} 件を消し、{kept} 件を残した（items の removed・kept）"


def _after_uv_failure(items: list[Leftover]) -> tuple[list[Leftover], list[dict[str, str]]]:
    """uv の撤去が失敗した後に、消すと予告したもののうち残ったものを `kept` に直し、欠け（gaps）にして返す。"""
    out, gaps = [], []
    for item in items:
        if item.action == "removed" and os.path.lexists(item.path):
            out.append(Leftover(item.path, "kept", UV_FAILED_LEFT))
            gaps.append({"kind": "uninstall", "name": str(item.path), "reason": UV_FAILED_LEFT})
        else:
            out.append(item)
    return out, gaps


class _Work:
    """`install`・`uninstall` の 1 回。"""

    def __init__(self, args: argparse.Namespace, environ: dict[str, str], cwd: Path) -> None:
        self.args = args
        self.environ = environ
        self.cwd = cwd
        self.place = places.self_place(environ)
        self.acl: dict[Path, places.AclSeen] = {}
        self.warnings: list[str] = []

    def run(self) -> int:
        if uv_bin(self.environ) is None:
            raise _self_missing(f"uv が無い。入れ方: {UV_URL}")
        if self.args.dry_run:
            return self.body()
        parent = self.place.lock.parent
        if not self.place.devbase:
            try:
                os.makedirs(parent, mode=0o700, exist_ok=True)
            except OSError as exc:
                raise _self_stop("config_broken", f"錠の保存先を作れない: {parent}（{exc.strerror}）") from exc
        with signals.held(self.place.lock, limits.seconds(LOCK_LIMIT)) as got:
            if not got:
                raise _self_stop("wait_timeout", f"ほかの ndf self が動いている（錠: {self.place.lock}）。終わってから打ち直す")
            return self.body()

    def body(self) -> int:
        self.resolve()
        return self.install() if self.args.command == "install" else self.uninstall()

    def resolve(self) -> None:
        """devbase でなければ、uv にツールの保存先を聞く。

        実行ファイルの保存先は導入のときだけ聞く（PATH の確かめと `ndf.sh` に使う）。撤去が消す実行ファイルは導入記録で決まる。
        """
        if self.place.tool_dir is not None:
            return
        asks = [["tool", "dir"], *([["tool", "dir", "--bin"]] if self.args.command == "install" else [])]
        found = []
        for args in asks:
            proc = run_uv(args, self.place, self.environ)
            if proc.returncode != 0 or not proc.stdout.strip():
                raise _self_missing(f"uv の保存先を聞けない: {_uv_error(proc, self.place, _rerun_line(self.args))}")
            found.append(Path(proc.stdout.strip()))
        self.place = self.place._replace(tool_dir=found[0], bin_dir=found[1] if len(found) > 1 else None)

    def on_path(self) -> bool:
        """実行ファイルの保存先が PATH にあり、それが前の導入の `ndf.sh` の足した分でないか。"""
        bin_dir = str(self.place.bin_dir)
        entries = self.environ["PATH"].split(os.pathsep) if self.environ.get("PATH") else []
        return bin_dir in entries and self.environ.get(places.SELF_PATH_ENV) != bin_dir

    def show(self, lines: list[str]) -> None:
        print("\n".join(lines), file=sys.stderr)

    def precheck_install(self) -> tuple[Receipt, Snapshot]:
        if not own_root_ok(identity.ROOT, self.environ, self.cwd):
            raise _self_stop(
                "precondition",
                f"{identity.ROOT} は有効な導入ではない（無効にした・別のプロジェクトの導入）。有効な導入のプラグインから打ち直す",
            )
        if self.place.devbase and places.dir_owner(self.place) == "other":
            raise _self_stop("precondition", f"{places.ndf_dir(self.place)} に NDF のマーカーが無い（利用者のディレクトリ）ので書かない")
        if self.place.devbase and not places.python_root_ok(self.place):
            raise _self_stop("precondition", f"{self.place.python_dir} がリンクか通常のディレクトリでないので、Python を入れない")
        if self.place.devbase and not places.python_record_ok(self.place):
            raise _self_stop(
                "precondition",
                f"{places.ndf_dir(self.place) / places.PYTHON_RECORD} が NDF の記録と確かめられない（リンク・読めない・形が違う）。"
                "前に入れた Python を追えなくなるので上書きしない。記録を確かめて直してから打ち直す",
            )
        receipt = places.receipt_of(self.place.tool_dir)
        if receipt.state == "no-receipt":
            raise _self_stop(
                "precondition", f"{self.place.tool_dir / legacy.UV_TOOL} に導入記録が無い。uv が入れ直しで何を消すか分からない"
            )
        snap = uv_snapshot(self.place, receipt)
        foreign = [str(path) for path, owner in snap.owners if owner.kind == "other"]
        if foreign:
            raise _self_stop("precondition", f"{'・'.join(foreign)} は NDF が置いたものではないので上書きしない（uv が入れ直しで消す）")
        return receipt, snap

    def replaced(self, snap: Snapshot) -> frozenset[Path]:
        """uv が `ndf-cli` のリンクで置き換える 11.x の `~/.local/bin/ndf`。"""
        old = Path(self.environ["XDG_BIN_HOME"]) if self.environ.get("XDG_BIN_HOME") else Path.home() / ".local" / "bin"
        target = self.place.bin_dir / EXE
        old_owned = any(path == target and owner.kind == "legacy" for path, owner in snap.owners)
        same = old_owned and os.path.realpath(old / EXE) == os.path.realpath(target)
        return frozenset({old / EXE}) if same else frozenset()

    def install(self) -> int:
        receipt, snap = self.precheck_install()
        claude = not self.args.no_claude_function
        on_path = self.on_path()
        replaced = self.replaced(snap)
        rc = places.write_rc(self.place, claude, on_path, False, self.acl)
        swept = legacy.sweep(self.environ, "plan", replaced, self.place.tool_dir)
        self.show(self.install_preview(snap, rc, swept, claude))
        if self.args.dry_run:
            return self.emit([*rc, *swept], "変える前の表示だけを出した（何も変えていない）", claude)
        if self.place.devbase and not places.claim_dir(self.place):
            raise _self_stop("precondition", f"{places.ndf_dir(self.place)} に NDF のマーカーが無い（利用者のディレクトリ）ので書かない")
        self.uv_install(snap)
        # 表示で足すと示した起動ファイルにだけ足す（uv の処理中に共有先が変わっても、表示の範囲を超えて追記しない）
        shown = frozenset(item.path for item in rc if item.action == "placed")
        rc = places.write_rc(self.place, claude, on_path, True, self.acl, shown)
        self.fish_warning(rc, claude, on_path)
        swept = legacy.sweep(self.environ, "apply", replaced, self.place.tool_dir)
        self.old_warning(swept)
        return self.emit([*rc, *swept], f"{self.place.bin_dir / EXE} に ndf を入れた", claude)

    def uv_install(self, snap: Snapshot) -> None:
        home = None
        if self.place.devbase:
            places.record_pythons(self.place)
            try:
                home = places.begin_pythons(self.place)
            except (places.ForeignPythonDir, places.BrokenPythonRecord) as exc:
                raise _self_stop("precondition", f"{exc}。Python を入れずに止まる") from exc
        try:
            recheck_uv(self.place, snap)
            args = ["tool", "install", "--force", *(["--managed-python"] if self.place.devbase else []), str(identity.ROOT / "cli")]
            proc = run_uv(args, self.place, self.environ, home)
        finally:
            if self.place.devbase:
                places.record_pythons(self.place)
        if proc.returncode != 0:
            raise _self_missing(f"uv tool install が失敗した: {_uv_error(proc, self.place, _rerun_line(self.args))}")

    def install_preview(self, snap: Snapshot, rc: list[Leftover], swept: list[Leftover], claude: bool) -> list[str]:
        lines = [
            f"ndf self install: ツール {self.place.tool_dir}・実行ファイル {self.place.bin_dir}・Python {self.place.python_dir or 'uv の既定'}"
        ]
        lines += [f"uv が入れ直しで上書きか削除をする: {path}（{owner.kind}）" for path, owner in snap.owners]
        for item in rc:
            lines.append(f"{item.action}: {item.path}（{item.reason}）")
            if item.path == self.place.rc_file and item.action == "placed":
                lines += ["--- 置く ndf.sh の中身 ---", places.rc_body(self.place.bin_dir, claude).rstrip("\n"), "---"]
        lines += [f"{item.action}: {item.path}（{item.reason}）" for item in swept]
        return [*lines, UNLINK_NOTE]

    def fish_warning(self, rc: list[Leftover], claude: bool, on_path: bool) -> None:
        if self.place.devbase or self.place.shell_rcs or (not claude and on_path):
            return
        self.warnings.append(
            f"今のシェルは ndf.sh を読めないので書かなかった。{self.place.bin_dir} をそのシェルの方法で PATH に足すか、"
            f"{self.place.bin_dir / EXE} を絶対パスで打つ。claude 関数は使えないので ndf relay run で起動する"
        )

    def old_warning(self, swept: list[Leftover]) -> None:
        copy = legacy.copy_name()
        if any(item.action == "removed" and item.path.name == copy for item in swept):
            self.warnings.append(
                f"{copy} を消した。同じアカウントグループの入れ直していないほかのコンテナでは端末の ndf・ndf-relay が止まるので、各コンテナで導入の 1 行を打つ"
            )

    def emit(
        self, items: list[Leftover], summary: str, claude: bool | None = None, ndf_path: Path | None = None, gaps: list | None = None
    ) -> int:
        """結果 JSON を出す。`ndf_path` を省けば実行ファイルの保存先の `ndf`。`gaps` があれば撤去が終わらなかった（incomplete）。"""
        ndf = ndf_path if ndf_path is not None else (self.place.bin_dir / EXE if self.place.bin_dir is not None else None)
        metrics: dict[str, Any] = {"dry_run": bool(self.args.dry_run), **({"ndf_path": str(ndf)} if ndf is not None else {})}
        if claude is not None:
            metrics["claude_function"] = claude and any(i.path == self.place.rc_file and i.action == "placed" for i in items)
        rows = [_item_row(i) for i in items]
        if gaps:
            return result.emit(result.stopped(TOOL, "incomplete", summary, items=rows, metrics=metrics, warnings=self.warnings, gaps=gaps))
        return result.emit(result.result(TOOL, result.OK, summary, items=rows, metrics=metrics, warnings=self.warnings))

    def uninstall(self) -> int:
        touch = self.uninstall_touch()
        receipt = places.receipt_of(self.place.tool_dir)
        snap = uv_snapshot(self.place, receipt, install=False)
        ndf_path = receipt.paths[0] if receipt.paths else None
        items, run = self.uninstall_plan(touch, receipt, snap)
        gone = run or receipt.state == "no-env"
        pythons = self.place.devbase and touch
        planned, rc = self.uninstall_preview(items, gone, pythons)
        if self.args.dry_run:
            return self.emit(planned, "変える前の表示だけを出した（何も変えていない）", ndf_path=ndf_path)
        # uv の撤去を見送って環境を残したときは、ndf.sh・rc の 1 行・古いエントリポイントの片付けは続け、部分完了で返す
        kept_env = touch and not run and receipt.state != "no-env"
        gaps = [{"kind": "uninstall", "name": str(self.place.tool_dir / legacy.UV_TOOL), "reason": KEPT_ENV}] if kept_env else []
        if run:
            gone, items, gaps = self.uv_removal(snap, items)
        rc, remained = self.shell_removal(rc, items)
        swept = legacy.sweep(self.environ, "apply", tool_dir=self.place.tool_dir)
        self.old_warning(swept)
        items, left = _recheck_blockers(snap, items) if kept_env else (items, [])
        py = self.python_removal(pythons, True, gone)
        self.keep_shared_lock(items)
        cleanup = [*rc, *swept, *py]
        done = [*items, *cleanup]
        if gaps:
            why = "failed" if run else receipt.state
            summary = self.partial_summary(why, cleanup, left, remained)
            return self.emit(done, summary, ndf_path=ndf_path, gaps=gaps)
        return self.emit(done, f"入れた ndf を外した。{_cleanup_counts(cleanup)}", ndf_path=ndf_path)

    def uninstall_touch(self) -> bool:
        """`.ndf` の下に触れてよいか（devbase では NDF のマーカーがあるときだけ）。触れて変えるなら、先に Python の記録を取る。"""
        touch = not self.place.devbase or places.dir_owner(self.place) == places.OWNED
        if self.place.devbase and touch and not self.args.dry_run:
            places.record_pythons(self.place)
        return touch

    def uninstall_preview(self, items: list[Leftover], gone: bool, pythons: bool) -> tuple[list[Leftover], list[Leftover]]:
        """変える前に、消すものと残すものの予告を出す。予告の全体と、外す予定の ndf.sh・rc の 1 行を返す。"""
        rc = places.remove_rc(self.place, False, self.acl)
        swept = legacy.sweep(self.environ, "plan", tool_dir=self.place.tool_dir)
        py = self.python_removal(pythons, False, gone)
        planned = [*items, *rc, *swept, *py]
        self.show([f"ndf self uninstall: {item.action}: {item.path}（{item.reason}）" for item in planned] + [UNLINK_NOTE])
        return planned, rc

    def shell_removal(self, rc: list[Leftover], items: list[Leftover]) -> tuple[list[Leftover], bool]:
        """ndf.sh・rc の 1 行を外す。uv の撤去が失敗して導入が残ったら、それが使うので外さない（撤去を確かめてから外す）。"""
        remained = any(item.action == "kept" and item.reason == UV_FAILED_LEFT for item in items)
        return ([_keep_shell(item) for item in rc] if remained else places.remove_rc(self.place, True, self.acl)), remained

    def python_removal(self, pythons: bool, apply: bool, gone: bool) -> list[Leftover]:
        """NDF が入れた Python の片付け（`pythons` が偽なら何もしない）。`apply` が偽なら予告だけ。"""
        return places.drop_pythons(self.place, apply, gone) if pythons else []

    def keep_shared_lock(self, items: list[Leftover]) -> None:
        """devbase では、ほかのコンテナとの排他に使うロックを残したと `items` に足し、共有の注意を出す。"""
        if self.place.devbase:
            self.warnings.append(SHARED)
            items.append(Leftover(self.place.lock, "kept", "ほかのコンテナとの排他に使うので残す"))

    def uv_removal(self, snap: Snapshot, items: list[Leftover]) -> tuple[bool, list[Leftover], list[dict]]:
        """uv の撤去を打つ。消せたか・失敗で残ったものを直した予告・撤去が終わらなかった項目（gaps）を返す。"""
        if self.uv_uninstall(snap):
            return True, items, []
        items, gaps = _after_uv_failure(items)
        gaps = gaps or [{"kind": "uninstall", "name": "uv tool uninstall", "reason": "失敗した（消すと予告したものは残っていない）"}]
        return False, items, gaps

    def partial_summary(self, why: str, cleanup: list[Leftover], left: list[tuple[Path, str]], remained: bool) -> str:
        """uv の環境を残した撤去の要約。残した理由・実際に消した数と残した数・絶対パスでの打ち直し方を組む。

        `why` は `failed`（uv tool uninstall が失敗）・`no-receipt`（導入記録が読めない）・`ok`（記録の実行ファイルが撤去を妨げた）。
        `left` は片付けの後もまだある、撤去を妨げたパスとオーナー。`remained` は uv の失敗の後に撤去の対象が実際に残ったか。
        """
        env = self.place.tool_dir / legacy.UV_TOOL
        rerun = f"{_rerun_command()} self uninstall"
        middle = _cleanup_counts(cleanup)
        if why == "failed":
            head = "uv tool uninstall が失敗し、" + (
                "消すと予告したもののうち items の kept のものが残った" if remained else "消すと予告したものは残っていないことを確かめた"
            )
            return f"{head}。{middle}。原因を直してから {rerun} を打ち直す"
        if why == "no-receipt":
            # 記録が読めないまま環境を動かすと、uv が記録の実行ファイルを消せず、環境を指すリンクが残る
            head = f"導入記録（{env / 'uv-receipt.toml'}）が読めないので、uv の ndf-cli の環境（{env}）を残した"
            return f"{head}。{middle}。環境は動かさず、導入記録を確かめて直してから {rerun} を打ち直す"
        head = f"導入記録にある実行ファイルに NDF の uv の導入物でないものがあったので、uv の ndf-cli の環境（{env}）を残した"
        return f"{head}。{middle}。{self.blocker_steps(left, cleanup, rerun)}"

    def blocker_steps(self, left: list[tuple[Path, str]], cleanup: list[Leftover], rerun: str) -> str:
        """撤去を妨げて片付けの後も残ったパスごとの、打ち直す前の作業。前のバージョンの ndf は一律に動かさせない。"""
        if not left:
            return f"撤去を妨げていたファイルは古いエントリポイントの片付けで消えたので、{rerun} を打ち直す"
        swept_kept = {item.path for item in cleanup if item.action == "kept"}
        steps = []
        for path, kind in left:
            if kind == "other":
                steps.append(f"{path} は NDF が置いたものではない。別の場所へ動かす")
            elif path in swept_kept:
                steps.append(f"{path}（前のバージョンの ndf）は古いエントリポイントの片付けが残した。items の kept の理由を解く")
            else:
                steps.append(
                    f"{path}（前のバージョンの ndf）は古いエントリポイントの片付けの対象外の場所にある。使っていないことを確かめてから動かす"
                )
        return f"{'。'.join(steps)}。その後 {rerun} を打ち直す"

    def uninstall_plan(self, touch: bool, receipt: Receipt, snap: Snapshot) -> tuple[list[Leftover], bool]:
        """uv の撤去を打つか。打たないときは、その理由を `kept` で返す。"""
        env = self.place.tool_dir / legacy.UV_TOOL
        if not touch:
            return [Leftover(places.ndf_dir(self.place), "kept", "NDF のマーカーが無いので .ndf の下に触れない")], False
        if receipt.state == "no-env":
            return [], False
        if receipt.state == "no-receipt":
            return [Leftover(env, "kept", "導入記録が無いので撤去しない")], False
        # 記録の各パスが今回の uv の導入物（ndf-cli）か無いときだけ uv に消させる。前のバージョンのスクリプトは、依存を確かめる
        # 古いエントリポイントの片付け（legacy.sweep）に任せ、uv には消させない
        blocked = [Leftover(path, "kept", UV_KEEP[o.kind]) for path, o in snap.owners if o.kind in UV_KEEP]
        if blocked:
            return [Leftover(env, "kept", "導入記録のパスに NDF の uv の導入物でないものがあるので撤去しない"), *blocked], False
        return [
            Leftover(env, "removed", "uv tool uninstall で消す"),
            *(Leftover(p, "removed", "uv が消す（ndf-cli）") for p, o in snap.owners if o.kind == "ndf-cli"),
        ], True

    def uv_uninstall(self, snap: Snapshot) -> bool:
        recheck_uv(self.place, snap, install=False)
        proc = run_uv(["tool", "uninstall", legacy.UV_TOOL], self.place, self.environ)
        if proc.returncode != 0:
            self.warnings.append(f"uv tool uninstall が失敗した: {_uv_error(proc, self.place, _rerun_line(self.args))}")
        return proc.returncode == 0


def _recheck_blockers(snap: Snapshot, items: list[Leftover]) -> tuple[list[Leftover], list[tuple[Path, str]]]:
    """uv の撤去を妨げたパスを片付けの後に確かめ直す。片付けで消えたものは予告の kept を外し、残ったものだけを案内に返す。"""
    blockers = [(path, o.kind) for path, o in snap.owners if o.kind in UV_KEEP]
    left = [(path, kind) for path, kind in blockers if os.path.lexists(path)]
    cleared = {path for path, _ in blockers} - {path for path, _ in left}
    return [item for item in items if not (item.action == "kept" and item.path in cleared)], left


def _self_status(environ: dict[str, str]) -> int:
    """入れた ndf・ndf.sh・rc の 1 行・古いエントリポイントの状態。uv は `tool list --show-paths` の 1 回だけ打つ。

    devbase で `.ndf` が NDF のものと確かめられなければ uv を打たない（uv は保存先に `.lock` を作る）。`.ndf` が無いか空なら
    ndf は入っていない。利用者のディレクトリなら ndf の行を出さず、確かめられる ndf.sh・rc の 1 行・古いエントリポイントだけを出す。
    """
    place = places.self_place(environ)
    warnings: list[str] = []
    owner = places.dir_owner(place) if place.devbase else places.OWNED
    if owner != places.OWNED:
        items = [] if owner == "other" else [_ndf_state(None, None)]
        if owner == "other":
            warnings.append(
                f"{places.ndf_dir(place)} に NDF のマーカーが無い（利用者のディレクトリ）ので、uv を打たず ndf の状態を出さない"
            )
        items += _sh_state(place)
        items += legacy.sweep(environ, "status")
        return _status_result(items, warnings)
    proc = run_uv(["tool", "list", "--show-paths"], place, environ)
    env_path = bin_path = None
    if proc.returncode != 0:
        warnings.append(f"uv tool list が終了コード {proc.returncode} で失敗した")
    else:
        env_path, bin_path = _listed_ndf(proc.stdout)
    items = [_ndf_state(env_path, bin_path)] if proc.returncode == 0 else []
    items += _sh_state(place)
    tool_dir = env_path.parent if env_path is not None else (place.tool_dir if proc.returncode != 0 else None)
    items += legacy.sweep(environ, "status", tool_dir=tool_dir)
    return _status_result(items, warnings)


def _listed_ndf(listing: str) -> tuple[Path | None, Path | None]:
    """`uv tool list --show-paths` の、`ndf-cli` の環境のパスと、その見出しから次の見出しまでの `- ndf` の登録先。"""
    env_path = bin_path = None
    in_ndf = False
    for row in (r.strip() for r in listing.splitlines()):
        if not row.startswith("- "):  # ツールの見出し。所属をこの見出しで決め直す
            env_m = LIST_ENV.match(row)
            in_ndf = env_m is not None
            env_path = Path(env_m["path"]) if env_m else env_path
        elif in_ndf and bin_path is None and (bin_m := LIST_BIN.match(row)):
            bin_path = Path(bin_m["path"])
    return env_path, bin_path


def _status_result(items: list[Leftover], warnings: list[str]) -> int:
    summary = f"{EXE}: {items[0].action}" if items and items[0].path.name == EXE else "ndf の状態を確かめられない"
    return result.emit(result.result(TOOL, result.OK, summary, items=[_item_row(i) for i in items], warnings=warnings))


def _ndf_state(env_path: Path | None, bin_path: Path | None) -> Leftover:
    if env_path is None or bin_path is None:
        return Leftover(Path(EXE), "absent", "uv の tool に ndf-cli が無い")
    try:
        target = Path(os.path.join(bin_path.parent, os.readlink(bin_path)))
    except OSError:
        return Leftover(bin_path, "absent", "導入記録にあるが、ndf-cli を指すリンクが無い")
    ok = os.path.realpath(target) == os.path.realpath(env_path / "bin" / EXE) and target.exists()
    return Leftover(bin_path, "present" if ok else "absent", "ndf-cli の ndf" if ok else "別の先を指す")


def _sh_state(place: Place) -> list[Leftover]:
    out = []
    if os.path.lexists(place.rc_file):
        state, _ = places.ndf_sh_state(place)
        text = places.read_text(place.rc_file)
        fn = text is not None and places.FUNCTION_LINES[0] in text
        out.append(Leftover(place.rc_file, "present", f"{state}・claude 関数{'あり' if fn else 'なし'}"))
    else:
        out.append(Leftover(place.rc_file, "absent", "ndf.sh が無い"))
    line = places.rc_line(place.rc_file)
    for rc in place.shell_rcs:
        text = places.read_text(Path(os.path.realpath(rc)))
        has = text is not None and line in text.splitlines()
        out.append(Leftover(rc, "present" if has else "absent", "rc の 1 行"))
    return out
