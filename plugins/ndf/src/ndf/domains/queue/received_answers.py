"""回っている周へ届き、周がまだ読んでいない承認の回答を、計画の写しに反映して見せる（#7772）。

周がメッセージを読むのは、休む所と周の終わりだけである。状態の読み取り（`queue_observe`）と判断（`queue_judge`）の耐久ステップは AI を呼んで
20 分ほど続くことがあり、その間に届いた回答は計画に載らない。そこで `ndf supervisor --status` と状態の合図は、記録の DB に残る読まれていない
回答を、周と同じ確かめ（`answers.record_answer`）で写しに反映してから読む。計画そのものを書き換え、続きを起動するのは、周だけが行う。
"""

from __future__ import annotations

import copy
import os
import sys
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ndf import identity
from ndf.contracts import limits
from ndf.core import durable
from ndf.domains.queue import answers, plan, plan_decisions
from ndf.domains.run import record, status_signal


def with_unread(folder: Path, workflow_id: str, state: Mapping[str, Any]) -> dict[str, Any]:
    """周 `workflow_id` がまだ読んでいない承認の回答を反映した、計画 `state` の写し。受けられない回答は、周と同じく反映しない。
    記録の DB が無ければ、写しだけを返す（`plan.last_cycle` と同じ）。"""
    shown = copy.deepcopy(dict(state))
    if not durable.schema_of(folder / record.FILE):
        return shown
    with plan_decisions.guard_plan(folder):
        unread = durable.unread_messages(record.database_url(folder), workflow_id, plan.TOPIC)
    for message in unread:
        if not isinstance(message, dict) or message.get("kind") != answers.ANSWER or answers.REFUSED in message:
            continue
        entry = shown["repos"].get(str(message["repo"]))
        if entry is not None:
            answers.record_answer(entry, message)
    return shown


@contextmanager
def telling(folder: Path) -> Iterator[None]:
    """この中（周を流す間）、届いた回答で計画の見える状態が変わったら、周の耐久ステップの終わりを待たずに状態の合図を置く。
    状態の合図の保存先が渡されていなければ何もしない。"""
    if not os.environ.get(identity.env_name("status-signal")):
        yield
        return
    stop = threading.Event()
    teller = threading.Thread(target=_tell_while, args=(folder, stop), name="queue-answer-teller", daemon=True)
    teller.start()
    try:
        yield
    finally:
        stop.set()
        teller.join()


def _tell_while(folder: Path, stop: threading.Event) -> None:
    """`stop` まで、休みの間隔の半分ごとに `tell_unread` を行う（回答が届いてから 1 分以内に知らせる）。"""
    while not stop.wait(limits.value(plan.LIMIT, "interval") / 2):
        try:
            tell_unread(folder)
        except Exception as exc:  # noqa: BLE001 ファイル: 記録の DB を読めなくても周は続け、次の間隔で読み直す
            print(f"届いた承認の回答を読めない（次の間隔で読み直す）: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def tell_unread(folder: Path) -> None:
    """読まれていない回答で今の計画の見え方が変わるなら、状態の合図を置く。"""
    found = plan.last_cycle(folder)
    if found is None or not found.data:
        return
    shown = with_unread(folder, found.workflow_id, found.data)
    if shown != found.data:
        status_signal.tell_change(status_signal.PLAN, folder, shown)
