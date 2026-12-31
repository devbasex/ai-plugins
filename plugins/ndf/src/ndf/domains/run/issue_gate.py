"""`ndf run` が Issue の題と本文を、承認の検証を通して読む口（#7595）。

フィーチャートグル `features.issue_approval` が On（既定）のときだけ、流す Issue ごとに `put_gate` が口（`Gate`）を `Outside.gates` に置く。
Off の間と、即時修正の PR には置かず、今の題と本文をそのまま読む。

| 読む所 | 口 | ほかの人の書き換えがあるとき |
| --- | --- | --- |
| 工程を始める前・AI への指示・PR を出す前・マージを送る直前 | `admit` | 確かめと承認の進め方（`issue_admission`）を通す。流せなければ `NotAdmitted` で止まる |
| 工程の途中で、機械が条件の行などを読む所 | `known` | 確かめずに、基準の内容だけを返す（動いている工程を止めない） |

AI への指示に載せるコメントは、`comments` が `issue_comment_admission` で確かめて選ぶ（#7682）。渡せないものがあっても、工程は止めない。
ただし、取り入れて渡したコメントを書いた人がメンバーの一覧から外れたら、`admit` が止めて本人へ聞く。使わないと決まったものは、外して実装の
工程から作り直す（#7683）。取り入れた文のある Issue の変更が守りのファイルに触れていれば、マージを送る直前に `refuse_guarded` が止めて聞く。
だれの何を取り入れ、何を使わなかったかは、`pull_note` が PR の本文の文にする。

`admit` と `known` は、どちらも基準の内容（本人が書いたか承認した文と、取り入れた文）だけを返すので、承認の無い文は工程に渡らない。
実装の工程が AI へ渡した基準の内容の証跡（承認と取り入れ）は、記録の `BUILT` に残す。その後の工程の始まりかマージの直前に、残していない証跡が
分かれば、変更の承認の後でも、その差分を理由に持って実装の工程へ戻る（`refuse_unbuilt`。#7681）。

GitHub の上限か一時的な失敗で読めない間は、承認の止まりにせず、待って読み直す（`_wait_readable`。#7855）。待っても読めなければ、承認を求めない
止まり（`TrackerUnread`。種類 `outage`）にする。

止まりは種類 `issue_approval` と止まった工程を残し、承認の後にもう一度実行すると、その工程から続く。
"""

from __future__ import annotations

import copy
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional, TypeVar

from ndf.adapters import http
from ndf.adapters.git import Git
from ndf.adapters.github_pulls import pull_url
from ndf.contracts import limits
from ndf.core import settings
from ndf.domains.ask import issue_ask, window
from ndf.domains.run import (
    claims,
    flow,
    issue_admission,
    issue_approval,
    issue_check,
    issue_comment_admission,
    issue_comments,
    issue_guard,
    issue_pull_note,
    issue_trail,
    keeping,
    outage,
    queue_slot,
    record,
    step_settings,
    stops,
)
from ndf.domains.run.ai import Failed
from ndf.domains.run.flow import DONE, ISSUE_CHECKS, Job
from ndf.domains.run.issue_authorship import Baseline, Taken
from ndf.domains.run.issue_comments import Handed
from ndf.domains.run.outside import NotAdmitted, TrackerUnread
from ndf.domains.run.spend import Spend
from ndf.domains.run.trackers import FAILURES

_T = TypeVar("_T")

