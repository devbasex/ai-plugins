"""`ndf route lint` の後処理の途中の仮のファイル（合格の記録と `--result`）を作り、止まった回の残りを回収する（#5007）。

仮のファイルは `os.replace` で差し替えるため、差し替え先と同じディレクトリに置く。`--result` のディレクトリには利用者の
ファイルもあり、名前では作成元を見分けられない。そこで、作った仮のファイルを `--log-dir` の下のジャーナル（NDF だけが書く
ディレクトリ）へ 1 件 1 ファイルで記録し、回収はジャーナルの記録と実体（デバイスと inode）が合うファイルだけを消す。
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG
from typing import Any, Mapping, Optional

import psutil

# 仮のファイルの名前の末尾（名前は作成元を示さない。作成元はジャーナルの記録で決める）
PENDING_SUFFIX = ".pending"
# `--log-dir` の下の、仮のファイルを記録するジャーナルのディレクトリ
JOURNAL_DIR = ".ndf-lint-pending"


@dataclass(frozen=True)
class Pending:
    """この回が作った仮のファイル（`path`）と、それを記録したジャーナルのファイル（`entry`）。"""

    path: Path
    entry: Path


def journal(log_dir: Path) -> Path:
    """仮のファイルのジャーナルのディレクトリ（`--log-dir` の下）。"""
    return log_dir / JOURNAL_DIR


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


def temp_beside(path: Path, journal_dir: Path) -> Pending:
    """`path` の横に、この回だけが使う空の仮のファイルを作り、ジャーナルに記録して返す（既にある同じ名前のファイルを書き換えない）。

    作った直後に、パス・デバイス・inode をジャーナルへ `<この回の PID>.<乱数>.json` の名前で書く。
    作ってから記録するまでの間に止まると、仮のファイルは記録されずに残る（利用者のファイルを消すよりよい）。
    記録できなければ仮のファイルを消して例外を送る。
    """
    fd, name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=PENDING_SUFFIX, dir=path.parent)
    try:
        made = os.fstat(fd)
    finally:
        os.close(fd)
    temp = Path(name)
    try:
        journal_dir.mkdir(parents=True, exist_ok=True)
        efd, entry = tempfile.mkstemp(prefix=f"{os.getpid()}.", suffix=".json", dir=journal_dir)
        with os.fdopen(efd, "w", encoding="utf-8") as f:
            json.dump({"path": str(temp.absolute()), "dev": made.st_dev, "ino": made.st_ino}, f)
    except BaseException:
        remove_quietly(temp)
        raise
    return Pending(temp, Path(entry))


def drop_entry(pending: Pending) -> None:
    """仮のファイルを差し替えたか消した後に、ジャーナルの記録を消す。"""
    remove_quietly(pending.entry)


def drop_pending(pending: Pending) -> None:
    """この回の仮のファイルと、そのジャーナルの記録を消す。"""
    remove_quietly(pending.path)
    drop_entry(pending)


def _entry_owner(entry: Path) -> Optional[int]:
    """ジャーナルの記録 `<PID>.<乱数>.json` を書いた回の PID。形が違えば None。"""
    head, sep, _ = entry.name.partition(".")
    return int(head) if sep and head.isdigit() and entry.name.endswith(".json") else None


def owner_running(pid: int) -> bool:
    """PID のプロセスが動いているか（権限が無く確かめられない PID は、`psutil.pid_exists` が動いているとみなす）。"""
    return psutil.pid_exists(pid)


def reclaim_stale(journal_dir: Path) -> None:
    """前の回が公開の途中で止まって残した仮のファイルを、ジャーナルの記録をもとに消す。

    消すのは、記録を書いた回がもう動いておらず、記録のパスにあるリンクでない通常のファイルのデバイスと inode が記録と
    合うものだけ。記録の無いファイルは、仮のファイルと同じ形の名前でも利用者のものとして残す。書きかけで止まった
    不完全な JSON も、記録と実体が合えば消す。止まった回の記録は、仮のファイルを消せたかによらず消す。
    """
    try:
        entries = list(journal_dir.iterdir()) if journal_dir.is_dir() and not journal_dir.is_symlink() else []
    except OSError:  # noqa: NDF401 ファイル: ジャーナルを読めなければ回収しない（次の回でまた試す）
        return
    for entry in entries:
        pid = _entry_owner(entry)
        if pid is None or pid == os.getpid() or owner_running(pid) or entry.is_symlink() or not entry.is_file():
            continue
        _drop_recorded(entry)
        remove_quietly(entry)


def _drop_recorded(entry: Path) -> None:
    """ジャーナルの記録 1 件が指す仮のファイルを、記録とデバイス・inode が合うリンクでない通常のファイルなら、中身によらず消す。"""
    found = load_mapping(entry)
    path, dev, ino = (found.get("path"), found.get("dev"), found.get("ino")) if found is not None else (None, None, None)
    if not isinstance(path, str) or not path or not isinstance(dev, int) or not isinstance(ino, int):
        return
    try:
        now = os.lstat(path)
    except OSError:  # noqa: NDF401 ファイル: 既に無いか確かめられなければ消さない
        return
    if S_ISREG(now.st_mode) and (now.st_dev, now.st_ino) == (dev, ino):
        remove_quietly(Path(path))
