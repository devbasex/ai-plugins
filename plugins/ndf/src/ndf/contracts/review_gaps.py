"""レビュー（`ndf cross-review run`）が結果 JSON の欠け（`gaps`）に載せる語と、止まった工程の続け方の問い合わせの区分（#5120）。

欠けを組むのは cross-review（`ndf.domains.crossreview.finish_decide`）である。
"""

from __future__ import annotations


# 欠けの種類: 未解決の指摘・まだ直すか見送るかが決まっていない変更要求・MVV に反する指摘か根拠の記述の検査の状況
GAP_UNRESOLVED, GAP_UNHANDLED, GAP_MVV = "unresolved_finding", "unhandled_finding", "mvv_unresolved"
# 延長ラウンドが要るのに予備延長枠が残らない欠け（#4850 の決定 4）と、その名前の接頭辞（`extension_rounds>=<続けるのに要る値>`）
GAP_NO_EXTENSION, REQUIRED_PREFIX = "no_extension_round", "extension_rounds>="
# 延長枠切れの停止で、最後のラウンドの修正のコミットを相手役がまだ読んでいない欠けと、その名前
GAP_UNREVIEWED_FIX, UNREVIEWED_FIX_NAME = "unreviewed_fix", "last_round"
# `mvv_unresolved` のうち指摘でない欠けの名前: 最後のコミットで根拠の記述を確かめられなかった・PR に届いていない根拠の記述の誤り
CITATION_CHECK, UNSENT_CITATIONS = "citation_check", "unsent_citations"


def required_name(required: int) -> str:
    """延長枠切れの欠けの名前（`extension_rounds>=<続けるのに要る値>`）。読む側は `required_of`。"""
    return f"{REQUIRED_PREFIX}{required}"
