"""GitHub の上で人が行う承認（レビュー）とマージ: 待つかの判定と、待つ間に人へ見せる値（#6011）。

ブランチ戦略の設定の `merge.actor` が `human` なら NDF はマージを送らず、`approval.via` が `review` なら承認を GitHub のレビューで読む。
どちらも `ndf run --approve` では進まない。既存の手続きを迂回しないためである。待ちの材料は `approval` の `on_github` に置く。
`ndf run`（`gate`）・版上げ（`release`）・`ndf supervisor`（`queue.world`）が同じ判定を使う。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, NamedTuple, Optional

from ndf.adapters import ci, github, github_merge, github_queue
from ndf.adapters.github import WRITE_PERMISSIONS, text_of
from ndf.adapters.github_pulls import pull_url
from ndf.contracts import limits
from ndf.core import production_merge
from ndf.testing import means

# 待つもの: 人のマージ・GitHub のレビューの承認
MERGE, REVIEW = "merge", "review"
# 承認の材料のうち、GitHub の上で人がすることを待つときだけある項目
KEY = "on_github"
# 承認の材料のうち、遊んで確かめる回答（`run.play` の質問）を待つときだけある項目（#6702）
PLAY = "playtest"
_HOW = {
    MERGE: "GitHub で人が {url} をマージするのを待っている（NDF はマージしない）",
    REVIEW: "GitHub で人が {url} の先頭 {head} をレビューで承認するのを待っている",
}
_DECISION = (
    "query($owner: String!, $name: String!, $number: Int!) {"
    " repository(owner: $owner, name: $name) { pullRequest(number: $number) { reviewDecision } } }"
)
# GitHub の `reviewDecision`: 必須のレビューの承認が足りない・変更の要求が残っている・足りている
_REQUIRED, _CHANGES, _APPROVED = "REVIEW_REQUIRED", "CHANGES_REQUESTED", "APPROVED"
# 人ごとの最後の判定として数えるレビューの状態（コメントだけのレビューは判定に数えない）
REVIEW_VERDICTS = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})


def awaited_elsewhere(approval: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """`--approve`・`--reject` では進まず、外で済むのを待つ材料（GitHub の上の承認かマージ・遊んで確かめる回答）の値。`how` は人へ見せる文。
    回答で進む承認なら None。"""
    return approval.get(KEY) or approval.get(PLAY)


class Ended(NamedTuple):
    """外で終わった承認待ち: PR がマージされたか（`merged`。閉じただけなら偽）と、人へ見せる文（`said`）。"""

    merged: bool
    said: str


class ReviewMissing(Exception):
    """GitHub のレビューの承認が足りないので、PR をマージできない。コードの失敗ではないので、AI に直させず人を待つ。"""


def wait_note(wait: str, repo: str, pr: int, head: str, since: Optional[str] = None, bots: Sequence[str] = ()) -> dict[str, Any]:
    """承認の材料の `on_github` の値。`wait` は待つもの（`MERGE`・`REVIEW`）、`how` は人へ見せる文。

    `since` は、その時刻より後の承認のレビューだけを数えるときにだけ、`bots` は、承認を数える bot があるときにだけ持つ（`head_reviewed`）。"""
    url = pull_url(repo, pr)
    note = {"wait": wait, "pr": pr, "url": url, "head": head, "how": _HOW[wait].format(url=url, head=head[:12])}
    if bots:
        note |= {"how": f"{note['how']}。設定した bot（{', '.join(bots)}）の承認も数える", "bots": list(bots)}
    if since is not None:
        note |= {"how": f"{note['how']}。PR の宛て先を変えたので、{since} より後の承認だけを数える", "since": since}
    return note


def _decision(hub: github.GitHub, pr: int) -> Optional[str]:
    found = hub.repository(_DECISION, {"number": pr})["pullRequest"]["reviewDecision"]
    return None if found is None else str(found)


def _reviewed_since(review: dict[str, Any], since: Optional[str]) -> bool:
    """レビューが時刻 `since` より後に出されたか。`since` が None なら真。"""
    return since is None or datetime.fromisoformat(text_of(review.get("submitted_at"))) > datetime.fromisoformat(since)


def _approvals(hub: github.GitHub, number: int, since: Optional[str]) -> dict[str, dict]:
    """承認しているレビューの書き手（人か bot）の login → そのレビュー。権限は見ない。

    書き手ごとに最後の判定（`REVIEW_VERDICTS`）だけを数え、承認の後に同じ書き手が変更要求していれば前の承認を使わない（GitHub の
    レビューの判定と同じ数え方）。`since` があれば、その時刻より後の承認だけを使う。前の宛て先への承認で、新しい宛て先へ
    マージしないためである（#7022）。"""
    last: dict[str, dict] = {}
    for r in sorted((r for r in hub.reviews(number) if isinstance(r, dict)), key=lambda r: text_of(r.get("submitted_at"))):
        if r.get("state") in REVIEW_VERDICTS:
            user = r.get("user")
            last[text_of(user.get("login")) if isinstance(user, dict) else ""] = r
    return {
        login: r
        for login, r in last.items()
        if r.get("state") == "APPROVED" and text_of(r.get("commit_id")) and login and _reviewed_since(r, since)
    }