# 管理先を読めるようになるのを待つ長さと間隔の、上限の設定の名前
WAIT = "run.tracker-read"
FEATURE = f"{settings.FEATURES}.issue_approval"
# 記録の項目: 守りの効き始め。`since` は、守りを入れた時に既に開発中だった実行を初めて扱った時刻で、始めから守る実行なら None
MARK, SINCE = "issue_approval", "since"
# 題と本文の覚え（`ISSUE_CHECKS`）の中の、コメントの覚え（`issue_comment_admission.admit_comments` の `kept`）
COMMENT_CHECKS = "comment_checks"
# 記録の項目: 本人の承認なしで取り入れて AI へ渡した、メンバーのコメント。証跡（`adopted`）と同じ形の行に、コメントの ID を足したもの
ADOPTED_COMMENTS = "adopted_comments"
# 記録の項目: 実装の工程の AI へ渡した基準の内容に入れた、題と本文の証跡の名前（`issue_authorship.Taken.key`）
BUILT = "built_trails"
# 記録の項目: 本人がマージを承認した、守りのファイルの差分の識別値（`issue_guard.Change.digest`）
GUARD_APPROVED = "guard_approved"


def is_on(main: Path) -> bool:
    """Issue の題と本文の承認を照らす守りが On か。"""
    return bool(step_settings.opened(main).resolve(FEATURE).value)


def put_gate(job: Job) -> None:
    """守りが On なら、作業の Issue の題と本文を読む口を置き、守りの効き始めを記録に残す。もう残していれば変えない。

    本人が番号を挙げたとみなすのは、`ndf supervisor` の外で起動した `ndf run` である。"""
    if record.QUICK_FIX in job.data or not is_on(job.main):
        return
    if MARK not in job.data:
        job.data = {**job.data, MARK: {SINCE: record.now() if job.data["times"] else None}}
    job.outside.gates[job.number] = Gate(job, is_named=queue_slot.ENV not in os.environ)


def drop_finished_question(job: Job) -> None:
    """マージまで終わった Issue の、回答を待つコメントと守りのファイルの質問を取り下げる。"""
    if job.number in job.outside.gates and job.data.get("status") == DONE:
        for key in (issue_ask.COMMENTS, issue_ask.GUARD):
            issue_admission.withdraw_questions(job.main, job.number, key, "Issue の変更をマージしたので、この質問は使わない")


