"""`ndf supervisor` の運用の Issue の操作（#7175）: 手順を済みにする（`--step-done`）・後回しにする（`--later`）・済みにして閉じる（`--done`）。

オーガナイザーが、渡された運用の Issue を進めるときに打つ。手順の済みと結果は Issue の本文へ書き、回っている計画へメッセージで知らせる。
受け入れ条件か手順が残っていれば閉じない。回答を待つ検証リクエストは、不要になったときに取り下げる。
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf.contracts import result
from ndf.core import tracker
from ndf.domains.queue import operations, runner, verifications
from ndf.domains.queue.shape import handed_issues
from ndf.domains.run import criteria_marks, operation, start_conditions

if TYPE_CHECKING:
    from ndf.domains.run import trackers

CLOSED_NOTE = "運用の Issue の手順と受け入れ条件が済んだので閉じる（ndf supervisor --done）"


def add_options(p: argparse.ArgumentParser, one: Any) -> None:
    """操作の引数。`one` は一緒に渡せない操作の組。"""
    one.add_argument(
        "--step-done",
        type=int,
        metavar="番号",
        help="運用の Issue の手順（--steps の番号）に、済みと結果（--result の 1 行）を付ける。AI の手順を終えたときに打つ",
    )
    one.add_argument(
        "--later",
        type=int,
        metavar="番号",
        help="渡された運用の Issue を後回しにし、キューの最後へ戻す。失敗にも止まりにも数えない",
    )
    one.add_argument(
        "--done",
        type=int,
        metavar="番号",
        help="運用の Issue を閉じる。済んでいない受け入れ条件か手順があれば、閉じずに残りを返す",
    )
    p.add_argument("--steps", metavar="番号の並び", help='--step-done の、済んだ手順の番号（1 から。例 "1 2"）')
    p.add_argument("--result", metavar="結果", help="--step-done の、本文に残す結果の 1 行。秘密の値と個人の情報は書かない")


def arg_problem(args: argparse.Namespace) -> Optional[str]:
    """引数の組の誤り。無ければ None。"""
    if any((args.step_done is None) != (v is None) for v in (args.steps, args.result)):
        return "--step-done・--steps・--result は一緒に渡す"
    if args.steps is not None and not _step_numbers(args.steps):
        return "--steps に手順の番号（1 から）を渡す"
    if args.result is not None and not args.result.strip():
        return "--result に結果を 1 行で書く"
    return None


def _step_numbers(text: str) -> list[int]:
    return [n for n in map(int, re.findall(r"\d+", text)) if n > 0]


def named_number(args: argparse.Namespace) -> Optional[int]:
    """操作する Issue の番号。運用の Issue の操作でなければ None。"""
    return next((n for n in (args.step_done, args.later, args.done) if n is not None), None)


class Desk(NamedTuple):
    """操作する所: 結果の Tool の名前・計画の保存先・リポジトリ・計画のそのリポジトリの項目（計画に無ければ None）・Issue の管理先。"""

    tool: str
    folder: Path
    main: Path
    entry: Optional[Mapping[str, Any]]
    issues: trackers.Tracker

    def name(self, number: int) -> str:
        """Issue の番号を、人が読む文に書く形（`tracker.shown_ref`）。"""
        return tracker.shown_ref(self.main, number)

    def refuse(self, why: str, kind: str = "precondition") -> dict[str, Any]:
        return result.stopped(self.tool, kind, why)

    def done(self, summary: str) -> dict[str, Any]:
        return result.result(self.tool, result.OK, summary)

    def tell(self, number: int, what: str, **more: str) -> bool:
        """回っている計画へ知らせる。届いたか（計画が回っていなければ偽。次に回したときに Issue を読み直す）。"""
        message = {"kind": operations.MESSAGE, "repo": str(self.main), "issue": number, "what": what, **more}
        return runner.live_runner(self.folder) is not None and runner.send_or_wait(self.folder, message) is not None

    def retract(self, number: int, why: str, left: Collection[int] = ()) -> None:
        """回答を待つ検証リクエストを取り下げる（`verifications.retract_requests`）。"""
        verifications.retract_requests(str(self.main), number, why, left)


def operate(args: argparse.Namespace, desk: Desk) -> dict[str, Any]:
    """操作を行い、結果の JSON を返す。"""
    number = named_number(args)
    assert number is not None  # 呼び出し元が確かめた
    if not desk.issues.is_operation(number):
        return desk.refuse(f"{desk.name(number)} は運用の Issue（ラベル {operation.LABEL}）ではない")
    if args.later is not None:
        return _put_off(desk, number)
    if args.done is not None:
        return _close_finished(desk, number)
    return _mark_steps(desk, number, _step_numbers(args.steps), args.result)


def _mark_steps(desk: Desk, number: int, steps: list[int], said: str) -> dict[str, Any]:
    """手順に済みと結果を付け、頼んだ手順が全部済んだ検証リクエストを取り下げて、次の手順を返す。"""
    body = desk.issues.body(number)
    count = len(operation.steps_of(body))
    if count < max(steps):
        return desk.refuse(f"{desk.name(number)} の手順は {count} 個で、{max(steps)} 番は無い（何も変えていない）", "invalid")
    section = operation.finished_steps(body, steps, said)
    if section is not None:
        desk.issues.put_steps(number, section)
    body = desk.issues.body(number)
    desk.retract(number, "手順が済んだ", [i for i, step in enumerate(operation.steps_of(body), 1) if not step.done])
    desk.tell(number, operations.STEP_DONE)
    following = operations.step_text(operations.brief(number, None, body))
    return desk.done(f"{desk.name(number)} の手順 {'・'.join(map(str, steps))} を済みにした。{following}")


def _put_off(desk: Desk, number: int) -> dict[str, Any]:
    """渡している Issue を後回しにする。本文に揃っていない着手の条件があれば、条件待ちのラベルを付け、揃うまで渡さない。"""
    if desk.entry is None or number not in handed_issues(desk.entry):
        return desk.refuse(f"{desk.name(number)} はオーガナイザーへ渡していないので、後回しにするものが無い")
    body = desk.issues.body(number)
    waits = bool(start_conditions.read_conditions(body)) and not start_conditions.all_checked(body)
    if waits:
        desk.issues.add_label(number, start_conditions.LABEL)
    until = operations.later_until()
    if not desk.tell(number, operations.LATER, until=until):
        return desk.refuse("回っている計画が無い。ndf supervisor で計画を回してから打つ")
    desk.retract(number, "後回しにした")
    when = "着手の条件が揃うと、もう一度渡す" if waits else f"{until} を過ぎて順番が来ると、もう一度渡す（--ask で流すと頼めばすぐ）"
    return desk.done(f"{desk.name(number)} を後回しにし、キューへ戻した。{when}")


def _close_finished(desk: Desk, number: int) -> dict[str, Any]:
    """受け入れ条件と手順が全部済んでいれば閉じる。残っていれば閉じずに残りを返す。"""
    body = desk.issues.body(number)
    left = [f"受け入れ条件: {text}" for text in criteria_marks.unchecked_criteria(body)]
    left += [f"手順 {i}（{s.who}）: {s.text}" for i, s in enumerate(operation.steps_of(body), 1) if not s.done]
    if left:
        how = "確かめた受け入れ条件は本文の行にチェックを付け、手順は --step-done で済みにする"
        return desk.refuse(f"{desk.name(number)} を閉じない。残り: {' / '.join(left)}。{how}")
    if not desk.issues.is_closed(number):
        desk.issues.close_with_note(number, CLOSED_NOTE)
    desk.retract(number, "Issue を閉じた")
    desk.tell(number, operations.DONE)
    return desk.done(f"{desk.name(number)} を閉じた。この Issue を待つ Issue は、次の周で動く")