def _commit(review: dict[str, Any]) -> str:
    return text_of(review["commit_id"]).lower()


def head_reviewed(hub: github.GitHub, pr: int, head: str, since: Optional[str] = None, bots: Sequence[str] = ()) -> bool:
    """`approval.via: review` の承認が、PR の先頭 `head` にあるか（`since` があれば、その時刻より後の承認だけを数える）。

    write 以上の権限を持つ人の最新の承認が `head` を指し、GitHub の求めるレビューも足りていれば真。
    設定の bot（`bots`。`approval.bots`）の承認は、`head` を指し、GitHub の `reviewDecision` が `APPROVED` のときだけ数える。
    bot は権限の照会が `none` を返すので、権限でなく設定で信用を決める（#7047）。"""
    approvals = _approvals(hub, pr, since)
    if any(login in bots and _commit(r) == head.lower() for login, r in approvals.items()) and _decision(hub, pr) == _APPROVED:
        return True
    people = [r for login, r in approvals.items() if login not in bots and hub.permission(login) in WRITE_PERMISSIONS]
    if not people or _commit(max(people, key=lambda r: text_of(r.get("submitted_at")))) != head.lower():
        return False
    return _decision(hub, pr) not in (_REQUIRED, _CHANGES)


def settled(hub: github.GitHub, note: dict[str, Any]) -> bool:
    """待っていたこと（`wait_note` の値）が済み、`ndf run` の続きを流せるか。閉じた PR も、続きの実行が理由を出せるように真にする。"""
    pull = hub.pull(note["pr"])
    if pull.merged or pull.state != "open":
        return True
    bots = note["bots"] if "bots" in note else ()
    return note["wait"] == REVIEW and head_reviewed(hub, pull.number, pull.head_sha, note.get("since"), bots)


class Hooks(NamedTuple):
    """`send_merge` が途中で呼ぶ関数。

    `tell` は、チェックの終わりを待つ理由を受け取り、待ち終えたら None を受け取る（None なら残さない）。
    `on_round` は、待つ間に CI を読むたびに呼ぶ（`ci.Watch`。PR の衝突に気づいて待ちを抜ける。#6947）。
    `before` は、送り直しを含めて送る直前のたびに呼ぶ（例外なら送らない。#7595）。"""

    tell: Optional[Callable[[Optional[str]], None]] = None
    on_round: Optional[Callable[[ci.Reading, float], None]] = None
    before: Callable[[], None] = lambda: None


