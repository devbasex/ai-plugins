"""`ndf supervisor` の外の口（`world.World`）のうち、計画に入れる前に Issue の題と本文を検証し、確かめと承認へ回す口（#7597）。`World` が継ぐ。

守りはフィーチャートグル `features.issue_approval` に従う。Off の間は、どの Issue も待たせない。
検証した結果は、一覧の `updated_at` が変わらない間だけこのプロセスの中で使い回す。計画の記録には残さず、`ndf run` が着手のたびに管理先から
検証し直すので、承認の根拠にはならない。
"""

from __future__ import annotations

import sys
from collections.abc import Collection, Mapping
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.domains.ask import brief, files, issue_ask
from ndf.domains.hooks import queue_watch
from ndf.domains.queue import authors, check_notes, history
from ndf.domains.queue.owner_world import not_owned_reason
from ndf.domains.queue.scope import is_issue
from ndf.domains.run import ai, issue_admission, issue_approval, issue_gate, issue_trail, outage, record, stops
from ndf.domains.run.issue_admission import Admission
from ndf.domains.run.issue_approval import State
from ndf.domains.run.spend import Spend
from ndf.domains.run.trackers import Tracker

# 確かめの AI が続けて失敗したときの、試す回数と間隔
RETRY = "queue.issue-check-retry"
# 覚え（`check_notes`）の項目: 続けて失敗した確かめ（内容の識別値 `content`・回数 `count`・最後の時刻 `at`・理由 `reason`）
FAILED = "check_failure"


class Look(NamedTuple):
    """検証した結果。`row` は待たせる理由の行（流してよければ None）、`is_tried` は進め方へ渡した後か。"""

    stamp: Optional[str]
    row: Optional[dict[str, Any]]
    is_tried: bool = False


class Tried(NamedTuple):
    """進め方へ渡した結果。`row` は待たせる理由の行（流してよければ None）、`is_launched` は確かめの AI を起動したか。"""

    row: Optional[dict[str, Any]]
    is_launched: bool = False


class _Issue(NamedTuple):
    """検証する Issue: 番号・開いている Issue の一覧の行（一覧に無ければ None）・本人が担当者か。"""

    number: int
    listed: Optional[Mapping[str, Any]]
    is_mine: bool

    @property
    def stamp(self) -> Optional[str]:
        return None if self.listed is None else self.listed.get("updated_at")

    @property
    def content(self) -> str:
        """一覧で読んだ題と本文の識別値。一覧に無ければ空。"""
        if self.listed is None:
            return ""
        body = self.listed["body"]  # GitHub は本文が無ければ null
        return issue_trail.content_digest(self.listed["title"], "" if body is None else body)


