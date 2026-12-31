"""計画の周を裏のスレッドで休ませ、抜けるときに周を終わらせるテストの道具（#7835）。"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ndf.domains.queue import plan

from ._judge_answer import answer
from .test_queue_plan import Fake


@contextmanager
def resting(folder: Path, world: Fake, main: str) -> Iterator[threading.Thread]:
    """`folder` の計画の次の周を裏で回す。抜けるときに要望を送って休みを終わらせ、スレッドの終わりを待つ。

    `stop_dbos` は呼び手が直接呼んだ周の終わりを待たない。休んだままのスレッドは次のテストの DBOS と `world` を使って回り続ける。"""
    thread = threading.Thread(target=plan.turn, args=(folder, world), daemon=True)
    thread.start()
    try:
        yield thread
    finally:
        world.answers.append(answer())
        plan.send_message(folder, {"kind": "request", "repo": main, "text": "休みを終える", "at": "t"})
        thread.join(60)
        assert not thread.is_alive(), "計画の周が終わらない"
