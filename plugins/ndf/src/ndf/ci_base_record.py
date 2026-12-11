"""マージ先の確かめの記録: ユニットのブランチごとに 1 ファイルを置き、欄ごとに更新する（#5231 の決定 7）。

保存先は保存先の表の行 `base-check`（メインディレクトリの下）の `<所有者>__<名前>/<ブランチのキー>.json` で、どの worktree から
読み書きしても同じ位置になる。

| 欄 | 中身 | 書く関数 |
| --- | --- | --- |
| 確かめ（`check`） | 比べたマージ先とユニットの SHA の組と、その結果。古い組は書かない | `put_check` |
| 外（`outside`） | ユニットが触る範囲の外で変えたファイル | `put_outside` |
| 失敗（`failure`） | SHA の組を得る前の失敗（比べていない組を確かめの欄に書かない） | `put_failure` |

書く側と消す側はフォルダのロックを取る。書く側は一時ファイルから置き換える。記録を新しく作るのは `create` を真で呼ぶ書き手
（ユニットのプランの確かめのステップ）だけで、一巡は既にある記録だけを更新する（クリーンアップが消した記録を作り直さない）。
消す側は保存先をリンクをたどらずに開き、ほかの利用者が名前を差し替えられないことと、そのブランチの記録であることを確かめてから
消す（`remove_record`）。確かめられないファイルは名前も変えない。
読む側はロックを取らず、フォルダも作らない。
"""

from __future__ import annotations

import enum
import hashlib
import json
import os
import re
import stat
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple, Optional

from filelock import FileLock, Timeout
from pydantic import TypeAdapter

from ndf.adapters.git import Git, GitError
from ndf.contracts import limits, worker_paths
from ndf.core import places

# 書く側と消す側のロックを待つ上限（上限の設定の名前）
LOCK_LIMIT = "base-check.record-lock"
# ユニットのブランチ名 `<スプリントブランチ>-u<Issue の番号>-<ダイジェスト>` の、スプリントブランチの後ろの区切り
UNIT_INFIX = "-u"


class Outcome(enum.StrEnum):
    """確かめの結果。`CLEAN`・`CONFLICT` は記録の組に merge-tree を打った結果だけに使う。"""

    CLEAN = "clean"
    CONFLICT = "conflict"
    # 組は得たが、確かめに失敗した
    UNKNOWN = "unknown"
    # マージ先がユニットの祖先で、マージする必要が無い
    UP_TO_DATE = "up_to_date"


CLEAN, CONFLICT, UNKNOWN, UP_TO_DATE = Outcome


class Pair(NamedTuple):
    """確かめで比べたマージ先とユニットの SHA。"""

    base: str
    unit: str


class CheckField(NamedTuple):
    at: float
    pair: Pair
    result: str
    files: tuple[str, ...]
    reason: str


class OutsideField(NamedTuple):
    unit: str
    files: tuple[str, ...]
    reason: str


class FailField(NamedTuple):
    at: float
    reason: str


class Record(NamedTuple):
    branch: str
    check: Optional[CheckField]
    outside: Optional[OutsideField]
    failure: Optional[FailField]


EMPTY = Record("", None, None, None)
_READER = TypeAdapter(Record)


def branch_key(branch: str) -> str:
    """ブランチ名をファイル名にするキー（名前全体の SHA-256 の先頭 16 字）。`a/b` と `a__b` は別のキーになる。"""
    return hashlib.sha256(branch.encode()).hexdigest()[:16]


def _records_dir(cwd: Path, repo: str) -> Path:
    """記録のフォルダ。メインディレクトリは `places.layout_main_dir` で `.git` の配置から求める（一巡の下調べで毎回読むため）。

    通常の clone と、共通管理ディレクトリが主 worktree の下にある linked worktree では Git を起動しない。管理領域を別の場所に
    置いたリポジトリ（`--separate-git-dir` など）は配置から求められず、`places.main_dir` が `git rev-parse` を起動する（求めた起点は
    プロセスの中で覚えるので、同じプロセスで 2 回目からは起動しない）。行 `base-check` は起点がメインディレクトリで環境変数の
    差し替えを持たないので、`places.prepare` と同じパスになる。
    """
    # GitHub の所有者の名前は `_` を含められないので、`__` で区切れば所有者と名前の組が重ならない
    return places.layout_main_dir(cwd) / places.relpath("base-check") / repo.replace("/", "__")


def base_record_path(cwd: Path, repo: str, branch: str) -> Path:
    """リポジトリ `repo`（`<所有者>/<名前>`）のブランチ `branch` の記録のパス。何も作らない。"""
    return _records_dir(cwd, repo) / f"{branch_key(branch)}.json"


