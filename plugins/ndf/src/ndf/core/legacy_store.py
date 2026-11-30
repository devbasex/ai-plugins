"""前のバージョンの記録 `<git の共通ディレクトリ>/ndf/` を `.ndf/var/` へ移し、記録が持つ旧位置のパスを読み替える（#4244）。

呼ぶのは保存先を求めるモジュール（`ndf.core.places`）だけで、旧位置と移し先は引数で受け取る。

- 対象（`TARGETS`）ごとに、一時の名前へのコピー・移し元との中身の比べ・最終の名前への `rename`・移し元の削除用の名前への
  `rename`・削除の順で移す。最終の名前を持つのは、比べを通った中身だけである
- `state/` の外の 3 つは、前のバージョンが旧 `state.lock` を取らずに書く。コピーの前に移し元を作業用の名前へ `rename` して
  書き込み先から切り離す。割り当て表は、前のバージョンが書き換えに使う `.lock` の排他も持つ
- 一時・作業用・削除用の名前を消す・コピーする・`rename` するのは、旧 `state.lock` の排他を持つ間だけである。
  中身を比べずに消すのは、一時の名前と削除用の名前だけである
- `state/` を移した後の旧位置には、前のバージョンが開けない目印（番号 `MOVED_FORMAT` の `format.json`）だけを残す
- 途中の実行が持つ旧位置の絶対パスは、記録を書き換えず、使うときに `relocate` で読み替える
"""

from __future__ import annotations

import copy
import hashlib
import itertools
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from ndf.core import durable_locks as locks
from ndf.core import durable_sweep as sweeping
from ndf.identity import FORMAT_FILE

T = TypeVar("T")

# 旧位置の名前。定数 1 つずつの代入にしないのは、検査 const-fact が同じ文字列の別の語彙（`state` など）と同じ事実に数えるため。
# DB の名前は上の層（`progress.store`）が持ち、core からは読めない。`state/` の直下の、NDF が開いて使うステートマシンの DB である
STATE, REGISTRY, TRASH, PROGRESS_DB = "state", "worktree-registry.json", "worktree-trash", "progress.sqlite"
# 移す対象（旧位置の直下の名前。移し先でも同じ名前）
TARGETS = (STATE, REGISTRY, TRASH, "release-record")
# コピーの途中の一時の名前、書き込み先から切り離した移し元の作業用の名前、比べを通った後の移し元の削除用の名前の接尾辞
MIGRATING, MOVING, REMOVING = ".migrating", ".moving", ".removing"
# 旧位置に残す目印の番号。前のバージョンの保存先の番号より大きい固定の値で、前のバージョンは開かずに止まる
MOVED_FORMAT = 100
MOVED_KEY = "moved_to"
# 名前に使う文字。パスの後ろにこれが続けば別の名前（`state.lock` など）なので読み替えない
_NAME_CHAR = r"[A-Za-z0-9_.\-]"


class LegacyError(Exception):
    """移し替えが止まった。移し元は残っている。`paths` は関わったパス。"""

    def __init__(self, message: str, paths: tuple[Path, ...] = ()) -> None:
        super().__init__(message)
        self.paths = paths


@dataclass(frozen=True)
class Pair:
    """読み替えの組。旧位置と新しい位置の、実体の絶対パス。"""

    old: str
    new: str


# --- 移し替え -------------------------------------------------------------------------------


