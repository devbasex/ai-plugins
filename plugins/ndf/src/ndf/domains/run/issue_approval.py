"""Issue の承認の検証（#7580）: 作成者・編集の履歴・証跡から、Issue を流してよいかと、開発する AI へ渡してよい基準の内容を決める。

管理先を読むだけで、書き込まない。計画や実行の記録は見ず、照らすたびに管理先から読む。流してよいラベルも見ない。
編集した人だけを先に読み、すべて本人なら今の内容をそのまま基準の内容にする。バージョンの全文と証跡を読むのは、ほかの人が書いているときだけである。

進め方（`issue_admission`）と、`ndf run` の口（`issue_gate`）と、`ndf issues`（`issues_cli`）と、計画に入れる前の検証（`queue.admission_world`）が呼ぶ。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import NamedTuple, Optional

from ndf.domains.run import issue_authorship, issue_members, issue_trail
from ndf.domains.run.issue_authorship import Baseline, Difference
from ndf.domains.run.issue_history import Authorship, Comment
from ndf.domains.run.issue_members import Members, Role
from ndf.domains.run.trackers import FAILURES, Tracker

# 本人が却下した Issue を流さない理由
REJECTED_WHY = "本人が却下した"
# 明らかに危険と判定した Issue を流さない理由（開き直されても、本人が承認するまで同じ）
DANGEROUS_WHY = "危険な頼みと判定して閉じた"


class State(StrEnum):
    """検証の回答。流してよいのは OK だけ。"""

    OK = "ok"
    NEEDS_CHECK = "needs_check"
    REJECTED = "rejected"
    DANGEROUS = "dangerous"
    UNREADABLE = "unreadable"


class Verdict(NamedTuple):
    """検証の回答 `state` と、流せない理由 `why`（人が読む文。流せるなら空）。

    `now` は照らした今の内容、`base` は基準の内容（作れなければ None）、`trail` は照らした有効な決定、`members` は照らした区分である。
    読めなかったものは None。`since` は基準の内容の始まりの時刻（`look_at`）、`cause` は管理先を読めなかった失敗、
    `approvals` は承認が効いているときの、有効な承認の証跡（新しい順）。"""

    state: State
    why: str = ""
    now: Optional[Authorship] = None
    base: Optional[Baseline] = None
    trail: Optional[issue_trail.Trail] = None
    members: Optional[Members] = None
    since: Optional[str] = None
    cause: Optional[Exception] = None
    approvals: tuple[issue_trail.Trail, ...] = ()


def look_at(issues: Tracker, number: int, now: datetime, since: Optional[str] = None) -> Verdict:
    """Issue `number` を管理先から読んで照らす。作成者・題・本文・編集の履歴・証跡のどれかを読めなければ UNREADABLE。
    `since` があれば、その時刻の題と本文を基準の内容の始まりにし、それより後の書き換えだけを見る（守りを入れた時に既に開発中だった実行）。"""
    try:
        return _read_and_judge(issues, number, now, since)
    except FAILURES as exc:
        return Verdict(State.UNREADABLE, f"管理先から読めない: {exc}", cause=exc)


def _read_and_judge(issues: Tracker, number: int, now: datetime, since: Optional[str]) -> Verdict:
    me = issues.my_id()
    if me is None:
        return Verdict(State.UNREADABLE, "本人（NDF が使う管理先の利用者）を読めない")
    found = issues.authorship(number, texts=False)
    versions = [v for v in (*found.titles, *found.bodies) if since is None or issue_authorship.is_after(v, since)]
    if found.settled and all(v.by == me for v in versions):
        return Verdict(State.OK, "", found, Baseline(found.title, found.body, ()), None, Members(me), since)
    found = _settled_history(issues, number)
    if found is None:
        return Verdict(State.UNREADABLE, "編集の履歴の最新のバージョンが、今の題か本文と違う")
    members = issue_members.read_members(me, issues.trust_source() is not None, now)
    # 本人が作成し、害の無い書き換えだけの Issue は、証跡を読めなくても流れる
    alone = judge_approval(found, (), members, "", since)
    if alone.state is State.OK:
        return alone
    return judge_approval(found, issues.written_comments(number), members, issue_trail.trail_issue(issues.repo, issues.ref(number)), since)


def _settled_history(issues: Tracker, number: int) -> Optional[Authorship]:
    """バージョンの全文まで読んだ履歴。最新のバージョンが今の内容と違えば、書き換えの途中を読んだとみて、1 回だけ読み直す。"""
    return next((found for found in (issues.authorship(number, texts=True) for _ in range(2)) if found.settled), None)


def judge_approval(now: Authorship, comments: Sequence[Comment], members: Members, issue: str, since: Optional[str] = None) -> Verdict:
    """読んだ履歴 `now` とコメント `comments` から照らす。`issue` は証跡に書かれているはずの Issue の名前（`issue_trail.trail_issue`）。"""
    trail = issue_trail.decision(comments, members.me, issue)
    is_approved = trail is not None and trail.kind == issue_trail.APPROVED
    approvals = tuple(issue_trail.approvals(comments, members.me, issue)) if is_approved else ()
    base = issue_authorship.build_baseline(now, members, issue_trail.adopted(comments, members, issue), approvals, since)
    fits = base is not None and issue_authorship.baseline_difference(base, now) is not Difference.TEXT
    # 守りの前から開発中のものは、書き換えが無ければ、作成した人によらず続ける
    state, why = _decided_state(now, trail, fits, since is not None or members.role(now.creator) is Role.ME)
    if state is State.NEEDS_CHECK and base is None and members.role(now.creator) is Role.ME:
        why = "本人の書いた内容をたどるのに必要なバージョンが無い"
    return Verdict(state, why, now, base, trail, members, since, approvals=approvals)


def _decided_state(now: Authorship, trail: Optional[issue_trail.Trail], fits: bool, mine: bool) -> tuple[State, str]:
    """有効な決定 `trail` と、今の内容が基準の内容に合うか `fits`・本人の Issue として扱うか `mine` から決める回答と理由。"""
    if fits and mine:
        return State.OK, ""
    if trail is not None and trail.kind == issue_trail.REJECTED:
        return State.REJECTED, REJECTED_WHY
    if trail is not None and trail.kind == issue_trail.DANGEROUS and issue_authorship.still_matches(now, str(trail.content)):
        return State.DANGEROUS, DANGEROUS_WHY
    return (State.OK, "") if fits else (State.NEEDS_CHECK, "本人のほかの人が書いた、確かめていない内容がある")