def writable_path(cwd: Path, repo: str, branch: str) -> Path:
    """保存先のフォルダ（無視の行を含む）を用意して `base_record_path` を返す。書く側だけが呼ぶ。"""
    places.prepare("base-check", cwd)
    path = base_record_path(cwd, repo, branch)
    path.parent.mkdir(exist_ok=True)
    return path


def record_branches(cwd: Path, repo: str, prefix: str) -> tuple[str, ...]:
    """記録のあるブランチのうち、名前が `prefix` で始まるもの。ネットワークは使わず、Git は `_records_dir` の条件でだけ起動する。"""
    found = (read_base_record(path).branch for path in sorted(_records_dir(cwd, repo).glob("*.json")))
    return tuple(branch for branch in found if branch and branch.startswith(prefix))


def read_base_record(path: Path) -> Record:
    """記録を読む。無い・読めない・形が違うときは `EMPTY`（記録は使い捨ての写しで、次の確かめが書き直す）。"""
    try:
        return _parsed(path.read_bytes())
    except OSError:
        return EMPTY


def _file_lock(path: Path) -> FileLock:
    return FileLock(str(path.parent / ".lock"), timeout=limits.seconds(LOCK_LIMIT))


def _plain(value: Any) -> Any:
    """NamedTuple を、欄の名前を持つ辞書にする。"""
    if hasattr(value, "_asdict"):
        return {name: _plain(item) for name, item in value._asdict().items()}
    return value


def _update(path: Path, change: Callable[[Record], Optional[Record]], create: bool) -> bool:
    """ロックの中で記録を読み、`change` が返した記録に置き換える。None なら書かず偽。

    `create` が偽なら、記録が無いときに書かず偽（クリーンアップが消した記録を、消す前に読んだ一巡が作り直さない）。
    ロックを待ち切れなければ `filelock.Timeout`、書けなければ `OSError`。
    """
    with _file_lock(path):
        if not create and not os.path.lexists(path):
            return False
        new = change(read_base_record(path))
        if new is None:
            return False
        fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write(json.dumps(_plain(new), ensure_ascii=False) + "\n")
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)
    return True


def is_older(g: Git, held: Pair, new: Pair) -> bool:
    """組 `new` が `held` より古いか。マージ先が違えばマージ先の、同じならユニットの祖先関係で比べる。

    祖先関係を読めなければ古くないとみなす（取得した直後の組なので、書いて困らない）。
    """
    if held == new:
        return False
    older, newer = (new.base, held.base) if held.base != new.base else (new.unit, held.unit)
    try:
        return g.is_ancestor(older, newer)
    except GitError:  # noqa: NDF401 外部コマンド: SHA が手元に無ければ古くないとして書く
        return False


def put_check(path: Path, branch: str, field: CheckField, g: Git, create: bool = True) -> bool:
    """確かめの欄を書く。記録の組のほうが新しければ書かず偽（遅く終わった古い確かめが新しい結果を消さない）。

    `create` が偽なら、記録が無いときに書かず偽（一巡は偽で呼ぶ）。
    """

    def change(rec: Record) -> Optional[Record]:
        if rec.check is not None and is_older(g, rec.check.pair, field.pair):
            return None
        return rec._replace(branch=branch, check=field)

    return _update(path, change, create)


def put_outside(path: Path, branch: str, field: OutsideField, create: bool = True) -> bool:
    return _update(path, lambda rec: rec._replace(branch=branch, outside=field), create)


def put_failure(path: Path, branch: str, field: FailField, create: bool = True) -> bool:
    return _update(path, lambda rec: rec._replace(branch=branch, failure=field), create)