def send_merge(
    hub: github.GitHub,
    pull: github.Pull,
    method: Optional[str],
    seconds: float = 0.0,
    hooks: Hooks = Hooks(),
    appear: bool = False,
) -> github_merge.MergeOutcome:
    """PR `pull` のマージを、読んだ先頭で送る。レビューの承認が足りなければ `ReviewMissing`。

    必須の承認が足りない PR は、要求を送らずに止める。管理者の権限で動いていると、GitHub が断らずに保護を迂回してマージするためである。
    変更の要求は、必須でないリポジトリではマージを止めないので、断られたときだけ理由とみなす。

    必須のチェックが待機か実行中という理由で断られたら、そのチェックが終わるまで待って送り直す（合わせて `seconds` 秒まで。#6822）。
    `appear` なら、まだ登録されていないという理由でも、現れて通るまで同じ上限で待つ。"""
    decision = _decision(hub, pull.number)
    if decision == _REQUIRED:
        raise ReviewMissing(f"#{pull.number} に必須のレビューの承認が無い")

    def resend() -> github_merge.MergeOutcome:
        hooks.before()
        sent = hub.merge(pull.number, expect_head=pull.head_sha, method=method)
        return sent._replace(pending=sent.expected) if appear and not sent.pending else sent

    def watch(names: Sequence[str], left: float) -> ci.WatchResult:
        reader = ci.watch_head(hub, pull.head_sha, list(names), [], appear)
        return ci.Watch(reader, left, on_round=hooks.on_round, clock=time.monotonic, sleep=time.sleep).run()

    outcome = resend()
    if outcome.pending:
        outcome = _after_checks(pull.number, outcome, time.monotonic() + seconds, hooks.tell or (lambda _: None), watch, resend)
    sent = outcome.merged or outcome.kind == github_merge.MERGE_QUEUE_PENDING
    if not sent and not outcome.behind and outcome.kind != "base_conflict" and decision == _CHANGES:
        raise ReviewMissing(f"#{pull.number} に変更の要求が残っている: {outcome.detail}")
    return outcome


def _after_checks(
    number: int,
    outcome: github_merge.MergeOutcome,
    until: float,
    tell: Callable[[Optional[str]], None],
    watch: Callable[[Sequence[str], float], ci.WatchResult],
    resend: Callable[[], github_merge.MergeOutcome],
) -> github_merge.MergeOutcome:
    """断りの理由の必須のチェック（`outcome.pending`）が終わるまで `watch` で待ってマージを `resend` で送り直し、最後の結果を返す。
    `until`（`time.monotonic` の値）まで待つ。チェックが通らない（落ちた・現れない）か、上限を使い切れば、送り直さずに最後の断りを返す。"""
    try:
        while outcome.pending and (left := until - time.monotonic()) > 0:
            names = ", ".join(outcome.pending)
            state = "まだ登録されていないか終わっていない" if outcome.expected else "待機か実行中な"
            tell(f"#{number} のマージを、必須のチェック {names} が{state}ので断られた。終わるのを待って送り直す")
            watched = watch(outcome.pending, left)
            if watched.reading.verdict != ci.Verdict.PASSED:
                return outcome
            if watched.rounds == 1:  # 読んだ時にはもう通っていた: GitHub の判定が追いつくまで間を置いて送る（送り直しを詰めない）
                time.sleep(min(float(limits.policy("test-triage.check-wait").interval), max(0.0, until - time.monotonic())))
            outcome = resend()
    finally:
        tell(None)
    return outcome


def _required_at(hub: github.GitHub, ref: str) -> set[str]:
    """`ref` にコミットされた設定の必須のチェックのキー（`ci.required_key`）。設定が無ければ空。"""
    text = github_queue.contents_text(hub, hub.repo, production_merge.PROJECT_FILE, ref)
    return set(map(ci.required_key, means.decide(json.loads(text)).required)) if text is not None else set()


def dropped_checks(hub: github.GitHub, pull: github.Pull, missing: Sequence[str]) -> set[str]:
    """現れない必須のチェックのキー `missing` のうち、PR のマージ先のブランチで必須でなくなったもの（#7339）。

    分岐点の設定にあり、マージ先の今の設定に無いものだけを返す。分岐点にも無いものは作業ブランチが足したチェックなので含めない。"""
    gone = set(missing) - _required_at(hub, pull.base_ref)
    return gone & _required_at(hub, hub.merge_base(pull.base_ref, pull.head_sha)) if gone else gone
