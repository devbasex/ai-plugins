"""`ndf supervisor` の保留（`--hold`・`--unhold`）と、待ちを空にする操作（`--clear-queue`。#6986）。どれも判断の AI を通さない。

保留はSSOT のファイルへ書き（`person_holds`）、計画が回っていなくても効く。待ちを空にする操作は、`--order` と同じく今の計画から外す番号を
決めて、回っている計画へメッセージで届ける。
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf.contracts import result
from ndf.core import places, tracker
from ndf.domains.queue import person_holds, plan, queue_order, runner, scope, wish_runs
from ndf.domains.queue.run_progress import merging
from ndf.domains.queue.shape import AUTHORS, shown_issues, taken_elsewhere
from ndf.domains.run import queue_slot, record, report, transfers

if TYPE_CHECKING:
    from ndf.domains.run import trackers

ALL = "all"
AGAIN_NOTE = "外した Issue は、次の判断でまたキューに入ることがある。入れたくなければ ndf supervisor --hold <番号> で保留する"


def _hold_target(text: str) -> object:
    """保留する対象: Issue の番号か `all`。"""
    if text == ALL:
        return ALL
    try:
        return tracker.issue_number(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Issue の番号か {ALL} を渡す: {text}") from None


def add_hold_options(p: argparse.ArgumentParser, one: Any) -> None:
    """保留と待ちを空にする操作の引数。`one` は一緒に渡せない操作の組。"""
    one.add_argument(
        "--hold",
        nargs="+",
        type=_hold_target,
        metavar="番号",
        help="打った所のリポジトリの Issue（all なら、打ったときに計画に出ているものすべて）を保留する。判断の AI を通さず、コマンドが戻った後に"
        "新しい実行を始めない。流している ndf run は工程の境目で止まり、作業場所・ブランチ・PR・記録は残る。--unhold まで外れない",
    )
    one.add_argument(
        "--unhold",
        nargs="+",
        type=_hold_target,
        metavar="番号",
        help="保留を外す（all ならすべて）。始めていた Issue は止まった工程の続きから進み、始めていない Issue はキューの候補に戻る",
    )
    one.add_argument(
        "--clear-queue",
        action="store_true",
        help="打った所のリポジトリの待っている Issue を、判断の AI を通さずにキューから外す。流している Issue には触れず、Issue を閉じず、ラベルも変えない。"
        + AGAIN_NOTE,
    )
    p.add_argument(
        "--except",
        dest="excepted",
        choices=(queue_slot.FREEING,),
        help="--hold で、マージの工程（と、マージの後の工程）にいる Issue を保留せず、そのまま進める",
    )
    p.add_argument(
        "--out-of-scope",
        action="store_true",
        help="--clear-queue で、流してよい範囲（--scope など）の外の Issue だけを外す。人が名指しで頼んだ Issue も外す",
    )


def hold_arg_problem(args: argparse.Namespace) -> Optional[str]:
    """引数の組の誤り。無ければ None。"""
    if args.excepted is not None and args.hold is None:
        return "--except は --hold と一緒に渡す"
    if args.out_of_scope and not args.clear_queue:
        return "--out-of-scope は --clear-queue と一緒に渡す"
    if any(given is not None and ALL in given and len(given) > 1 for given in (args.hold, args.unhold)):
        return f"{ALL} は番号と一緒に渡さない"
    return None


def hold_asked(args: argparse.Namespace) -> bool:
    """この操作を頼んでいるか。"""
    return args.hold is not None or args.unhold is not None or bool(args.clear_queue)


class Desk(NamedTuple):
    """操作する所: 結果の Tool の名前・計画の保存先・リポジトリ・計画のそのリポジトリの項目（計画に無ければ None）・Issue の管理先を開く口。"""

    tool: str
    folder: Path
    main: Path
    entry: Optional[Mapping[str, Any]]
    issues: Callable[[], trackers.Tracker]

    def names(self, numbers: Iterable[int]) -> str:
        return " ".join(tracker.shown_ref(self.main, n) for n in numbers)

    def refuse(self, why: str) -> dict[str, Any]:
        return result.stopped(self.tool, "precondition", why)

    def done(self, summary: str, metrics: Mapping[str, Any], warnings: Sequence[str] = ()) -> dict[str, Any]:
        return result.result(self.tool, result.OK, summary, metrics=dict(metrics), warnings=list(warnings))

    @property
    def runs(self) -> Path:
        return places.resolve("ndf-run", self.main)

    def wake(self) -> None:
        """休んでいる周にすぐ読み直させる。届かなくても、次の周が SSOT を読む。"""
        plan.send_message(self.folder, {"kind": "hold"}, tries=1)


def operate_holds(args: argparse.Namespace, desk: Desk) -> dict[str, Any]:
    """操作を行い、結果の JSON を返す。"""
    if args.hold is not None:
        return _hold(desk, args.hold, args.excepted)
    if args.unhold is not None:
        return _unhold(desk, args.unhold)
    return _clear(desk, args.out_of_scope)


def _unknown_refusal(desk: Desk, numbers: Sequence[int]) -> tuple[Optional[str], list[str]]:
    """計画に出ていない番号を管理先で引き、閉じている・無いものがあれば断る理由と、確かめられなかった知らせを返す。"""
    unknown = [n for n in numbers if desk.entry is None or n not in shown_issues(desk.entry)]
    if not unknown:
        return None, []
    try:
        issues = desk.issues()
        return wish_runs.send_refusal(issues.repo, unknown, issues.issue_facts(unknown), tracker.kind_of(desk.main)), []
    except Exception as exc:  # noqa: BLE001 ネットワーク: 管理先のどの失敗でも保留は効かせ、確かめられなかったことを知らせる
        return None, [f"Issue が開いているかを読めず、確かめずに保留した: {type(exc).__name__}: {exc}"]


def _asked_numbers(entry: Optional[Mapping[str, Any]], given: Sequence[Any]) -> Optional[list[int]]:
    """保留を頼まれた Issue の番号。`all` なら計画に出ているもの（他のマシンが流しているものは除く）で、計画に無ければ None。"""
    if given != [ALL]:
        return list(dict.fromkeys(given))
    return None if entry is None else [n for n in shown_issues(entry) if n not in taken_elsewhere(entry)]


def _hold_summary(desk: Desk, held: Sequence[int], busy: Sequence[int], kept: Sequence[int], everything: bool) -> str:
    """保留した `held`・そのうち流している `busy`・マージの工程にいて保留しない `kept` を伝える文。`everything` は `all` で頼まれたか。"""
    summary = f"{desk.names(held)} を保留した。ndf supervisor --unhold で外すまで流さない" if held else "保留する Issue は無い"
    if busy:
        summary += f"。流している {desk.names(busy)} は工程の境目で止まり、作業場所・ブランチ・PR・記録は残る"
    if kept:
        summary += f"。マージの工程にいる {desk.names(kept)} は保留せず、そのまま進める"
    if everything:
        summary += "。この後に計画へ入る Issue は保留しない（すべて止めるなら ndf supervisor --pause）"
    return summary


def hold_now(desk: Desk, numbers: Sequence[int], at: str, records: Mapping[int, Mapping[str, Any]]) -> list[int]:
    """Issue `numbers` を保留し、流しているもの（`records` は番号 → `ndf run` の記録）に工程の境目で止まる求めを書いて、その番号を返す。"""
    person_holds.add_holds(desk.folder, str(desk.main), numbers, at)
    busy = [n for n in numbers if n in records and report.busy_elsewhere(records[n])]
    person_holds.ask_stop(desk.runs, busy)
    return busy


def _hold(desk: Desk, given: Sequence[Any], excepted: Optional[str]) -> dict[str, Any]:
    numbers = _asked_numbers(desk.entry, given)
    if numbers is None:
        return desk.refuse(f"計画に {desk.main} が無いので、保留する Issue が分からない。番号を渡す")
    why, warnings = _unknown_refusal(desk, numbers)
    if why is not None:
        return desk.refuse(f"保留しない: {why}")
    records = {d["issue"]: d for d in report.issue_records(desk.runs, numbers)} if numbers else {}
    kept = [n for n in numbers if excepted is not None and n in records and merging(records[n])]
    away = transfers.group_by_issue(transfers.read_groups(desk.runs)) if given == [ALL] else {}  # 渡した Issue は、もう流れない（#7593）
    held = [n for n in numbers if n not in kept and n not in away]
    busy = hold_now(desk, held, record.now(), records)
    desk.wake()
    return desk.done(_hold_summary(desk, held, busy, kept, given == [ALL]), {"held": held, "excepted": kept}, warnings)


def _unhold(desk: Desk, given: Sequence[Any]) -> dict[str, Any]:
    numbers = None if given == [ALL] else list(dict.fromkeys(given))
    freed = person_holds.remove_holds(desk.folder, str(desk.main), numbers)
    person_holds.withdraw_stop(desk.runs, freed)
    desk.wake()
    ignored = [n for n in ([] if numbers is None else numbers) if n not in freed]
    what = "始めていたものは止まった工程の続きから進み、始めていないものはキューの候補に戻る"
    summary = f"{desk.names(freed)} の保留を外した。{what}" if freed else "外す保留は無い"
    if ignored:
        summary += f"。保留していないので無視した: {desk.names(ignored)}"
    return desk.done(summary, {"unheld": freed, "ignored": ignored})


def _clear(desk: Desk, outside: bool) -> dict[str, Any]:
    entry = desk.entry
    if entry is None:
        return desk.refuse(f"計画に {desk.main} が無いので、空にする待ちが無い")
    if outside and (entry.get(AUTHORS) is None or scope.scope_of(str(desk.main), os.environ) != entry.get(scope.SCOPE)):
        return desk.refuse("今の流してよい範囲が、まだ計画に入っていない。少し待ってもう一度打つ（1 件も外していない）")
    numbers = queue_order.waiting_numbers(entry, outside)
    message = {"kind": queue_order.CLEAR, "repo": str(desk.main), "issues": numbers, "at": record.now()}
    if numbers and runner.send_or_wait(desk.folder, message) is None:
        return desk.refuse("回っている計画が無い。ndf supervisor で計画を回してから打つ（1 件も外していない）")
    where = "流してよい範囲の外の待ち" if outside else "待ち"
    if not numbers:
        return desk.done(f"外す{where}は無い", {"cleared": []})
    note = f"流している Issue には触れず、Issue もラベルも変えていない。{AGAIN_NOTE}"
    return desk.done(f"{where} {len(numbers)} 件をキューから外す: {desk.names(numbers)}。{note}", {"cleared": numbers})