def remove_record(cwd: Path, repo: str, branch: str) -> None:
    """ブランチ `branch` の記録を消す。無ければ何もしない。消せなくても上げない（ブランチのクリーンアップを止めない）。

    書く側と同じロックの中で消す（ロックの後の一巡の書き込みは、記録が無ければ作らない。`_update`）。手順は次のとおり。

    1. 保存先を根から 1 要素ずつリンクをたどらずに開き（`worker_paths.open_workdir`）、保存先とその祖先の名前をほかの利用者が
       差し替えられないことを確かめる（`worker_paths.check_unshared`）。確かめられなければ何もしない
    2. 前の呼び出しが中断して残した取り出し中の名前（`_TAKEN`）を、下の 4 と同じ規則で片付ける（中断した削除を、次の呼び出しで終える）
    3. 名前を変える前に、記録のファイルが `branch` の記録かを確かめる（`_record_inode`）。確かめられなければ名前も変えない
    4. 推測できない名前へ `os.rename` で取り出し、取り出したファイルが 3 で確かめたファイル（同じ inode）で、今も `branch` の
       記録なら消す。違えば（確かめた後に同じ利用者が名前を差し替えた）元の名前へ上書きせずに戻す
    """
    path = base_record_path(cwd, repo, branch)
    try:
        with worker_paths.open_workdir(path.parent) as wd, _file_lock(Path(wd.path) / path.name):
            worker_paths.check_unshared(wd)
            for left in _removing_names(wd, path.name):
                _drop_or_put_back(wd, left, path.name, branch, None)
            seen = _record_inode(wd, path.name, branch)
            if seen is None:
                return
            taken = f".{path.name}.{uuid.uuid4().hex}.removing"
            os.rename(path.name, taken, src_dir_fd=wd.fd, dst_dir_fd=wd.fd)
            _drop_or_put_back(wd, taken, path.name, branch, seen)
    except (OSError, worker_paths.EntryError, Timeout):  # noqa: NDF401 ファイル: 残った記録は使い捨てで、読む側の判断を壊さない
        return


# 取り出し中の名前 `.<記録の名前>.<32 桁の 16 進>.removing`
_TAKEN = r"\.{name}\.[0-9a-f]{{32}}\.removing"


def _removing_names(wd: worker_paths.WorkDir, name: str) -> list[str]:
    """開いた保存先 `wd` の、記録 `name` の取り出し中の名前。`O_PATH` の記述子は一覧を読めないので `.` を開き直す。"""
    pattern = re.compile(_TAKEN.format(name=re.escape(name)))
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=wd.fd)
    try:
        return sorted(n for n in os.listdir(fd) if pattern.fullmatch(n))
    finally:
        os.close(fd)


def _record_inode(wd: worker_paths.WorkDir, name: str, branch: str) -> Optional[tuple[int, int]]:
    """`wd` の直下の `name` が `branch` の記録なら、その `(st_dev, st_ino)`。記録と確かめられなければ None。

    リンクをたどらずに開いた記述子で確かめて読む（確かめたファイルと読んだファイルを同じにする）。記録とみなすのは、リンク数が 1 の
    通常のファイルで、呼んだ利用者が持ち、グループとほかの利用者が書き込めず、中身の `branch` が `branch` のものだけである。
    """
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=wd.fd)
    except OSError:  # noqa: NDF401 ファイル: 無い・リンク・開けない名前は記録と確かめられない
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.geteuid() or st.st_mode & 0o022:
            return None
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read()
    finally:
        os.close(fd)
    return (st.st_dev, st.st_ino) if _parsed(data).branch == branch else None


def _drop_or_put_back(wd: worker_paths.WorkDir, taken: str, name: str, branch: str, seen: Optional[tuple[int, int]]) -> None:
    """取り出した `taken` が `branch` の記録（`seen` があればその inode）なら消し、違えば `name` へ戻す。

    `name` が埋まっていれば上書きしない（`os.link` が `FileExistsError` で断り、`taken` を残す。次の呼び出しがまた戻しを試す）。
    """
    got = _record_inode(wd, taken, branch)
    if got is not None and (seen is None or got == seen):
        os.unlink(taken, dir_fd=wd.fd)
        return
    try:
        os.link(taken, name, src_dir_fd=wd.fd, dst_dir_fd=wd.fd, follow_symlinks=False)
    except FileExistsError:  # noqa: NDF401 ファイル: 埋まった名前は上書きせず、取り出した名前のまま次の呼び出しへ残す
        return
    os.unlink(taken, dir_fd=wd.fd)


def _parsed(data: bytes) -> Record:
    try:
        return _READER.validate_json(data)
    except ValueError:
        return EMPTY


def outside_files(path: Path) -> tuple[str, ...]:
    """触る範囲の外のファイル。欄が無ければ空。"""
    outside = read_base_record(path).outside
    return outside.files if outside is not None else ()


def row_fields(rec: Record) -> dict[str, Any]:
    """`units wait` の行へ足す `base_check`・`outside`。失敗は、確かめより新しいときだけ `base_check` に載せる。"""
    check, outside, failure = rec.check, rec.outside, rec.failure
    base_check: dict[str, Any] = {}
    if check is not None:
        base_check = {"result": check.result, "at": check.at, "files": list(check.files), "reason": check.reason}
    if failure is not None and (check is None or failure.at > check.at):
        base_check.update(failed_at=failure.at, failed_reason=failure.reason)
    row: dict[str, Any] = {"base_check": base_check} if base_check else {}
    if outside is not None:
        row["outside"] = {"files": list(outside.files), "reason": outside.reason}
    return row