def moved(legacy: Path) -> bool:
    """旧位置に移し替えの目印があるか。読めない `format.json` は目印とみなさない。"""
    try:
        body = json.loads((legacy / STATE / FORMAT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 無い・読めない format.json は目印が無いとして扱う
        return False
    return isinstance(body, dict) and bool(body.get(MOVED_KEY))


def pending(legacy: Path) -> bool:
    """移し替えが要るか（移し元か、中断の残りがある）。何も作らず、何も消さない。"""
    return any(
        _has_source(legacy, name) or any(os.path.lexists(legacy / f"{name}{suffix}") for suffix in (MOVING, REMOVING)) for name in TARGETS
    )


def migrate(legacy: Path, var_dir: Path) -> tuple[str, ...]:
    """旧位置 `legacy` の対象を用意の済んだ `var_dir` へ移し、移した対象の名前を返す。要らなければ何もしない。

    旧 `state.lock` の排他を上限まで待って取り、終わるまで持つ。取れない・比べに通らない・移し元と移し先の中身が違う・
    ファイルの操作に失敗したときは `LegacyError` で、移し元は残る。
    """
    if not pending(legacy):
        return ()
    with _as_legacy_error(legacy):
        with locks.exclusive_lock(locks.store_lock_path(legacy / STATE)):
            _sweep(legacy, var_dir)
            done = tuple(name for name in TARGETS if _migrate_target(legacy, var_dir, name))
    if done:
        print(f"ndf places: 前のバージョンの記録（{legacy}）を移した: {', '.join(done)} → {var_dir}", file=sys.stderr)
    return done


@contextmanager
def _as_legacy_error(source: Path) -> Iterator[None]:
    """排他・ファイル・SQLite の失敗を、関わったパスを持つ `LegacyError` にする。"""
    try:
        yield
    except locks.StoreStopped as exc:
        raise LegacyError(f"前のバージョンの記録を移せない: {exc}", exc.paths) from exc
    except (OSError, sqlite3.Error) as exc:
        raise LegacyError(f"前のバージョンの記録を移せない: {source}: {exc}", (source,)) from exc


def _has_source(legacy: Path, name: str) -> bool:
    """移し元があるか。`state/` は、目印だけ（と空）を移し元とみなさない。"""
    path = legacy / name
    if name != STATE or path.is_symlink() or not path.is_dir():
        return os.path.lexists(path)
    entries = os.listdir(path)
    return bool(entries) and not (entries == [FORMAT_FILE] and moved(legacy))


def _sweep(legacy: Path, var_dir: Path) -> None:
    """前に止まったプロセスの残り（一時の名前と削除用の名前）を消す。排他を持つ間にだけ呼ぶ。

    作業用の名前は比べを通っていないので消さず、`_move_detached` が移し元として続きを行う。
    """
    for name in TARGETS:
        _remove(var_dir / f"{name}{MIGRATING}")
    # 削除用の名前は比べと最終の名前への付け替えが済んだ後にしか付かないので、目印を書いてから中身を比べずに消す
    if os.path.lexists(legacy / f"{STATE}{REMOVING}") and not moved(legacy):
        _write_marker(legacy, var_dir)
    for name in TARGETS:
        _remove(legacy / f"{name}{REMOVING}")


def _migrate_target(legacy: Path, var_dir: Path, name: str) -> bool:
    """対象 1 つを移す。移し元が無ければ偽。"""
    source = legacy / name
    with _as_legacy_error(source):
        if name != STATE:
            return _move_detached(legacy, var_dir, name)
        # `state/` の書き手は旧 `state.lock` を共有で持つので、排他の下では切り離さずに移せる
        if not _has_source(legacy, name):
            return False
        target = var_dir / name
        _settle(source, source, target, name)
        _drop_source(legacy, var_dir, source, name)
    return True


def _move_detached(legacy: Path, var_dir: Path, name: str) -> bool:
    """移し元を作業用の名前へ切り離してから移す。前に止まって残った作業用の名前があれば、先にそれを移す。

    切り離した後に前のバージョンが旧位置へ書いたものは移し元の名前に残り、移し先と違えば止まって両方が残る。
    """
    source, held = legacy / name, legacy / f"{name}{MOVING}"
    if not (os.path.lexists(source) or os.path.lexists(held)):
        return False
    # 割り当て表の読み・書き換え・置き換えの途中で切り離さない
    writers = locks.file_run_lock(legacy / f"{name}.lock", wait=True) if name == REGISTRY else nullcontext()
    with writers:
        if os.path.lexists(held):
            _move_held(legacy, var_dir, name)
        if os.path.lexists(source):
            os.rename(source, held)
            _move_held(legacy, var_dir, name)
    return True


def _move_held(legacy: Path, var_dir: Path, name: str) -> None:
    """作業用の名前の移し元を移す。失敗すれば、移し元の名前が空いていれば戻す。"""
    source, held = legacy / name, legacy / f"{name}{MOVING}"
    try:
        _settle(held, source, var_dir / name, name)
    except (OSError, sqlite3.Error, LegacyError) as exc:
        if os.path.lexists(source):
            raise LegacyError(
                f"{exc}（{source} が作り直されていたので、ここでの移し元は {held} に残した）", (source, held, var_dir / name)
            ) from exc
        os.rename(held, source)
        raise
    _drop_source(legacy, var_dir, held, name)


def _settle(actual: Path, source: Path, target: Path, name: str) -> None:
    """移し元の中身を移し先にそろえる。`actual` は今の移し元のパス、`source` は知らせる文に出す移し元の名前。"""
    if not os.path.lexists(target):
        _copy_verified(actual, source, target, name)
    # 最終の名前への付け替えの後に止まった状態は、中身が同じなので移し元の削除から続ける
    elif (differs := _difference(actual, target, name)) is not None:
        raise LegacyError(
            f"移し元と移し先の中身が違う（{differs}）。別々の記録が入っていることがあるので、どちらも丸ごと消さない。"
            f"{_merge_steps(name)}: 移し元 {source}、移し先 {target}",
            (source, target),
        )


def _merge_steps(name: str) -> str:
    """移し元と移し先の中身が違うときに、どちらの記録も失わずに打ち直せるようにする手順。"""
    if name == STATE:
        return (
            "移し元と移し先の両方を別の場所へバックアップする。ステートマシンの DB は 2 つを合わせられないので、"
            "使う方を移し先に置き、移し元を消して打ち直す。バックアップは消さない"
        )
    if name == REGISTRY:
        return (
            "両方を別の場所へバックアップする。行を合わせる前に、未解放か公開中の行の slot が移し元と移し先の別の行で重ならないかを"
            "確かめる。重なる場合は、片方の環境を止めて割り当てを解放する（released_at を書き、公開も閉じて expose.closed_at を書く）。"
            "その後、移し元にだけある割り当ての行を移し先へ足し、同じ id の行は移し元の内容にして、移し元を消して打ち直す"
        )
    return (
        "移し元にだけあるファイルは移し先の同じ相対パスへ移し、中身が同じファイルは移し元の方を消す。"
        "中身が違うファイルは両方を別の場所へバックアップしてから移し先で合わせ、移し元の方を消す。"
        "移し元が空になったら、移し元のディレクトリを消して打ち直す"
    )


def _copy_verified(actual: Path, source: Path, target: Path, name: str) -> None:
    """一時の名前へコピーし、移し元と比べて、同じなら最終の名前にする。失敗すれば一時の名前のコピーを消す。"""
    tmp = target.with_name(f"{name}{MIGRATING}")
    try:
        _copy(actual, tmp, name)
        differs = _difference(actual, tmp, name)
        if differs is not None:
            raise LegacyError(f"コピーが移し元と違う（{differs}）: {source}", (source,))
        # コピーは移し元の権限を引き継ぐので、退避した worktree（`.env` などが入る）は利用者本人だけにする
        if name == TRASH and tmp.is_dir() and not tmp.is_symlink():
            os.chmod(tmp, 0o700)
        os.rename(tmp, target)
    except (OSError, sqlite3.Error, LegacyError):
        _remove(tmp)
        raise


def _live_databases(source: Path, name: str) -> list[str]:
    """backup API で写す DB の、`state/` からの相対パス。ほかの対象には無い。"""
    if name != STATE:
        return []
    found = [source / PROGRESS_DB, *sorted((source / sweeping.DBOS_DIR).glob(f"*{sweeping.DB_SUFFIX}"))]
    return [path.relative_to(source).as_posix() for path in found if path.is_file() and not path.is_symlink()]


def _with_side_files(databases: list[str]) -> set[str]:
    """DB の本体と付随のファイル。中身は backup API が本体へ入れるので、名前では写さず比べない。"""
    return {f"{database}{suffix}" for database in databases for suffix in ("", *sweeping.SIDE_SUFFIXES)}


def _copy(source: Path, target: Path, name: str) -> None:
    """リンクはリンクのまま、開いて使う DB は backup API で、ほかのファイルは名前で除かずにそのまま写す。"""
    if source.is_symlink() or not source.is_dir():
        shutil.copy2(source, target, follow_symlinks=False)
        return
    databases = _live_databases(source, name)
    excluded = _with_side_files(databases)

    def ignore(directory: str, names: list[str]) -> list[str]:
        return [n for n in names if (Path(directory) / n).relative_to(source).as_posix() in excluded]

    shutil.copytree(source, target, symlinks=True, ignore=ignore if excluded else None)
    for database in databases:
        _copy_database(source / database, target / database)


@contextmanager
def _open_readonly(path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        yield conn
    finally:
        conn.close()


def _copy_database(source: Path, target: Path) -> None:
    # 利用者本人だけの権限で作ってから書き、書き終えたら移し元の権限にそろえる
    os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    with _open_readonly(source) as src:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
    shutil.copymode(source, target)


def _difference(source: Path, copied: Path, name: str) -> str | None:
    """移し元と移し先の中身の違いの 1 つ目（相対パス）。同じなら None。

    開いて使う DB は `quick_check` と定義と全部の行を、ほかのファイルは SHA-256 を、リンクは指す文字列を比べる。
    """
    databases = _live_databases(source, name)
    skip = _with_side_files(databases)
    before, after = _manifest(source, skip), _manifest(copied, skip)
    differs = sorted(rel for rel in before.keys() | after.keys() if before.get(rel) != after.get(rel))
    if differs:
        return differs[0] or name
    return next((database for database in databases if not _same_database(source / database, copied / database)), None)


def _manifest(root: Path, skip: set[str]) -> dict[str, tuple[str, str]]:
    """`root` の下の相対パス → （種類, 中身）。ディレクトリを指すリンクの中へは降りない。読めないディレクトリは失敗にする。"""
    found = {"": _entry(root)}
    if found[""][0] != "dir":
        return found
    for base, directories, files in os.walk(root, onerror=_raise):
        for path in (Path(base) / n for n in (*directories, *files)):
            rel = path.relative_to(root).as_posix()
            if rel not in skip:
                found[rel] = _entry(path)
    return found


def _raise(error: OSError) -> None:
    raise error


def _entry(path: Path) -> tuple[str, str]:
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        return "link", os.readlink(path)
    if stat.S_ISDIR(mode):
        return "dir", ""
    if not stat.S_ISREG(mode):
        return "other", ""
    with open(path, "rb") as handle:
        return "file", hashlib.file_digest(handle, "sha256").hexdigest()


def _same_database(source: Path, copied: Path) -> bool:
    if copied.is_symlink() or not copied.is_file():
        return False
    with _open_readonly(source) as before, _open_readonly(copied) as after:
        if after.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            return False
        return all(a == b for a, b in itertools.zip_longest(before.iterdump(), after.iterdump()))


def _drop_source(legacy: Path, var_dir: Path, source: Path, name: str) -> None:
    """比べを通った移し元を削除用の名前にしてから消す（削除の途中で止まっても、欠けた移し元を残さない）。"""
    removing = legacy / f"{name}{REMOVING}"
    os.rename(source, removing)
    if name == STATE:
        _write_marker(legacy, var_dir)
    _remove(removing)


def _write_marker(legacy: Path, var_dir: Path) -> None:
    state = legacy / STATE
    state.mkdir(exist_ok=True)
    body = {"format": MOVED_FORMAT, MOVED_KEY: str(var_dir.resolve() / STATE)}
    # 一時のファイルは `state/` の外に置き、中断の残りが移し元の中身に見えないようにする
    tmp = legacy / f"{STATE}.{FORMAT_FILE}.tmp"
    tmp.write_text(json.dumps(body, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, state / FORMAT_FILE)


def _remove(path: Path) -> None:
    """ファイル・リンク・ディレクトリを消す。無ければ何もしない。書けないディレクトリ（退避した worktree の中身）も消す。"""
    if not os.path.lexists(path):
        return
    if path.is_symlink() or not path.is_dir():
        path.unlink()
        return
    _make_writable(path)
    shutil.rmtree(path)


def _make_writable(root: Path) -> None:
    """`root` とその下のディレクトリのうち、利用者の読み書きと実行の権限が欠けるものにだけ足す。"""
    _add_owner_bits(root)
    for base, directories, _files in os.walk(root, onerror=_raise):
        for path in (Path(base) / n for n in directories):
            if not path.is_symlink():
                _add_owner_bits(path)


def _add_owner_bits(path: Path) -> None:
    mode = stat.S_IMODE(path.lstat().st_mode)
    if mode & stat.S_IRWXU != stat.S_IRWXU:
        os.chmod(path, mode | stat.S_IRWXU)


# --- 読み替え -------------------------------------------------------------------------------


def relocate(value: T, pair: Pair) -> T:
    """値（文字列・辞書の値・リスト・タプル）の中の旧位置のパスを新しい位置にする。置き換える所が無ければ同じオブジェクト。"""
    return _relocated(value, re.compile(f"{re.escape(pair.old)}(?!{_NAME_CHAR})"), pair.new)


def original(value: T, pair: Pair) -> T:
    """`relocate` の逆向き（新しい位置のパスを旧位置の形へ戻す）。"""
    return relocate(value, Pair(old=pair.new, new=pair.old))


def _relocated(value: Any, pattern: re.Pattern[str], text: str) -> Any:
    if isinstance(value, str):
        out, count = pattern.subn(lambda _match: text, value)
        return out if count else value
    if isinstance(value, dict):
        items = {k: _relocated(v, pattern, text) for k, v in value.items()}
        if all(items[k] is v for k, v in value.items()):
            return value
        changed = copy.copy(value)
        changed.update(items)
        return changed
    if isinstance(value, (list, tuple)):
        return _relocated_sequence(value, pattern, text)
    return value


def _relocated_sequence(value: list[Any] | tuple[Any, ...], pattern: re.Pattern[str], text: str) -> Any:
    items = [_relocated(v, pattern, text) for v in value]
    if all(new is old for new, old in zip(items, value)):
        return value
    if isinstance(value, list):
        changed = copy.copy(value)
        changed[:] = items
        return changed
    # 名前つきタプルは欄を位置の引数で受ける
    return type(value)(*items) if hasattr(value, "_fields") else tuple(items)
