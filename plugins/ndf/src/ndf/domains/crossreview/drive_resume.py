"""止まったラウンドからの再開の判定。`drive` から呼ぶ（`drive.py` をファイルの上限の内に収めるために分けた。#5304）。

`drive` を import せず、ラウンドを数える区分（`pool`）とレビューの条件（`basis_of`。HEAD の SHA から `scope_decide.Basis`）は
呼び手が渡す。状態ファイルへは書かない。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Optional

from ndf.domains.crossreview import scope_decide, store
from ndf.domains.crossreview import rounds_decide as rd

BasisOf = Callable[[str], scope_decide.Basis]


def stopped_tests(run: Any, plan: rd.RoundPlan, pool: str, basis_of: BasisOf) -> Optional[dict[str, Any]]:
    """今回の区分の最後のラウンドが `not_run` で止まり、HEAD とレビューの条件が同じなら、その記録（テストから続ける。#4850 の決定 6）。
    別の区分のラウンドが後にあっても続ける。通っても未解決の指摘が残れば、呼び手が修正のラウンドへ続ける。未対応の変更要求（`--findings`）か承認ゲートの変更要求の増加か、前のバージョンの記録の読み直し（`plan.reread`。r9-2）なら続けない。"""
    pooled = rd.in_pool(store.list_of(run.data, store.ROUNDS), pool)
    record = pooled[-1] if pooled else {}
    if plan.start is rd.Start.REJECTED or plan.reread or run.journal.pending(run.cfg.handed)[1]:
        return None
    head = run.g.rev_parse("HEAD")
    if not rd.tests_resume(record, head, True):
        return None
    return record if scope_decide.same_review(record, basis_of(head)) else None
