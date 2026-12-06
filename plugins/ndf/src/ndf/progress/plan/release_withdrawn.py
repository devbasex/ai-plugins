"""まとめたリリースの質問を取り下げた世代の残り（#5119 の I6）。

取り下げは利用者の回答を待たずに起きるので、その世代のリモートのブランチ・手元の作業場所・ローカルのブランチは自動では消さない。
読んで知らせるだけで、取り下げの時（`release_settle` の `release_leftover`）と、次の組み立ての開始（`release_assemble._start` の
`release_stuck`）が使う。次の組み立てを止めるのは、そのブランチと同じ名前のブランチを作り得るときだけである（PR 5212 の r14-3）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.core import branch_strategy

# 残りを知らせる文。残すなら知らせを閉じるだけでよく、消すときだけ承認を得る
LEFT = (
    "質問を取り下げた版上げの残り: {left}。耐久ワークフローはこれらを自動では消さない。次の組み立てが同じ名前のブランチを作るときだけ、"
    "その組み立てが止まる。残すなら知らせを閉じてよい。消すときは、残したいファイル（無視対象のファイルを含む）とコミットを退避し、"
    "消す対象と HEAD を示して利用者の承認を得る（release Skill の bump-branch-cleanup.md）"
)


def left_in(record: Mapping[str, Any], ports: Any, unsure: tuple[type[BaseException], ...] = ()) -> Optional[tuple[Optional[str], str]]:
    """取り下げた世代 `record` の残り:（リモートのブランチの先頭, リモートと手元の残りを並べた知らせる文）。無ければ None。

    手元を読む `local_left` が `unsure` の例外を上げたら、未確認の場所と理由を残りとして載せる（取り下げの記録を止めない。r14-6）。
    同じ名前のブランチを作る組み立ての前には、`blocking` が `unsure` を渡さずに読み直す。"""
    branch = record.get("branch")
    if not branch:
        return None
    now = ports.branch_head(str(branch))
    try:
        local = ports.local_left(str(branch))
    except unsure as exc:
        local = f"手元の作業場所とローカルのブランチ {branch}（未確認: {exc}）"
    parts = [*([f"リモートのブランチ {branch}（HEAD {now}）"] if now else []), *([local] if local else [])]
    return (now, LEFT.format(left="・".join(parts))) if parts else None


def blocking(request: Any, prs: Sequence[str], ports: Any) -> Optional[str]:
    """次の組み立て（CD へ `prs` を渡す）を止める理由。`request` は最後の版上げの記録（`lane.Request`。None も受ける）。

    `request` が取り下げた `release_ready` で、そのブランチと同じ名前を次の組み立てが作り得て、リモートか手元に残っていれば理由の文。
    名前がぶつからなければ外を読まずに None。`ports` は `release_assemble.Ports`（`branch_head`・`local_left`）。"""
    if request is None or not request.withdrawn or not request.body.get("branch"):
        return None
    if not _collides(str(request.body["branch"]), prs):
        return None
    left = left_in(request.body, ports)
    return None if left is None else f"同じ名前のブランチを作るので、組み立てを始めない。{left[1]}"


def _collides(branch: str, prs: Sequence[str]) -> bool:
    """次の組み立てが `branch` と同じ名前のブランチを作り得るか。

    まとめの PR のブランチは、CD が入れた PR の番号から名前を決めるので、残りの番号がすべて渡す PR に含まれるときだけぶつかり得る。
    版上げのブランチの名前は CD が決める版数で決まり、組む前には分からないので、ぶつかり得るとみなす。"""
    numbers = branch_strategy.bundle_numbers(branch)
    if numbers is None:
        return True
    sent = {int(str(p).split("@", 1)[0]) for p in prs}
    return set(numbers) <= sent
