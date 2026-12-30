"""状態の合図: 計画か実行の見える状態が変わったときに、NDF を動かす外側のプログラムへ知らせる小さなファイル（#7710）。

環境変数（キー `status-signal`）が指すフォルダーにだけ置き、無ければ何もしない。何を見える状態とするかと中身は、組み立てる関数
（実行は `run_signal`、計画は `domains/queue/plan_signal`）が決め、ここは前との比較・置き換え・古いファイルの片付けだけを持つ。
組み立てる関数は記録を書く側（`record`・`plan`）を読むので、輪にならないよう、CLI が始めに `register_reader` で渡す。
前に置いた見える状態はプロセスの中に覚えるので、起動し直した後の最初の 1 回は、変わっていなくても置く。
状態の合図は速く知らせるためだけのもので、置けなくても `--status` が正しい状態を返す。だから失敗は知らせるだけで、呼び手を止めない。
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple

from ndf import identity, slot_pool

# ファイルの形のバージョン。項目を消すか意味を変えるときに上げ、足すだけなら上げない
SIGNAL_VERSION = 1
# 何の状態の合図か: 実行 1 件・計画
RUN, PLAN = "run", "plan"
PLAN_FILE = "plan.json"
_OWN_NAME = re.compile(r"run-[0-9a-f]{16}-\d+\.json|plan\.json")
# 読まれずに残ったファイルを消すまでの長さ（1 日）
_STALE_AFTER = 24 * 60 * 60


class Signal(NamedTuple):
    """置くファイル。`visible` は前と比べる見える状態、`body` は置くと決まったときに作る、形のバージョンのほかの中身。"""

    name: str
    visible: Any
    body: Callable[[], Mapping[str, Any]]


_lock = threading.Lock()
_readers: dict[str, Callable[..., Signal]] = {}
# 置いたファイルのパス → そのときの見える状態
_placed: dict[Path, Any] = {}


def register_reader(kind: str, read: Callable[..., Signal]) -> None:
    """`kind`（`RUN`・`PLAN`）の状態の合図を組み立てる関数を渡す。"""
    _readers[kind] = read


def tell_change(kind: str, *args: Any) -> None:
    """保存先が渡されていれば、`kind` の見える状態を `args` から読んで前と比べ、変わっていれば置く。失敗しても例外を上げない。"""
    folder = os.environ.get(identity.env_name("status-signal"))
    if not folder:
        return
    try:
        with _lock:
            _place_if_changed(Path(folder), _readers[kind](*args))
    except Exception as exc:  # noqa: BLE001 ファイル: 状態の合図を置けなくても、実行と計画は続ける
        print(f"状態の合図を置けない（実行と計画は続ける）: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def _place_if_changed(folder: Path, signal: Signal) -> None:
    path = folder / signal.name
    if path in _placed and _placed[path] == signal.visible:
        return
    folder.mkdir(parents=True, exist_ok=True)
    slot_pool.write_json(path, {"signal_version": SIGNAL_VERSION, **signal.body()})
    _placed[path] = signal.visible
    _drop_day_old(folder, time.time())


def _drop_day_old(folder: Path, now: float) -> None:
    """1 日より古い状態の合図を消す。その名前の形でないファイルには触れない。"""
    for path in folder.iterdir():
        if _OWN_NAME.fullmatch(path.name) and now - path.lstat().st_mtime > _STALE_AFTER:
            path.unlink(missing_ok=True)