class AdmissionOps:
    """Issue の題と本文の検証と、確かめと承認の進め方。"""

    def issue_contents(self: Any, main: str, numbers: Optional[Collection[int]] = None) -> dict[int, Optional[dict[str, Any]]]:
        """Issue の番号 → 確かめか承認を待たせる理由の行（`issue`・`title`・`author`・`why`・`reason`・`entering`）。流してよければ None。
        `numbers` を省けば、開いている Issue のすべて。閉じた Issue は入れない。確かめの AI は起動しない。
        管理先に接続できなければ例外にし、呼び手に前の値を残させる。"""
        if not issue_gate.is_on(Path(main)):
            return {} if numbers is None else dict.fromkeys(numbers)
        issues = self._issues(main)
        opened = {r["number"]: r for r in self._open_rows(main, issues) if is_issue(r)}
        wanted = opened if numbers is None else sorted(set(numbers))
        found = [_listed_issue(issues, n, opened.get(n)) for n in wanted if n in opened or not issues.is_closed(n)]
        return {issue.number: self._look_at(main, issues, issue) for issue in found}

    def admit_issue(self: Any, main: str, number: int, is_named: bool = False) -> Tried:
        """計画に入れようとする Issue を進め方（`issue_admission.admit`）へ渡す。`is_named` は、本人が要望で番号を挙げたか。
        前に渡した後に何も変わっていなければ、同じ結果を返す。確かめの AI が続けて失敗した内容は、間隔を空けて決まった回数だけ試す。"""
        issues, folder = self._issues(main), self._run_folder(main)
        listed = next((r for r in self._open_rows(main, issues) if r["number"] == number and is_issue(r)), None)
        issue, kept = _listed_issue(issues, number, listed), check_notes.read_checks(folder, number)
        known = self._contents.get((main, number))
        if is_named:
            kept.pop(FAILED, None)
        elif known is not None and _is_unchanged(Path(main), issue, known):
            return Tried(known.row)
        elif (why := _failure_hold(kept, issue.content)) is not None:
            return Tried(self._keep_look(main, issue, _admission_row(issue, authors.WAITS_CHECK, why)))
        tell = partial(issue_gate.tell_person, Path(main), _say)
        desk = issue_admission.Desk(
            issues, Path(main), tell, since=self._guarded_since(main, number), may_ask=partial(not_owned_reason, Path(main))
        )
        got = issue_admission.admit(desk, number, kept, is_named)
        why = _count_failure(got, kept, issue, issues, tell)
        check_notes.write_checks(folder, number, kept)
        _record_usage(main, number, got)
        row = None if got.base is not None else _admission_row(issue, _why_of(got.why), why)
        return Tried(self._keep_look(main, issue, row, is_tried=got.cause is None), is_launched=bool(got.calls))

    def stopped_content(self: Any, main: str, number: int) -> Optional[tuple[bool, str]]:
        """題と本文に承認が無いために止まった `ndf run` の Issue が、今は流してよいかと、今の内容の識別値。
        ほかの理由（コメントか守りのファイルの承認）で止まったか、Issue が開いていなければ None。"""
        note = stops.read(self._run_folder(main), [number]).get(number)
        if note is None or not note.get(stops.OF_CONTENT):
            return None
        looked = self.issue_contents(main, [number])
        issues = self._issues(main)
        listed = next((r for r in self._open_rows(main, issues) if r["number"] == number), None)
        return (looked[number] is None, _listed_issue(issues, number, listed).content) if number in looked else None

    def _look_at(self: Any, main: str, issues: Tracker, issue: _Issue) -> Optional[dict[str, Any]]:
        known = self._contents.get((main, issue.number))
        if known is not None and issue.stamp is not None and known.stamp == issue.stamp:
            return known.row
        now = datetime.now(UTC)
        seen = issue_approval.look_at(issues, issue.number, now)
        if seen.state is not State.OK and (since := self._guarded_since(main, issue.number)) is not None:
            seen = issue_approval.look_at(issues, issue.number, now, since)
        if seen.cause is not None and outage.lost_place(seen.cause) is not None:
            raise seen.cause
        if seen.state is State.OK:
            return self._keep_look(main, issue, None)
        author = None if seen.now is None else seen.now.titles[0].name
        is_asked = seen.state is not State.REJECTED and _is_asked(Path(main), issue.number)
        row = _admission_row(issue, authors.WAITS_APPROVAL if is_asked else _why_of(seen.why), seen.why, author)
        return row if seen.state is State.UNREADABLE else self._keep_look(main, issue, row)

    def _keep_look(self: Any, main: str, issue: _Issue, row: Optional[dict[str, Any]], is_tried: bool = False) -> Optional[dict[str, Any]]:
        """検証した結果を、次に一覧の行が変わるまで使えるよう残し、行を返す。作成した人の名前は前に読んだものを引き継ぐ。"""
        known = self._contents.get((main, issue.number))
        if row is not None and known is not None and known.row is not None:
            row = {**row, "author": known.row["author"]}
        self._contents[(main, issue.number)] = Look(issue.stamp, row, is_tried)
        return row

    def _guarded_since(self: Any, main: str, number: int) -> Optional[str]:
        """守りを入れた時に既に開発中だった `ndf run` の、守りの効き始めの時刻。ほかは None（`issue_gate.put_gate`）。"""
        data = record.read(self._run_folder(main), number)
        return None if data is None or record.ISSUE_APPROVAL not in data else data[record.ISSUE_APPROVAL][record.SINCE]


