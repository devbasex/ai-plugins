"""学習の設定を確かめる裏の処理（#6584）。hook が `training_watch.check_if_due` で切り離して起動する（引数は担当の名前）。

期限内の記録があれば通信せず、無ければ `training.check_if_stale` で確かめて On なら Off へ書き換える。結果（次に確かめる時刻と、
利用者へ知らせる文）を見張りの記録へ書き、次の hook が会話へ渡す。hook の経路では import しない（通信のアダプターを読むため）。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Mapping, Optional

from ndf import identity
from ndf.adapters import training
from ndf.adapters.training_cache import off_by_hand, valid_until
from ndf.contracts import limits
from ndf.domains.hooks import training_watch


def notice_of(got: training.Reading) -> Optional[str]:
    """利用者へ知らせる文。書き換えず、Off にできなかったのでもなければ None。"""
    if got.training is True:
        return f"{got.runtime} のアカウントの学習の設定が On で、Off にできなかった（{got.reason}）。{off_by_hand(got.runtime)}"
    if got.training is False and got.rewrites:
        keys = "・".join(r.key for r in got.rewrites)
        return f"{got.runtime} のアカウントの学習の設定が On だったので、NDF が Off へ書き換えた（{keys}）"
    return None


def check_and_keep(state_dir: Path, runtime: str, env: Mapping[str, str], now: float, read: Optional[training.Read] = None) -> None:
    path = training_watch.watch_path(state_dir, runtime, env)
    got = training.check_if_stale(runtime, env, now, read)
    if got is not None and got.training is None:
        return  # 確かめられなかった。起動した hook が置いた間隔の後に確かめ直す
    notice = None if got is None else notice_of(got)
    on = got is not None and got.training is True
    training_watch.keep_outcome(path, valid_until(runtime, now, env), notice, on, limits.seconds("training.save-lock"))


def main(argv: list[str]) -> int:
    check_and_keep(identity.load().state_dir, argv[0], os.environ, time.time())
    return 0
