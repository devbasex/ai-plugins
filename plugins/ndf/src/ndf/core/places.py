"""保存先の表（`locations`・`ndf-files`）からパスを求め、用意し、無視させる。

起点（表の列 `root`）からパスを作るのはこのモジュールだけで、呼ぶ側は保存先の名前と作業ディレクトリを渡す。起点からの相対パス
（列 `path`）は `ndf.place_paths` から引く（下の層と hook も同じものを読む）。
どの worktree のどのディレクトリから求めても、メインディレクトリに 1 つの保存先は同じパスになる。求められないときは
推測のパスを返さず `PlaceError` にする。起点は同じプロセスの中で覚える（`forget` で消す）。

用意（`prepare`）は行の形で決まる。

| 行の形 | 行うこと |
| --- | --- |
| 追跡しない | フォルダを作り、`.gitignore` が無ければ `*` を書く |
| `ignored_by` がある | 親を用意してから、自分はフォルダだけを作る |
| 追跡する・環境変数で差し替えた | フォルダを作るだけ |
| `private`（上に重ねる） | 権限を 0700 にする |

`.ndf/var/` の下の行をプロセスで初めて引くときは、前のバージョンの記録 `<git の共通ディレクトリ>/<プラグイン名>/` を
先に移す（`legacy_store`。移し元が無ければ何も作らない）。移し替えが止まれば `PlaceError("precondition")` にする。
"""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional, TypeVar
from urllib.parse import urlsplit, urlunsplit

from ndf import identity, place_paths
from ndf.adapters import git, git_layout
from ndf.contracts import facts
from ndf.core import legacy_store
from ndf.safe_read import open_regular

# 追跡しないフォルダに置く `.gitignore` の中身（中のファイルと `.gitignore` 自身を無視する）
IGNORE_ALL = "*\n"
# 機械の状態の保存先の行と、旧位置のパスを読み替える対象の行
VAR, STATE = "ndf-var", "ndf-state"
# チェックアウトの識別のファイル（表 ndf-files の行）
CHECKOUT_ID = "checkout-id"
# スプリントの文脈で、チェックアウトの識別を持つキー（作成が書き、人に聞く一覧の保存が照らす。#5300 の決定 5）
CONTEXT_CHECKOUT = "checkout_id"
# `uuid.uuid4().hex` の形。チェックアウトの識別（文脈のスキーマの checkout_id と同じ）と、人に聞く一覧の識別子が使う
UUID_HEX = re.compile(r"[0-9a-f]{32}")
# 移し替えを済ませた共通ディレクトリ
_MIGRATED: set[Path] = set()
T = TypeVar("T")


class PlaceError(Exception):
    """保存先を求められない・用意できない。`kind` は停止理由の表の語（`invalid`・`precondition`）。"""

    def __init__(self, kind: str, detail: str, paths: tuple[Path, ...] = ()):
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        self.paths = paths


def _row(table: str, row: str) -> dict[str, Any]:
    if row not in facts.ids(table):
        raise PlaceError("invalid", f"保存先の表 {table} に {row!r} が無い")
    return facts.row(table, row)


def _git_failed(cwd: Path, exc: git.GitError) -> PlaceError:
    return PlaceError("precondition", f"{cwd} から保存先を求められない: {exc}")


def _roots(cwd: Path) -> git.Roots:
    try:
        return git.repo_roots(cwd)
    except git.GitError as exc:
        raise _git_failed(cwd, exc) from None


def main_dir(cwd: Path) -> Path:
    """主 worktree の最上位（実体のパス）。"""
    try:
        return git.main_worktree_of(cwd)
    except git.GitError as exc:
        raise _git_failed(cwd, exc) from None


def layout_main_dir(cwd: Path) -> Path:
    """`main_dir` と同じメインディレクトリを、まず `.git` の配置から git を起動せずに求める（`git_layout.main_of`）。

    `cwd` から根へ向かって `.git` を持つ所を探し、その配置で求める。配置から求められないとき（git の外・管理領域を別の場所に
    置いたリポジトリなど）だけ `main_dir` で git を起動する。管理先の判定のように、毎回のコマンドで読む所が使う（PR 5508 の指摘 r1-2）。
    """
    here = Path(os.path.realpath(cwd))
    for base in (here, *here.parents):
        if (base / ".git").exists():
            found = git_layout.main_of(base)
            if found is not None:
                return Path(os.path.realpath(found))
            break
    return main_dir(cwd)


