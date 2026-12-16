"""GitHub の上で人が行う承認（レビュー）とマージ: 待つかの判定と、待つ間に人へ見せる値（#6011）。

ブランチ戦略の設定の `merge.actor` が `human` なら NDF はマージを送らず、`approval.via` が `review` なら承認を GitHub のレビューで読む。
どちらも `ndf run --approve` では進まない。既存の手続きを迂回しないためである。待ちの材料は `approval` の `on_github` に置く。
`ndf run`（`gate`）・版上げ（`release`）・`ndf supervisor`（`queue.world`）が同じ判定を使う。
"""

from __future__ import annotations

from typing import Any, Optional

from ndf.adapters import github, github_merge
from ndf.adapters.github import WRITE_PERMISSIONS, text_of
from ndf.adapters.github_pulls import pull_url

# 待つもの: 人のマージ・GitHub のレビューの承認
MERGE, REVIEW = "merge", "review"
# 承認の材料のうち、GitHub の上で人がすることを待つときだけある項目
KEY = "on_github"
_HOW = {
    MERGE: "GitHub で人が {url} をマージするのを待っている（NDF はマージしない）",
    REVIEW: "GitHub で人が {url} の先頭 {head} をレビューで承認するのを待っている",
}
_DECISION = (
    "query($owner: String!, $name: String!, $number: Int!) {"
    " repository(owner: $owner, name: $name) { pullRequest(number: $number) { reviewDecision } } }"
)
# GitHub の `reviewDecision`: 必須のレビューの承認が足りない・変更の要求が残っている
_REQUIRED, _CHANGES = "REVIEW_REQUIRED", "CHANGES_REQUESTED"
# 人ごとの最後の判定として数えるレビューの状態（コメントだけのレビューは判定に数えない）
REVIEW_VERDICTS = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})


class ReviewMissing(Exception):
    """GitHub のレビューの承認が足りないので、PR をマージできない。コードの失敗ではないので、AI に直させず人を待つ。"""


def wait_note(wait: str, repo: str, pr: int, head: str) -> dict[str, Any]:
    """承認の材料の `on_github` の値。`wait` は待つもの（`MERGE`・`REVIEW`）、`how` は人へ見せる文。"""
    url = pull_url(repo, pr)
    return {"wait": wait, "pr": pr, "url": url, "head": head, "how": _HOW[wait].format(url=url, head=head[:12])}


def _decision(hub: github.GitHub, pr: int) -> Optional[str]:
    found = hub.repository(_DECISION, {"number": pr})["pullRequest"]["reviewDecision"]
    return None if found is None else str(found)


def review_commit(hub: github.GitHub, number: int) -> str | None:
    """`approval.via: review` の承認: write 以上の権限を持つ人の最新の承認のレビューのコミット（無ければ None）。

    人ごとに最後の判定（`REVIEW_VERDICTS`）だけを数え、承認の後に同じ人が変更要求していれば前の承認を使わない（GitHub の
    レビューの判定と同じ数え方）。"""
    last: dict[str, dict] = {}
    for r in sorted((r for r in hub.reviews(number) if isinstance(r, dict)), key=lambda r: text_of(r.get("submitted_at"))):
        if r.get("state") in REVIEW_VERDICTS:
            user = r.get("user")
            last[text_of(user.get("login")) if isinstance(user, dict) else ""] = r
    got = [
        r
        for login, r in last.items()
        if r.get("state") == "APPROVED" and text_of(r.get("commit_id")) and login and hub.permission(login) in WRITE_PERMISSIONS
    ]
    if not got:
        return None
    return text_of(max(got, key=lambda r: text_of(r.get("submitted_at")))["commit_id"]).lower()


def head_reviewed(hub: github.GitHub, pr: int, head: str) -> bool:
    """write 以上の権限を持つ人の最新の承認が先頭 `head` を指し、GitHub の求めるレビューも足りているか。"""
    return review_commit(hub, pr) == head.lower() and _decision(hub, pr) not in (_REQUIRED, _CHANGES)


def settled(hub: github.GitHub, note: dict[str, Any]) -> bool:
    """待っていたこと（`wait_note` の値）が済み、`ndf run` の続きを流せるか。閉じた PR も、続きの実行が理由を出せるように真にする。"""
    pull = hub.pull(note["pr"])
    if pull.merged or pull.state != "open":
        return True
    return note["wait"] == REVIEW and head_reviewed(hub, pull.number, pull.head_sha)


def send_merge(hub: github.GitHub, pull: github.Pull, method: Optional[str]) -> github_merge.MergeOutcome:
    """PR `pull` のマージを、読んだ先頭で送る。レビューの承認が足りなければ `ReviewMissing`。

    必須の承認が足りない PR は、要求を送らずに止める。管理者の権限で動いていると、GitHub が断らずに保護を迂回してマージするためである。
    変更の要求は、必須でないリポジトリではマージを止めないので、断られたときだけ理由とみなす。"""
    decision = _decision(hub, pull.number)
    if decision == _REQUIRED:
        raise ReviewMissing(f"#{pull.number} に必須のレビューの承認が無い")
    outcome = hub.merge(pull.number, expect_head=pull.head_sha, method=method)
    sent = outcome.merged or outcome.kind == github_merge.MERGE_QUEUE_PENDING
    if not sent and not outcome.behind and outcome.kind != "base_conflict" and decision == _CHANGES:
        raise ReviewMissing(f"#{pull.number} に変更の要求が残っている: {outcome.detail}")
    return outcome
