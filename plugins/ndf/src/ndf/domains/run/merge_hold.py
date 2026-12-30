"""マージを止める求めのファイルの読み方: 書いたプロセスが生きている間だけ効かせる（`order` と `release_hold` が使う）。"""

from __future__ import annotations

import os
import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import process_start
from ndf.core.json_files import read_json
from ndf.domains.run import lock

# デフォルトブランチの CI が落ちている間の、マージを止める求め（記録の保存先の中。#5894）
BASE_HOLD = "merge-hold.json"


def hold_owner() -> dict[str, Any]:
    """止める求めに書く、書いたこのプロセス。"""
    pid = os.getpid()
    return {"pid": pid, "start": process_start.recorded_start(pid), "host": socket.gethostname(), "machine": lock.machine()}


def owner_lives(owner: Mapping[str, Any]) -> bool:
    """記録の pid と開始時刻のプロセスが動いているかもしれないか。pid が別のプロセスに使い回されていれば偽。"""
    return process_start.still_running(int(owner["pid"]), owner.get("start")) is not False


def live_hold(path: Path) -> Optional[dict[str, Any]]:
    """効いている止める求め。無いか、書いたプロセスが死んでいれば None（求めは置き換えで書くので、書きかけを読まない）。"""
    held = read_json(path)
    if held is None:
        return None
    if held.get("host") != socket.gethostname():  # 同じマシンの別のホストは作り直す前のコンテナで、書いたプロセスはもう無い
        return held if held.get("machine") != lock.machine() else None
    return held if owner_lives(held) else None


def base_hold(folder: Path) -> Optional[dict[str, Any]]:
    """デフォルトブランチの CI が落ちている間の、効いている止める求め。"""
    return live_hold(folder / BASE_HOLD)


def fixes_base(folder: Path, number: int) -> bool:
    """Issue `number` が、落ちているデフォルトブランチの CI を直す Issue か。"""
    held = base_hold(folder)
    return held is not None and held["fix"] == number