def common_dir(cwd: Path) -> Path:
    """git の共通ディレクトリ（実体のパス）。起点を求めた後は git を打ち足さない。"""
    return _roots(cwd).common


def git_dir(cwd: Path) -> Path:
    """`cwd` の worktree の git ディレクトリ（実体のパス）。前のバージョンがここへ置いたファイルを読むときに使う。"""
    return _roots(cwd).git_dir


def forget() -> None:
    """プロセスの中で覚えた起点と、移し替えを済ませた記録を消す。"""
    git.forget_roots()
    _MIGRATED.clear()


def _without_userinfo(url: str) -> str:
    """URL の userinfo（`user:token@`）を外す。トークンを DB へ残さず、トークンの入れ替えで識別を変えない。"""
    parts = urlsplit(url)
    if not parts.scheme or "@" not in parts.netloc:
        # scp の形（git@host:o/r）と userinfo の無い URL はそのまま
        return url
    return urlunsplit(parts._replace(netloc=parts.netloc.rpartition("@")[2]))


def repo_id(cwd: Path) -> str:
    """リポジトリの識別。リモート名のリモートの URL（userinfo を外す）、無ければ git の共通ディレクトリの親の絶対パス。

    git の外と、主 worktree かリモート名を決められないときは `PlaceError`（パスへ代えるのはリモートが無いときだけ）。
    """
    return repo_ids(cwd)[0]


def repo_ids(cwd: Path) -> tuple[str, Optional[str]]:
    """リポジトリの識別（`repo_id` と同じ値）と、GitHub の `<所有者>/<リポジトリ>`（GitHub のリモートでなければ None）。

    両方が要る呼び手が、同じリモートの URL を git から読み直さずに済むよう、1 回読んだ URL から両方を求める。"""
    repo = git.Git(cwd)
    try:
        remote = repo.remote()
    except git.GitError as exc:
        raise PlaceError("precondition", f"{cwd} のリポジトリの識別を求められない: {exc}") from None
    try:
        url = repo.remote_url(remote)
    except git.GitError:
        # リモートの無いリポジトリ。識別に使うだけで開かないので、`--separate-git-dir` やサブモジュールでも同じ求め方にする
        return str(common_dir(cwd).parent), None
    return _without_userinfo(url), git.repo_of_url(url)


def read_checkout_id(cwd: Path) -> Optional[str]:
    """チェックアウト（メインディレクトリ）の識別。まだ作っていなければ None。worktree からもメインディレクトリのファイルを読む。

    中身が識別の形（32 桁の 16 進）でなければ `PlaceError`（空や途中のファイルを識別として使わない）。"""
    path = file_path(CHECKOUT_ID, cwd)
    if not os.path.lexists(path):
        return None
    try:
        fd = open_regular(path)
        try:
            value = os.read(fd, 64).decode("utf-8", "replace").strip()
        finally:
            os.close(fd)
    except OSError as exc:
        raise PlaceError("precondition", f"チェックアウトの識別を読めない: {exc}", (path,)) from None
    if not UUID_HEX.fullmatch(value):
        raise PlaceError("precondition", f"チェックアウトの識別 {path} の中身が識別の形でない", (path,))
    return value


def publish_new(path: Path, data: bytes) -> bool:
    """`path` が無ければ、中身を書き終えた一時のファイルを `0600` でその名前へリンクして公開する（既にあれば上書きせず偽）。

    読み手が作りかけの空のファイルを見ないよう、名前は中身がそろってから付ける。"""
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.link(tmp, path)
        return True
    except FileExistsError:  # noqa: NDF401 ファイル: 同時に作った別の処理が先に名前を付けた。呼び手はその中身を読む
        return False
    finally:
        tmp.unlink(missing_ok=True)


def checkout_id(cwd: Path) -> str:
    """チェックアウトの識別（無作為な UUID）。無ければ、既にあれば上書きしない作り方（`0600`）で作る（#5300 の決定 5）。

    値はパスもホスト名も含まないので、別のホストの同じパスの clone とも重ならない。同時に作った別の処理があれば、その値を使う。"""
    found = read_checkout_id(cwd)
    if found is not None:
        return found
    path = prepare_file(CHECKOUT_ID, cwd)
    value = uuid.uuid4().hex
    try:
        made = publish_new(path, f"{value}\n".encode())
    except OSError as exc:
        raise PlaceError("precondition", f"チェックアウトの識別を作れない: {exc}", (path,)) from None
    return value if made else checkout_id(cwd)


