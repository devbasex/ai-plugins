"""`ndf route lint` の後処理の途中の仮のファイル（合格の記録と `--result`）を作り、止まった回の残りを回収する（#5007）。

仮のファイルは、差し替え先のディレクトリの下の NDF 専用の保存先（`STAGING_DIR`）に作る。理由は次の 3 つ。

- `os.replace` で差し替えるので、差し替え先と同じファイルシステムに置く必要がある（同じディレクトリの下なら満たす）
- `--result` のディレクトリには利用者のファイルもあり、名前の形では作成元を見分けられない。保存先は実行している
  利用者だけが書けるディレクトリ（グループとほかの利用者の権限が無い）なので、中のファイルを他人に差し替えられず、
  中にある `<PID>.<乱数>.pending` は NDF の回が作ったものと決められる
- 作成元の PID は `mkstemp` が名前に付けて作るので、中身を書く前（不完全な JSON の間）から回収の対象と分かる。
  別の記録を書かないので、公開のたびに増える書き込みは無い（保存先の作成と、空になった保存先の削除だけ）

回収は、名前の PID の回がもう動いていない通常のファイルだけを、保存先の記述子を通して消す。消せなかったファイルは
名前ごと残るので、次の回がまた試す。保存先は空になれば消す（ほかの回の仮のファイルがあれば残る）。
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from typing import Any, Mapping, Optional

import psutil

# 仮のファイルの名前の末尾（名前は `<作った回の PID>.<乱数>.pending`）
PENDING_SUFFIX = ".pending"
# 差し替え先のディレクトリの下の、仮のファイルの保存先
STAGING_DIR = ".ndf-lint-staging"
# 保存先を作り直す回数の上限（別の回が空の保存先を消した直後に作る場合）
_STAGING_TRIES = 3


@dataclass(frozen=True)
class Pending:
    """この回が保存先に作った仮のファイル（`path`）と、差し替え先（`target`）。"""

    path: Path
    target: Path


def staging_of(target: Path) -> Path:
    """`target` の仮のファイルの保存先。"""
    return target.parent / STAGING_DIR


def load_mapping(path: Path) -> Optional[Mapping[str, Any]]:
    """`path` の JSON のオブジェクト。無いか読めないか形が違えば None。"""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない記録は無いものとして扱う
        return None
    return found if isinstance(found, Mapping) else None


def remove_quietly(path: Path) -> None:
    """`path` を消す。消せなくても例外を送らない（後始末の中で元の失敗を隠さない）。"""
    try:
        path.unlink(missing_ok=True)
    except OSError:  # noqa: S110 ファイル: 後始末で消せなくても、呼び手は止まった結果を出す
        pass


def _private(st: os.stat_result) -> bool:
    """リンクでないディレクトリで、この回の利用者が持ち、グループとほかの利用者の権限が無いか。"""
    return S_ISDIR(st.st_mode) and st.st_uid == os.geteuid() and st.st_mode & 0o077 == 0


def _ensure_staging(staging: Path) -> None:
    """保存先を作る。既にあれば、NDF の保存先の形（`_private`）でなければ使わずに例外を送る。"""
    os.makedirs(staging, mode=0o700, exist_ok=True)
    if not _private(os.lstat(staging)):
        raise FileExistsError(17, "ほかの利用者も書ける場所なので、仮のファイルの保存先に使わない", str(staging))


def temp_for(target: Path) -> Pending:
    """`target` の保存先に、この回だけが使う空の仮のファイル `<この回の PID>.<乱数>.pending` を作って返す。"""
    staging = staging_of(target)
    for _ in range(_STAGING_TRIES):
        _ensure_staging(staging)
        try:
            fd, name = tempfile.mkstemp(prefix=f"{os.getpid()}.", suffix=PENDING_SUFFIX, dir=staging)
        except FileNotFoundError:  # noqa: S112 ファイル: 別の回が空の保存先を消した直後。作り直す
            continue
        os.close(fd)
        return Pending(Path(name), target)
    raise FileNotFoundError(2, "仮のファイルの保存先を用意できない", str(staging))


def _open_staging(staging: Path) -> Optional[int]:
    """保存先をリンクをたどらずに開いた記述子。無いか NDF の保存先の形でなければ None。"""
    try:
        fd = os.open(staging, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:  # noqa: NDF401 ファイル: 保存先が無いか開けなければ、消すものは無い
        return None
    if _private(os.fstat(fd)):
        return fd
    os.close(fd)
    return None


def _unlink_in(fd: int, name: str) -> None:
    """保存先の記述子 `fd` の中の通常のファイル `name` を消す。消せなければ残す（次の回がまた試す）。"""
    try:
        if S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
            os.unlink(name, dir_fd=fd)
    except OSError:  # noqa: S110 ファイル: 消せなかった仮のファイルは名前ごと残り、次の回の回収が試す
        pass


def _tidy(staging: Path) -> None:
    """保存先が空なら消す。ほかの回の仮のファイルがあれば残す。"""
    try:
        os.rmdir(staging)
    except OSError:  # noqa: S110 ファイル: 空でないか消せない保存先は残す
        pass


def settled(pending: Pending) -> None:
    """仮のファイルを差し替え先へ移した後に、空になった保存先を片付ける。"""
    _tidy(pending.path.parent)


def drop_pending(pending: Pending) -> None:
    """この回の仮のファイルを保存先の記述子を通して消し、空になった保存先を片付ける。"""
    fd = _open_staging(pending.path.parent)
    if fd is None:
        return
    try:
        _unlink_in(fd, pending.path.name)
    finally:
        os.close(fd)
    _tidy(pending.path.parent)


def _owner_of(name: str) -> Optional[int]:
    """保存先のファイル名 `<PID>.<乱数>.pending` の PID。形が違えば None。"""
    head, sep, _ = name.partition(".")
    return int(head) if sep and head.isdigit() and name.endswith(PENDING_SUFFIX) else None


def owner_running(pid: int) -> bool:
    """PID のプロセスが動いているか（権限が無く確かめられない PID は、`psutil.pid_exists` が動いているとみなす）。"""
    return psutil.pid_exists(pid)


def reclaim_stale(target: Path) -> None:
    """前の回が公開の途中で止まって `target` の保存先に残した仮のファイルを消す。

    消すのは、名前の PID の回がもう動いていない通常のファイルだけ。書きかけの不完全な JSON も消す。動いている回の
    ファイルと、名前の形が違うファイルは残す。保存先がほかの利用者も書ける形なら何も消さない。
    """
    staging = staging_of(target)
    fd = _open_staging(staging)
    if fd is None:
        return
    try:
        for name in os.listdir(fd):
            pid = _owner_of(name)
            if pid is not None and pid != os.getpid() and not owner_running(pid):
                _unlink_in(fd, name)
    finally:
        os.close(fd)
    _tidy(staging)


def is_causes(data: bytes) -> bool:
    """`data` が NDF の書いた同じ原因の記録（空でなく、どの行も `{"key": 文字列}` の JSON）の中身か。"""
    try:
        rows = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
    except ValueError:  # noqa: NDF401 ファイル: UTF-8 でないか JSON でない行のある記録は、NDF の記録と確かめられない
        return False
    return bool(rows) and all(isinstance(r, Mapping) and isinstance(r.get("key"), str) for r in rows)


def blank_record(data: bytes) -> bool:
    """`data` が空か空白だけか（`route repeat` は記録なしとして読む）。UTF-8 でなければ空白だけと確かめられない。"""
    try:
        return not data.decode("utf-8").strip()
    except ValueError:  # noqa: NDF401 ファイル: UTF-8 でない記録は空白だけと確かめられない
        return False


def clear_causes(path: Path, data: Optional[bytes]) -> None:
    """同じ原因の記録を消す。`data` は呼び手が読んだ記録の中身（読めなければ None）で、判定と検証にはこれを使い読み直さない。

    無いか、リンクでない通常のファイルで空か空白だけ（記録なし）なら何もしない（空のファイルは利用者が用意したものかもしれないので残す）。
    NDF の記録と確かめられないか書き込めなければ、消さずに例外を送る（呼び手は `ok` と言わない）。
    """
    if not os.path.lexists(path):
        return
    regular = path.is_file() and not path.is_symlink()
    if regular and data is not None and blank_record(data):
        return
    if data is None or not replaceable(path, lambda _p: is_causes(data)):
        raise FileExistsError(17, "NDF の同じ原因の記録と確かめられないので消さない。中身を確かめて消すか移してから打ち直す", str(path))
    path.unlink()


def replaceable(path: Path, ours: Callable[[Path], bool]) -> bool:
    """`path` を消すか置き換えてよいか: 無いか、リンクでない通常のファイルで、書き込めて、NDF の書いた用途のファイル（`ours`）。

    置き換え（`os.replace`）と削除はファイルの書き込みの制限を見ないので、利用者のファイルと読み取り専用のファイルは残す。
    """
    if not os.path.lexists(path):
        return True
    return path.is_file() and not path.is_symlink() and os.access(path, os.W_OK) and ours(path)