class Gate:
    """作業 `job` の Issue の題と本文を読む口。`is_named` は、本人が番号を挙げて始めた実行か（はじめの 1 回の確かめにだけ使う）。"""

    def __init__(self, job: Job, is_named: bool) -> None:
        self._job, self._is_named = job, is_named
        self._read: Optional[Baseline] = None  # 最後に返した基準の内容
        self._admitted: Optional[Baseline] = None  # 最後に確かめて返した（AI へ渡せる）基準の内容
        self._dropped: tuple[dict[str, Any], ...] = ()  # 取り入れて渡した後に、使わないと決まったコメント（記録の行）

    def admit(self) -> dict[str, Any]:
        """流してよい基準の内容。流せなければ `NotAdmitted`。接続の切れと、利用上限のように待てば直る AI の失敗は、その失敗のまま上げる。
        取り入れて渡したコメントを書いた人も照らし、本人の回答を待つものがあれば `NotAdmitted`。
        上限か一時的な失敗で読めない間は待ち、待っても読めなければ `TrackerUnread`。"""
        desk = issue_admission.Desk(self._job.outside.tracker(), self._job.main, self._tell, since=self._job.data[MARK][SINCE])
        got = self._wait_readable(lambda: self._try_admit(desk))
        self._is_named = False
        base = self._accept(got.base, got.why)
        self._wait_readable(lambda: self._review_comments(desk, base))
        self._admitted = base
        return _title_and_body(base)

    def _try_admit(self, desk: issue_admission.Desk) -> issue_admission.Admission:
        """確かめと承認の進め方を 1 回通し、覚えと使用量を記録に残す。承認の止まりにしない失敗は、その失敗のまま上げる。"""
        job = self._job
        before = job.data[ISSUE_CHECKS] if ISSUE_CHECKS in job.data else {}
        kept = copy.deepcopy(before)
        got = issue_admission.admit(desk, job.number, kept, self._is_named)
        if kept != before:
            job.save(**{ISSUE_CHECKS: kept})
        for spent, account in got.calls:
            job.charge(spent, account)
        if got.cause is not None and _is_known_failure(got.cause):
            raise got.cause
        return got

    def _wait_readable(self, read: Callable[[], _T]) -> _T:
        """`read` の結果。管理先が上限か一時的な失敗で読めない間は、`run.tracker-read` の秒まで待って読み直す（#7855）。
        超えたら、承認を求めない止まり（`TrackerUnread`）にする。"""
        job, left = self._job, limits.seconds(WAIT)
        while True:
            try:
                return read()
            except FAILURES as exc:
                if not outage.is_unreadable_for_now(exc):
                    raise
                if left <= 0:
                    why = f"Issue の管理先を {limits.seconds(WAIT) / 60:.0f} 分待っても読めないので止まった（内容の承認は不要）: {exc}"
                    raise TrackerUnread(why, note=stops.outage_note(outage.TRACKER)) from exc
                hint = getattr(exc, "retry_after", None)  # GitHub が示した待ちの秒。Redmine の失敗は持たない
                interval = limits.value(WAIT, "interval")
                rest = min(left, interval if hint is None else max(hint, interval))
                job.say(f"{outage.lost_text(outage.UNREADABLE)}（{rest:.0f} 秒後に読み直す）: {exc}")
            keeping.rest_unreadable(job, rest)
            left -= rest

    def _review_comments(self, desk: issue_admission.Desk, base: Baseline) -> None:
        """取り入れて渡したコメントを、本人の決定と今のメンバーの一覧に照らす（#7683）。"""
        used = _kept_rows(self._job, ADOPTED_COMMENTS)
        if not used:
            self._dropped = ()
            return
        try:
            got = issue_comment_admission.review_adopted(desk, self._job.number, (base.title, base.body), self._comment_checks(), used)
        except FAILURES as exc:
            if _is_known_failure(exc):
                raise
            raise self._stopped(f"取り入れたコメントを照らせないので止まった: {exc}") from exc
        if got.waits:
            raise self._stopped("取り入れたコメントを書いた人がメンバーの一覧から外れたので、本人の回答を待っている")
        self._dropped = got.dropped

    def known(self) -> dict[str, Any]:
        """今の基準の内容。確かめず、質問も出さない。管理先を読めないか、基準の内容が無ければ `NotAdmitted`。"""
        return _title_and_body(self._look())

    def _look(self) -> Baseline:
        seen = self._wait_readable(self._try_look)
        return self._accept(seen.base, seen.why)

    def _try_look(self) -> issue_approval.Verdict:
        job = self._job
        seen = issue_approval.look_at(job.outside.tracker(), job.number, datetime.now(UTC), job.data[MARK][SINCE])
        if seen.cause is not None and _is_known_failure(seen.cause):
            raise seen.cause
        return seen

    def _accept(self, base: Optional[Baseline], why: str) -> Baseline:
        if base is None:
            raise self._stopped(f"Issue の題と本文を使わずに止まった: {why}", is_content=True)
        self._read = base
        return base

    def _stopped(self, why: str, is_content: bool = False) -> NotAdmitted:
        return NotAdmitted(why, note=stops.approval_note(self._job.data.get("step") or claims.STEP, is_content))

    def taken(self) -> tuple[Taken, ...]:
        """最後に読んだ基準の内容に入れた証跡（古い順）。"""
        return () if self._read is None else self._read.taken

    def keep_built(self) -> None:
        """実装の工程の AI へ渡した基準の内容の証跡を記録に残し、外して作り直したコメントを、取り入れたコメントの記録から外す。"""
        if self._admitted is not None:
            left = [row for row in _kept_rows(self._job, ADOPTED_COMMENTS) if row not in self._dropped]
            self._job.save(**{BUILT: [t.key for t in self._admitted.taken], ADOPTED_COMMENTS: left})
            self._dropped = ()

    def refuse_unbuilt(self) -> None:
        """実装の工程の後に、まだ渡していない証跡が基準の内容にあるか、渡した文に使わないと決まったものがあれば、それを理由に実装の工程へ
        戻す（`flow.Edited`）。実装の工程の始めで分かったコメントは、途中まで作った変更から外せるよう、やり直しの理由に足す。

        承認の回答がまだ読まれていなければ、却下の理由を失わないよう先に読ませる。PR がマージ済みなら戻さない。"""
        job = self._job
        if self._admitted is None or job.data.get("answer") is not None:
            return
        if not _past_build(job):
            told = job.data.get(flow.FEEDBACK)
            if self._dropped and job.data.get("step") == _build_step(job) and (why := self._dropped_reason()) not in str(told):
                job.save(**{flow.FEEDBACK: why if not told else f"{told}\n{why}"})
            return
        reasons = [*self._unbuilt_reasons(self._admitted), *([self._dropped_reason()] if self._dropped else [])]
        if reasons and not ("pr" in job.data and job.outside.pull_merged(job.data["pr"])):
            raise flow.Edited("\n".join(reasons))

    def _unbuilt_reasons(self, base: Baseline) -> list[str]:
        """実装の工程へ渡した題と本文が、今の基準の内容 `base` と違う理由。"""
        built, now = _kept_rows(self._job, BUILT), {t.key for t in base.taken}
        reasons = []
        if left := [t for t in base.taken if t.key not in built]:
            rows = [row for t in left for row in issue_check.rewritten_lines(t.before or ("", ""), t.after)]
            changes = issue_check.shown_text("\n".join(rows))
            reasons.append(f"実装の工程の後に、取り入れたか承認した頼みが Issue にある。次の差分を作る\n{changes}\n")
        # 後の承認は、その前に取り入れた文も承認しているので、最後に効いている承認より後の取り入れだけを見る
        approved = max((i for i, key in enumerate(built) if key in now and key.startswith(f"{issue_trail.APPROVED}:")), default=-1)
        if any(key not in now and key.startswith(f"{issue_trail.ADOPTED}:") for key in built[approved + 1 :]):
            reasons.append(
                "実装に使った頼みに、書いた人がメンバーの一覧から外れて使わなくなったものがある。今の題と本文に無い頼みの変更を外す"
            )
        return reasons

    def _dropped_reason(self) -> str:
        names = "・".join(f"コメント {row['comment']}" for row in self._dropped)
        return f"実装に使ったコメントのうち、{names} は使わないと決まった。そのコメントの頼みで作った変更を外す（コメントの文は渡さない）"

    def refuse_guarded(self, pr: int) -> None:
        """取り入れた文のある Issue の変更が、守りのファイルに触れていて、本人がその差分を承認していなければ `NotAdmitted`。質問を 1 件出す。
        `admit` の後、PR `pr` のマージを送る直前に呼ぶ（#7683）。"""
        job, base = self._job, self._current()
        writers = [v.name for _, v in base.adopted] + [row["by"]["login"] for row in _kept_rows(job, ADOPTED_COMMENTS)]
        git = Git(job.tree)
        change = issue_guard.guarded_change(git, f"{job.data['remote']}/{job.data['base']}") if writers else None
        approved = _kept_rows(job, GUARD_APPROVED)
        if change is not None and change.digest in approved:
            return
        desk = issue_admission.Desk(job.outside.tracker(), job.main, self._tell)
        pull = issue_guard.Pull(pull_url(job.outside.repo, pr), job.data["title"] if "title" in job.data else "", git.rev_parse("HEAD"))
        why = issue_guard.guard_refusal(desk, job.number, change, pull, list(dict.fromkeys(writers)))
        if why is not None:
            raise self._stopped(why)
        if change is not None:
            job.save(**{GUARD_APPROVED: [*approved, change.digest]})

    def pull_note(self) -> str:
        """PR の本文に載せる、取り入れた文・使わなかった書き換え・渡していないコメントの件数。どれも無ければ空（#7683）。"""
        job, base = self._job, self._current()
        desk = issue_admission.Desk(job.outside.tracker(), job.main, self._tell)
        try:
            left = issue_comment_admission.count_withheld(desk, job.number, (base.title, base.body), self._comment_checks())
        except FAILURES as exc:
            job.say(f"渡していないコメントの件数を読めない: {exc}")
            left = issue_comments.UNCOUNTED
        if changed := issue_comments.changed_left(job.data, left):
            job.save(**changed)
        checks = job.data[ISSUE_CHECKS] if ISSUE_CHECKS in job.data else {}
        requests = checks[issue_admission.ADOPTED_AS] if issue_admission.ADOPTED_AS in checks else {}
        return issue_pull_note.note_text(base, requests, _kept_rows(job, ADOPTED_COMMENTS), left)

    def _current(self) -> Baseline:
        """最後に確かめた基準の内容。まだ確かめていなければ、今のもの。"""
        return self._admitted or self._read or self._look()

    def _comment_checks(self) -> dict[str, Any]:
        """コメントの覚えの写し。"""
        checks = self._job.data[ISSUE_CHECKS] if ISSUE_CHECKS in self._job.data else {}
        return copy.deepcopy(checks[COMMENT_CHECKS]) if COMMENT_CHECKS in checks else {}

    def comments(self) -> Handed:
        """AI へ渡すコメントの章。ほかの人の新しいコメントを確かめ、確かめの覚えと、取り入れて渡したコメントを記録に残す。"""
        job, base = self._job, self._read or self._look()
        before = job.data[ISSUE_CHECKS] if ISSUE_CHECKS in job.data else {}
        kept = self._comment_checks()
        desk = issue_admission.Desk(job.outside.tracker(), job.main, self._tell)
        got = issue_comment_admission.admit_comments(desk, job.number, (base.title, base.body), kept)
        used = _kept_rows(job, ADOPTED_COMMENTS)
        known = {(row["comment"], row["content"]) for row in used}
        new = [row for row in got.adopted if (row["comment"], row["content"]) not in known]
        job.save(**{ISSUE_CHECKS: {**before, COMMENT_CHECKS: kept}}, **({ADOPTED_COMMENTS: [*used, *new]} if new else {}))
        for spent, account in got.calls:
            job.charge(spent, account)
        return got.handed

    def _tell(self, text: str) -> None:
        tell_person(self._job.main, self._job.say, text)


