"""資格情報をファイルに置くアカウントのフラグと、ホストとコンテナの間で効く排他（#6146）。

Docker Desktop の共有ディレクトリでは、macOS のホストの `flock` がコンテナから見えず、`mkdir` の排他は効く。フラグ
（`FILE_MARK`）のあるアカウントだけ、`flock` に加えて `mkdir` の排他を持つ。オーナーは持つ間 `relay.shared-lock` の間隔で
更新の時刻を進め、期限を過ぎた排他はオーナーが止まったものとして外す。フラグの無いアカウントの動きは変えない。
"""

from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Iterator, Optional, Union

from ndf.contracts import limits
from ndf.domains.relay import dir_lock

FILE_MARK = ".ndf-credentials-in-file"  # アカウントの設定ディレクトリに置く空のファイル
LIMIT = "relay.shared-lock"


def in_file(account: Union[Path, int]) -> bool:
    """資格情報をファイルに置くと選んだアカウントか。`account` は設定ディレクトリのパスか記述子。"""
    try:
        if isinstance(account, int):
            os.stat(FILE_MARK, dir_fd=account)
        else:
            os.stat(account / FILE_MARK)
    except OSError:  # noqa: NDF401 ファイル: フラグの無いアカウントは OS の既定の保存先を使う
        return False
    return True


def evict_abandoned(lock: Union[str, Path], dir_fd: Optional[int] = None) -> bool:
    """期限を過ぎた排他を外したら真。"""
    return dir_lock.drop_stale(lock, limits.seconds(LIMIT), dir_fd)


def held_anywhere(account: Path, lock: str) -> bool:
    """フラグのあるアカウントの排他 `lock` を、どこかのホストが今持っているか（更新の時刻が期限の内か）。フラグが無ければ偽。"""
    if not in_file(account):
        return False
    try:
        return time.time() - os.stat(account / lock).st_mtime <= limits.seconds(LIMIT)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 見る間にオーナーが返した
        return False


def _push_mtime(fd: int, stop: threading.Event) -> None:
    while not stop.wait(limits.value(LIMIT, "interval")):
        with suppress(OSError):  # noqa: NDF402 ファイル: 一時の失敗は次の間隔で進める
            os.utime(fd)


@contextmanager
def keep_renewing(lock: Union[str, Path], dir_fd: Optional[int] = None) -> Iterator[None]:
    """作った排他 `lock` の更新の時刻を進めながら持ち、抜けるときに返す。外されて別のオーナーが作り直した排他は返さない。"""
    fd = os.open(lock, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
    stop = threading.Event()
    renewing = threading.Thread(target=_push_mtime, args=(fd, stop), name="ndf-relay-shared-lock", daemon=True)
    renewing.start()
    try:
        yield
    finally:
        stop.set()
        renewing.join()
        with suppress(OSError):  # noqa: NDF402 ファイル: 消えた排他はそのまま
            if os.path.samestat(os.stat(lock, dir_fd=dir_fd, follow_symlinks=False), os.fstat(fd)):
                os.rmdir(lock, dir_fd=dir_fd)
        os.close(fd)


@contextmanager
def across_hosts(account: Path, lock: Path, deadline: float) -> Iterator[bool]:
    """フラグのあるアカウントの排他 `lock` を、時刻 `deadline`（`time.monotonic`）まで待って持つ。取れたかを流す。フラグが無ければ何も作らず真。"""
    if not in_file(account):
        yield True
        return
    if not dir_lock.wait(lambda: os.mkdir(lock, 0o700), deadline, 0.05, time.monotonic, time.sleep, lambda: evict_abandoned(lock)):
        yield False
        return
    with keep_renewing(lock):
        yield True
