"""`ndf run` が Issue の題と本文を、承認の検証を通して読む口（#7595）。

フィーチャートグル `features.issue_approval` が On のときだけ、流す Issue ごとに `put_gate` が口（`Gate`）を `Outside.gates` に置く。
Off の間と、即時修正の PR には置かず、今の題と本文をそのまま読む。

| 読む所 | 口 | ほかの人の書き換えがあるとき |
| --- | --- | --- |
| 工程を始める前・AI への指示・PR を出す前・マージを送る直前 | `admit` | 確かめと承認の進め方（`issue_admission`）を通す。流せなければ `NotAdmitted` で止まる |
| 工程の途中で、機械が条件の行などを読む所 | `known` | 確かめずに、基準の内容だけを返す（動いている工程を止めない） |

AI への指示に載せるコメントは、`comments` が `issue_comment_admission` で確かめて選ぶ（#7682）。渡せないものがあっても、工程は止めない。

`admit` と `known` は、どちらも基準の内容（本人が書いたか承認した文と、取り入れた文）だけを返すので、承認の無い文は工程に渡らない。
止まりは種類 `issue_approval` と止まった工程を残し、承認の後にもう一度実行すると、その工程から続く。
"""

from __future__ import annotations

import copy
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import http
from ndf.core import settings
from ndf.domains.ask import window
from ndf.domains.run import (
    claims,
    issue_admission,
    issue_approval,
    issue_comment_admission,
    outage,
    queue_slot,
    record,
    step_settings,
    stops,
)
from ndf.domains.run.ai import Failed
from ndf.domains.run.flow import DONE, ISSUE_CHECKS, Job
from ndf.domains.run.issue_authorship import Baseline
from ndf.domains.run.issue_comments import Handed
from ndf.domains.run.outside import NotAdmitted
from ndf.domains.run.spend import Spend

FEATURE = f"{settings.FEATURES}.issue_approval"
# 記録の項目: 守りの効き始め。`since` は、守りを入れた時に既に開発中だった実行を初めて扱った時刻で、始めから守る実行なら None
MARK, SINCE = "issue_approval", "since"
# 題と本文の覚え（`ISSUE_CHECKS`）の中の、コメントの覚え（`issue_comment_admission.admit_comments` の `kept`）
COMMENT_CHECKS = "comment_checks"
# 記録の項目: 本人の承認なしで取り入れて AI へ渡した、メンバーのコメント。証跡（`adopted`）と同じ形の行に、コメントの ID を足したもの
ADOPTED_COMMENTS = "adopted_comments"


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
    """マージまで終わった Issue の、回答を待つコメントの質問を取り下げる。"""
    if job.number in job.outside.gates and job.data.get("status") == DONE:
        issue_comment_admission.withdraw_question(job.main, job.number, "Issue の変更をマージしたので、この質問は使わない")


class Gate:
    """作業 `job` の Issue の題と本文を読む口。`is_named` は、本人が番号を挙げて始めた実行か（はじめの 1 回の確かめにだけ使う）。"""

    def __init__(self, job: Job, is_named: bool) -> None:
        self._job, self._is_named = job, is_named
        self._admitted: Optional[dict[str, Any]] = None  # 最後に返した基準の内容

    def admit(self) -> dict[str, Any]:
        """流してよい基準の内容。流せなければ `NotAdmitted`。接続の切れと、利用上限のように待てば直る AI の失敗は、その失敗のまま上げる。"""
        job = self._job
        before = job.data[ISSUE_CHECKS] if ISSUE_CHECKS in job.data else {}
        kept = copy.deepcopy(before)
        desk = issue_admission.Desk(job.outside.tracker(), job.main, self._tell, since=job.data[MARK][SINCE])
        got = issue_admission.admit(desk, job.number, kept, self._is_named)
        self._is_named = False
        if kept != before:
            job.save(**{ISSUE_CHECKS: kept})
        for spent, account in got.calls:
            job.charge(spent, account)
        if got.cause is not None and _is_known_failure(got.cause):
            raise got.cause
        return self._content(got.base, got.why)

    def known(self) -> dict[str, Any]:
        """今の基準の内容。確かめず、質問も出さない。管理先を読めないか、基準の内容が無ければ `NotAdmitted`。"""
        job = self._job
        seen = issue_approval.look_at(job.outside.tracker(), job.number, datetime.now(UTC), job.data[MARK][SINCE])
        if seen.cause is not None and _is_known_failure(seen.cause):
            raise seen.cause
        return self._content(seen.base, seen.why)

    def _content(self, base: Optional[Baseline], why: str) -> dict[str, Any]:
        if base is None:
            step = self._job.data.get("step") or claims.STEP
            raise NotAdmitted(f"Issue の題と本文を使わずに止まった: {why}", note=stops.approval_note(step))
        self._admitted = {"title": base.title, "body": base.body}
        return dict(self._admitted)

    def comments(self) -> Handed:
        """AI へ渡すコメントの章。ほかの人の新しいコメントを確かめ、確かめの覚えと、取り入れて渡したコメントを記録に残す。"""
        job, base = self._job, self._admitted or self.known()
        before = job.data[ISSUE_CHECKS] if ISSUE_CHECKS in job.data else {}
        kept = copy.deepcopy(before[COMMENT_CHECKS]) if COMMENT_CHECKS in before else {}
        desk = issue_admission.Desk(job.outside.tracker(), job.main, self._tell)
        got = issue_comment_admission.admit_comments(desk, job.number, (base["title"], base["body"]), kept)
        used = job.data[ADOPTED_COMMENTS] if ADOPTED_COMMENTS in job.data else []
        new = [row for row in got.adopted if row not in used]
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


def _is_known_failure(cause: Exception) -> bool:
    """`flow` が待って続けるか、止まりの種類を持つ失敗か。AI の使用量は `admit` が記録へ足したので、二重に数えないよう空にする。"""
    if isinstance(cause, Failed):
        cause.spent = Spend()
        return cause.outage is not None or cause.note is not None
    return outage.lost_place(cause) is not None
