"""レビュー（`ndf cross-review run`）が結果 JSON の欠け（`gaps`）に載せる語と、止まった工程の続け方の問い合わせの区分（#5120）。

欠けを組む cross-review（`ndf.domains.crossreview.finish_decide`）と、欠けを読んで続け方を組む工程の層（`ndf.progress.run_failed`）が
同じ語を使う。工程の層は cross-review を読めない（子の表の向き）ので、両方が読めるこの層に 1 か所だけ置く。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

# 欠けの種類: 未解決の指摘・まだ直すか見送るかが決まっていない変更要求・MVV に反する指摘か根拠の記述の検査の状況
GAP_UNRESOLVED, GAP_UNHANDLED, GAP_MVV = "unresolved_finding", "unhandled_finding", "mvv_unresolved"
# 延長ラウンドが要るのに予備延長枠が残らない欠け（#4850 の決定 4）と、その名前の接頭辞（`extension_rounds>=<続けるのに要る値>`）
GAP_NO_EXTENSION, REQUIRED_PREFIX = "no_extension_round", "extension_rounds>="
# 延長枠切れの停止で、最後のラウンドの修正のコミットを相手役がまだ読んでいない欠けと、その名前
GAP_UNREVIEWED_FIX, UNREVIEWED_FIX_NAME = "unreviewed_fix", "last_round"
# `mvv_unresolved` のうち指摘でない欠けの名前: 最後のコミットで根拠の記述を確かめられなかった・PR に届いていない根拠の記述の誤り
CITATION_CHECK, UNSENT_CITATIONS = "citation_check", "unsent_citations"
# `.ndf/` の設定を書き換える承認の質問の区分（AskUserQuestion の `metadata.source`。共通原則の C7）
REDLINE_C7 = "ndf-ask:redline:C7"


def required_name(required: int) -> str:
    """延長枠切れの欠けの名前（`extension_rounds>=<続けるのに要る値>`）。読む側は `required_of`。"""
    return f"{REQUIRED_PREFIX}{required}"


def required_of(gaps: Sequence[Mapping[str, Any]]) -> Optional[int]:
    """延長枠切れの欠けの名前 `extension_rounds>=<整数>` の整数。形が違えば None。作る側は `required_name`。"""
    for g in gaps:
        name = g.get("name")
        if g.get("kind") == GAP_NO_EXTENSION and isinstance(name, str) and name.startswith(REQUIRED_PREFIX):
            digits = name.removeprefix(REQUIRED_PREFIX)
            return int(digits) if digits.isdigit() and int(digits) >= 1 else None
    return None
