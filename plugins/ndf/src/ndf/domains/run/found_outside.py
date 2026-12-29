"""AI の工程が見つけた範囲外の Issue を `ndf run` の記録に残す（#7568）。

起票はしない。オーガナイザーへは、`ndf run` の結果の `items` と、`ndf supervisor` の計画の事象（`queue.events.note_out_of_scope`）が届ける。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from ndf.domains.hooks import out_of_scope


def keep_found(job: Any, found: Sequence[Mapping[str, Any]]) -> None:
    """見つけたもの `found` を、進めている Issue（`flow.Job`）の記録へ足す。直しの後の読み直しなどで同じものが来ても重ねない。"""
    kept = out_of_scope.found_in(job.data)
    added = [dict(row) for row in found if row not in kept]
    if added:
        job.save(**{out_of_scope.KEY: [*kept, *added]})