def _identity() -> identity.PluginIdentity:
    """自分の定義。読めなければ `PlaceError("precondition")`。"""
    try:
        return identity.load()
    except identity.IdentityError as exc:
        raise PlaceError("precondition", str(exc)) from None


def _legacy_dir(cwd: Path) -> Path:
    """前のバージョンの記録の保存先 `<git の共通ディレクトリ>/<プラグイン名>`。"""
    name = _identity().name
    return common_dir(cwd) / name


def _ensure_migrated(cwd: Path) -> None:
    """前のバージョンの記録が残っていれば `.ndf/var/` へ移す。1 つの共通ディレクトリで 1 回だけ見る。"""
    common = common_dir(cwd)
    if common in _MIGRATED:
        return
    legacy = _legacy_dir(cwd)
    if legacy_store.pending(legacy):
        var_dir = main_dir(cwd) / relpath(VAR)
        # `prepare` は移し替えを呼ぶので、用意の部分だけを打つ
        _make(var_dir, True, False)
        try:
            legacy_store.migrate(legacy, var_dir)
        except legacy_store.LegacyError as exc:
            raise PlaceError("precondition", str(exc), exc.paths) from None
    _MIGRATED.add(common)


def legacy_pair(cwd: Path) -> legacy_store.Pair:
    """旧位置の状態の保存先と今の保存先の組（`legacy_store.relocate` に渡す）。移し替えはしない。"""
    return legacy_store.Pair(old=str(_legacy_dir(cwd) / legacy_store.STATE), new=str(main_dir(cwd) / relpath(STATE)))


def read_pair(cwd: Path) -> Optional[legacy_store.Pair]:
    """記録を読み替える処理が使う組。移し替えを先に済ませ、旧位置に目印が無ければ None。

    git の外などで組を求められないときも None。移し替えが止まったときは `PlaceError` のまま返す。
    """
    try:
        pair = legacy_pair(cwd)
    except PlaceError:  # noqa: NDF401 外部コマンド: git の外には前のバージョンの記録が無いので読み替えない
        return None
    resolve(VAR, cwd)
    return pair if legacy_store.moved(_legacy_dir(cwd)) else None


def _override(row: Mapping[str, Any], env: Mapping[str, str]) -> Optional[Path]:
    """行の環境変数に空でない値があれば、その位置。無ければ None。"""
    if "env" not in row or not env.get(row["env"]):
        return None
    return Path(env[row["env"]]).absolute()


def _origin(row: Mapping[str, Any], cwd: Path, env: Mapping[str, str]) -> Path:
    """行の起点。"""
    root = row["root"]
    if root == "repo":
        return _roots(cwd).top
    if root == "main":
        return main_dir(cwd)
    if root == "config":
        return identity.claude_config_root(env).absolute()
    if root == "state":
        return _identity().state_dir.absolute()
    raise PlaceError("precondition", f"保存先 {row['id']} は環境変数 {row['env']} の値が要る")


def resolve(name: str, cwd: Path, env: Optional[Mapping[str, str]] = None) -> Path:
    """表 `locations` の行 `name` の絶対パス。フォルダは作らない。"""
    row = _row("locations", name)
    env = os.environ if env is None else env
    override = _override(row, env)
    if override is not None:
        return override
    if name == VAR or ("ignored_by" in row and row["ignored_by"] == VAR):
        _ensure_migrated(cwd)
    return _origin(row, cwd, env) / relpath(name)


def relpath(name: str) -> str:
    """行 `name` の起点からの相対パス。起点を足さずに表示や正規表現で使う。"""
    _row("locations", name)
    return place_paths.rel(name)


def file_relpath(row: str) -> str:
    """表 `ndf-files` の行 `row` の、保存先の起点からの相対パス。"""
    _row("ndf-files", row)
    return place_paths.file_rel(row)


def file_path(row: str, cwd: Path, env: Optional[Mapping[str, str]] = None) -> Path:
    """表 `ndf-files` の行 `row` のファイルの絶対パス。"""
    found = _row("ndf-files", row)
    return resolve(found["location"], cwd, env) / found["path"]


def settings_path(row: str, cwd: Path) -> Path:
    """設定の行 `row` を読む位置。列 `main_keys` が列 `keys` をすべて含めばメインディレクトリのファイル。在るかは見ない。"""
    found = _row("ndf-files", row)
    if "main_keys" in found and set(found["keys"]) <= set(found["main_keys"]):
        return main_dir(cwd) / file_relpath(row)
    return file_path(row, cwd)


