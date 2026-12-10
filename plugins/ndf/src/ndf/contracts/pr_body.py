"""PR の本文の部品の表（`contracts/domains/pr-body.json`）から、セクションを終える行の頭を読む。

版上げの PR の変更点（`domains/release/notes_decide`）と画面モックの判定（`domains/records/screen_mock_rules`）の両方が読むので、
最下層の contracts に置く。
"""

from __future__ import annotations

from typing import Optional

from ndf.contracts import facts

# PR の本文の部品の表
PR_BODY = "pr-body"


def stop_heads(after: Optional[int] = None) -> tuple[str, ...]:
    """セクションを終える行の頭（`kind` が `section` でない部品。行のマーカーと署名）。`after` があれば `order` がそれより大きいものだけ。"""
    return tuple(r["text"] for r in facts.rows(PR_BODY) if r["kind"] != "section" and (after is None or r["order"] > after))