def _listed_issue(issues: Tracker, number: int, listed: Optional[Mapping[str, Any]]) -> _Issue:
    return _Issue(number, listed, listed is not None and issues.my_id() in authors.holders(listed))


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _admission_row(issue: _Issue, why: str, reason: str, author: Optional[str] = None) -> dict[str, Any]:
    """待たせる理由の行。`why` は `authors.WHYS` のキー、`reason` は人が読む詳しい理由、
    `entering` は選ばれなくても計画に入ろうとしているか（本人が担当者か、危険として閉じた後に開き直された）。"""
    listed = {"title": "", "user": None} if issue.listed is None else issue.listed
    if author is None:
        author = "不明" if listed["user"] is None else listed["user"]["login"]
    return {
        "issue": issue.number,
        "title": listed["title"],
        "author": author,
        "why": why,
        "reason": reason,
        "entering": issue.is_mine or reason == issue_approval.DANGEROUS_WHY,
    }


def _why_of(why: str) -> str:
    """流さない理由の文 `why` から、流してよい範囲の外にある理由（`authors.WHYS` のキー）。"""
    if why == issue_admission.WAITS_PERSON:
        return authors.WAITS_APPROVAL
    return authors.REJECTED if why == issue_approval.REJECTED_WHY else authors.WAITS_CHECK


def _is_asked(main: Path, number: int) -> bool:
    """題と本文の承認の質問が、回答を待っているか。"""
    return any(q["state"] == files.WAITING for q in issue_admission.questions_of(main, number, issue_ask.KEY))


def _is_unchanged(main: Path, issue: _Issue, known: Look) -> bool:
    """進め方へ渡した後に、Issue も質問の回答も変わっていないか。質問が回答なしに取り下げられていれば、もう一度渡す。"""
    if not known.is_tried or issue.stamp is None or known.stamp != issue.stamp:
        return False
    if known.row is None or known.row["why"] != authors.WAITS_APPROVAL:
        return True
    return _is_asked(main, issue.number) and not issue_admission.unwritten_answers(main, issue.number, issue_ask.KEY)


def _failure_hold(kept: Mapping[str, Any], content: str) -> Optional[str]:
    """同じ内容の確かめが失敗していて、まだ試さない理由。試してよければ None。"""
    failed = kept[FAILED] if FAILED in kept else None
    if failed is None or failed["content"] != content:
        return None
    if failed["count"] >= limits.value(RETRY, "count"):
        return str(failed["reason"])
    again = datetime.fromisoformat(failed["at"]) + timedelta(seconds=limits.seconds(RETRY))
    return str(failed["reason"]) if datetime.now(UTC) < again else None


def _count_failure(got: Admission, kept: dict[str, Any], issue: _Issue, issues: Tracker, tell: partial[None]) -> str:
    """確かめの AI の失敗を覚えに数え、流さない理由を返す。決まった回数だけ続いたら、本人へ 1 回知らせる。
    接続の切れと利用上限のように、待てば直る失敗は数えずに、間隔だけを空ける。"""
    if not isinstance(got.cause, ai.Failed):
        if got.cause is None:
            kept.pop(FAILED, None)
        return got.why
    before = kept[FAILED]["count"] if FAILED in kept and kept[FAILED]["content"] == issue.content else 0
    count = before + (got.cause.outage is None and got.cause.note is None)
    reason = got.why
    if count >= limits.value(RETRY, "count"):
        reason = f"確かめが {count} 回続けて失敗したので、題か本文が変わるか、本人が番号を挙げるまで待つ（{got.why}）"
        title = "" if issue.listed is None else issue.listed["title"]
        named = brief.issue_named(issues.ref(issue.number), issue_admission.as_literal(title))
        tell(f"{named}を流していません\n- 理由: {reason}\n- すること: もう一度試すなら、番号を挙げて流すと頼む")
    kept[FAILED] = {"content": issue.content, "count": count, "at": datetime.now(UTC).isoformat(timespec="seconds"), "reason": reason}
    return reason


def _record_usage(main: str, number: int, got: Admission) -> None:
    """確かめの AI を起動していれば、使用量を計画の履歴に残す。"""
    if got.calls:
        spent = sum((used for used, _account in got.calls), Spend())
        error = None if got.cause is None else str(got.cause)
        row = history.Row(
            history.ISSUE_CHECK, history.END, f"#{number}", reason="計画に入れる前の確かめ", error=error, usage=spent.fields()
        )
        history.write(queue_watch.queue_folder(), main, row)
