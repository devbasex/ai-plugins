"""まとめたリリースの質問を取り下げた世代の残り（#5119 の I6）。

取り下げは利用者の回答を待たずに起きるので、その世代のリモートのブランチ・手元の作業場所・ローカルのブランチは自動では消さない。
読んで知らせるだけで、取り下げの時（`release_settle` の `release_leftover`）と、次の組み立ての開始（`release_assemble` の
`release_stuck`）が使う。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

# 残りを知らせる文。利用者が残したい作業を退避してから、承認を得て消す
LEFT = (
    "質問を取り下げた版上げの残り: {left}。耐久ワークフローはこれらを自動では消さない。同じバージョンを組み直すと、同じ名前の"
    "ブランチとぶつかって止まる。作業場所に残したいファイル（無視対象のファイルを含む）とコミットがあれば退避し、消す対象と HEAD を"
    "示して利用者の承認を得てから消す（release-steps.md の「版上げのブランチを削除する」）"
)


def left_of(request: Any, ports: Any) -> Optional[tuple[Optional[str], str]]:
    """`request`（閉じたリクエスト。None も受ける）が取り下げた `release_ready` で、残りがあれば（リモートのブランチの先頭, 知らせる文）。

    取り下げたものでないか、何も残っていなければ None。`ports` は `release_assemble.Ports`（`branch_head`・`local_left`）。"""
    if request is None or not request.withdrawn:
        return None
    return left_in(request.body, ports)


def left_in(record: Mapping[str, Any], ports: Any) -> Optional[tuple[Optional[str], str]]:
    """取り下げた世代 `record` の残り:（リモートのブランチの先頭, リモートと手元の残りを並べた知らせる文）。無ければ None。"""
    branch = record.get("branch")
    if not branch:
        return None
    now = ports.branch_head(str(branch))
    local = ports.local_left(str(branch))
    parts = [*([f"リモートのブランチ {branch}（HEAD {now}）"] if now else []), *([local] if local else [])]
    return (now, LEFT.format(left="・".join(parts))) if parts else None