def _write_ignore_all(folder: Path) -> None:
    """`folder` に `.gitignore` が無ければ `*` を書く。既にあるもの（リンクを含む）は書き換えない。"""
    target = folder / ".gitignore"
    if os.path.lexists(target):
        return
    tmp = folder / f".gitignore.{uuid.uuid4().hex}.tmp"
    try:
        tmp.write_text(IGNORE_ALL, encoding="utf-8")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def own_ignore(folder: Path) -> Optional[Path]:
    """`folder` の `.gitignore` が、用意が置く中身のままのファイルならそのパス。無い・リンク・中身が違えば None。"""
    target = folder / ".gitignore"
    if target.is_symlink() or not target.is_file() or target.read_bytes() != IGNORE_ALL.encode():
        return None
    return target


def _make(folder: Path, ignore: bool, private: bool) -> None:
    """フォルダを作り、`ignore` なら無視させる。無視させられなければ、この呼び出しで作ったフォルダを残さない。"""
    existed = folder.is_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if private:
            os.chmod(folder, 0o700)
        if ignore:
            _write_ignore_all(folder)
    except OSError as exc:
        if not existed and folder.is_dir():
            folder.rmdir()
        raise PlaceError("precondition", f"{folder} を用意できない: {exc}", (folder,)) from None


def prepare(name: str, cwd: Path, env: Optional[Mapping[str, str]] = None) -> Path:
    """行 `name` のフォルダを作り、追跡しないものは無視させてからパスを返す。

    環境変数で差し替えた位置には `.gitignore` を書かない。利用者が指定した場所で、リポジトリの外や、ほかのリポジトリと
    共有する場所のことがあるためである。
    """
    path = resolve(name, cwd, env)
    row = _row("locations", name)
    overridden = _override(row, os.environ if env is None else env) is not None
    if not overridden and "ignored_by" in row:
        prepare(row["ignored_by"], cwd, env)
    ignore = not (overridden or row["tracked"] or "ignored_by" in row)
    _make(path, ignore, "private" in row and row["private"])
    return path


def prepare_locks(cwd: Path) -> Path:
    """ロックのファイルの保存先（行 `ndf-locks`）を用意してパスを返す。同じリポジトリの worktree のすべてが共有する。"""
    return prepare("ndf-locks", cwd)


def _add_ignore_line(folder: Path, line: str) -> None:
    """`folder` の `.gitignore` に行 `line` が無ければ末尾に足す。リンクはたどって書かない。"""
    target = folder / ".gitignore"
    for path in (folder, target):
        if path.is_symlink():
            raise PlaceError("precondition", f"{path} がシンボリックリンクなので書かない", (path,))
    try:
        before = target.read_bytes() if os.path.lexists(target) else b""
        if line.encode("utf-8") in (found.rstrip() for found in before.splitlines()):
            return
        head = b"\n" if before and not before.endswith(b"\n") else b""
        fd = os.open(target, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o666)
        try:
            os.write(fd, head + f"{line}\n".encode())
        finally:
            os.close(fd)
    except OSError as exc:
        raise PlaceError("precondition", f"{target} に行を足せない: {exc}", (target,)) from None


def prepare_file(row: str, cwd: Path, env: Optional[Mapping[str, str]] = None) -> Path:
    """行 `row` のファイルの保存先を用意してパスを返す。ファイルは作らない。

    追跡するフォルダの中の追跡しないファイルは、そのフォルダの `.gitignore` に行を足す。
    """
    found = _row("ndf-files", row)
    folder = prepare(found["location"], cwd, env)
    location = _row("locations", found["location"])
    if location["tracked"] and not found["tracked"]:
        _add_ignore_line(folder, found["path"])
    return folder / found["path"]


def relocated(value: T, pair: Optional[legacy_store.Pair]) -> T:
    """値の中の旧位置のパスを新しい位置にする。組が無ければ値をそのまま返す。"""
    return value if pair is None else legacy_store.relocate(value, pair)


def as_recorded(value: T, pair: Optional[legacy_store.Pair]) -> T:
    """`relocated` の逆向き（前のバージョンが記録の要約と名前を求めた形に戻す）。組が無ければ値をそのまま返す。"""
    return value if pair is None else legacy_store.original(value, pair)