def tell_person(main: Path, say: Callable[[str], None], text: str) -> None:
    """本人へ知らせる。知らせの口（Slack）へ送れなくても、`say` では出ているので続ける。"""
    say(text)
    try:
        window.of(os.environ, main).notify("human_work", text)
    except (http.PostError, OSError) as exc:
        say(f"上の知らせを Slack へ送れない: {exc}")


def _title_and_body(base: Baseline) -> dict[str, Any]:
    return {"title": base.title, "body": base.body}


def _kept_rows(job: Job, key: str) -> list[Any]:
    """記録の一覧の項目。まだ無ければ空。"""
    return list(job.data[key]) if key in job.data else []


def _build_step(job: Job) -> Optional[str]:
    """今のモードの実装の工程（`BUILD`）。モードが決まっていないか、その工程が無ければ None。"""
    steps = flow.load(job.data["mode"])["steps"] if "mode" in job.data else []
    return next((str(s["id"]) for s in steps if s["run"] == flow.BUILD), None)


def _past_build(job: Job) -> bool:
    """記録の工程が、今のモードの実装の工程より後か。"""
    build = _build_step(job)
    if build is None:
        return False
    ids = [s["id"] for s in flow.load(job.data["mode"])["steps"]]
    return job.data.get("step") in ids[ids.index(build) + 1 :]


def _is_known_failure(cause: Exception) -> bool:
    """待って続ける（`flow` か `_wait_readable`）か、止まりの種類を持つ失敗か。AI の使用量は `admit` が記録へ足したので、二重に数えないよう空にする。"""
    if isinstance(cause, Failed):
        cause.spent = Spend()
        return cause.outage is not None or cause.note is not None
    return outage.lost_place(cause) is not None or outage.is_unreadable_for_now(cause)
