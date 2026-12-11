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
マージ済みのユニットの記録は、クリーンアップ（`domains/worktree/merged`）がブランチを消した後に `remove_record` で消す。消えた記録は
一巡の下調べ（`record_branches`）に数えられない。
読む側はロックを取らず、フォルダも作らない。
"""

from __future__ import annotations

import contextlib
import enum
import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Iterator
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


def remove_record(cwd: Path, repo: str, branch: str, gone: Callable[[], bool]) -> None:
    """ブランチ `branch` の記録を消す。無ければ何もしない。消せなくても上げない（ブランチのクリーンアップを止めない）。

    消し方は `progress/units_wait._remove_records` と同じで、次の順に行う。

    1. 保存先の親を信頼できる祖先のリンクだけを解いて 1 回だけ開き（`worker_paths.open_resolved`）、保存先そのものは
       リンクをたどらずに開く。保存先がリンクなら消さない（利用者がリンクの先に置いた記録のコピーと、そこの `.lock` に触れない）
    2. 保存先とその祖先の名前を、ほかの利用者が差し替えられないことを確かめる（`worker_paths.check_unshared`）。確かめられ
       なければ消さず、ロックのファイルも作らない
    3. 書く側と同じロックを取る。`branch` から作った名前（`<ブランチのキー>.json`）を、リンクをたどらずに開いた記述子から
       読み、呼んだ利用者が持ち、ほかが書き込めない通常のファイルで、中身が `branch` の記録であることを確かめる。外れれば
       消さない（リンク・利用者のファイル・別のブランチの記録）
    4. `gone()` が真（ブランチが今も無い）のときだけ、開いた保存先の記述子から名前で消す（`worker_paths.remove_file`）。
       クリーンアップはブランチを消した後、主 worktree の排他を外してからこの関数を呼ぶので、その間に同じ名前のブランチが
       作り直され、新しい記録が書かれていても消さない（記録の書き手はブランチがあるときだけ書く）

    受け入れる隙: 3 と 4 の間に同じ OS 利用者の別のプロセスが名前を差し替えると、確かめていないファイルを消す。POSIX には
    確かめた inode だけを名前から消す操作が無い。この隙は権限の境界をまたがない（同じ利用者のプロセスは、記録も利用者の
    ファイルも元から直接消せる）ので受け入れる。NDF の脅威のモデルは、うっかりと権限の無い人である（#5657 の案 A）。
    """
    try:
        path = base_record_path(cwd, repo, branch)
        with worker_paths.open_resolved(path.parent.parent) as top, _open_folder(top, path.parent.name) as wd:
            worker_paths.check_unshared(wd)
            _remove_held(wd, path.name, branch, gone)
    except (OSError, worker_paths.EntryError, Timeout, places.PlaceError, GitError):  # noqa: NDF401 ファイル: 消せない記録は残し、クリーンアップは続ける
        return


def _remove_held(wd: worker_paths.WorkDir, name: str, branch: str, gone: Callable[[], bool]) -> None:
    """`remove_record` の 3 と 4。書く側と同じロックの中で、`wd` の `name` が `branch` の記録で、ブランチが今も無いときだけ消す。"""
    with _file_lock(Path(wd.path) / name):
        data = worker_paths.read_bytes(wd, name, owned=True)
        if data is None or _parsed(data).branch != branch or not gone():
            return
        worker_paths.remove_file(wd, name)


@contextlib.contextmanager
def _open_folder(top: worker_paths.WorkDir, name: str) -> Iterator[worker_paths.WorkDir]:
    """`top` の直下のフォルダ `name` を、リンクをたどらずに開く。リンクかフォルダでなければ `OSError`（`ELOOP`・`ENOTDIR`）。"""
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=top.fd)
    try:
        yield worker_paths.WorkDir(Path(top.path) / name, fd)
    finally:
        os.close(fd)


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
