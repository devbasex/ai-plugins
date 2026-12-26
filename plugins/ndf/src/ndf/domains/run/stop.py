"""`ndf run --stop <番号>...` の止める側: 求めを書き、止まりを確かめて、結果の items を作る（#5874）。

求めのファイルの読み書きと、進める側が求めを読む決まりは `halt` が持つ。ここは止める側の手順（止められるかの見分け・
`--detach` のセッションからの番号の外し・止まりの待ち・空になったセッションの片付け）だけを持つ。結果 JSON は `cli` が出す。

待ちの上限までに工程の境目に来ない（固まった）プロセスは、そのプロセスが流す Issue をすべて止めるときに限り、SIGTERM から猶予の後の
SIGKILL まで送って終わらせる。記録は工程の途中の `running` のまま残るので、`--status` は `lost` と出し、同じ番号でもう一度実行すると
その工程から続く（#6424）。ほかの Issue も流すプロセスは終わらせず、求めを残す（`requested`）。

緊急停止（`--stop --now`。`stop_now`。#6425）は工程の境目を待たず、流している `ndf run` のプロセスと子孫・記録の子の組を、SIGTERM から
決まった秒（`run.stop-now`）の後の SIGKILL まで止める。止めたこと・工程・時刻は止める求め（`halt`）と止まりの記録（`stops`）に残し、
同じ番号でもう一度実行すると、`flow.after_emergency` が途中の工程の実行を捨てて、止めた工程の頭からやり直す。
同じプロセスで流しているほかの Issue も一緒に止まる（もう一度実行すると、途中で落ちた実行と同じく続きから進む）。
"""

from __future__ import annotations

import contextlib
from collections.abc import Collection
from pathlib import Path
from typing import Any, Mapping, Optional

import psutil

from ndf import process_group
from ndf.contracts import limits
from ndf.domains.run import children, detach, flow, halt, record, report, stops

# 緊急停止の SIGTERM から SIGKILL までの猶予の秒
NOW = "run.stop-now"


def stop_issues(
    folder: Path, numbers: list[int], environ: Mapping[str, str], reason: str = halt.REASON
) -> tuple[list[dict[str, Any]], list[str]]:
    """別のプロセスが流している Issue を止め、結果の items と知らせる文を返す。`reason` は止まりの記録に残す理由。動いていない番号には何もせず、
    items で知らせる。"""
    items, busy, emptied = _take_busy(folder, numbers, environ)
    for data in busy:
        halt.request(folder, data["issue"], reason)
    until = halt.wait_end()
    stopping = [data["issue"] for data in busy]
    for number in stopping:
        items.append(_await_halt(folder, number, until, stopping))
    return items, _close_emptied(folder, environ, emptied, until)


def stop_now(
    folder: Path, numbers: list[int], environ: Mapping[str, str], reason: str = halt.NOW_REASON
) -> tuple[list[dict[str, Any]], list[str]]:
    """別のプロセスが流している Issue を、工程の境目を待たずに止め（緊急停止）、結果の items と知らせる文を返す。

    `reason` は止まりの理由（人の `--stop --now` か、`ndf supervisor` の切り替え）。動いていない番号には何もせず、items で知らせる。"""
    items, busy, emptied = _take_busy(folder, numbers, environ)
    others = _same_process(folder, busy)
    items += [_stop_now_one(folder, data, reason) for data in busy]
    notes = [
        f"同じプロセスで流していた {record.shown_number(folder, n)} も止まった。同じ番号でもう一度実行すると続きから進む" for n in others
    ]
    return items, notes + _close_emptied(folder, environ, emptied, halt.wait_end())


def _take_busy(folder: Path, numbers: list[int], environ: Mapping[str, str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], set[str]]:
    """番号を `--detach` のセッションから外し（起動し直しで進め直さない）、動いていない番号の items・動いている記録・空になったセッションを返す。"""
    found = {d["issue"]: d for d in report.issue_records(folder, numbers)}
    items: list[dict[str, Any]] = []
    busy: list[dict[str, Any]] = []
    emptied: set[str] = set()
    for number in dict.fromkeys(numbers):
        data = found.get(number)
        left = detach.drop_issue(folder, environ, number)
        emptied |= {s.name for s in left if not s.issues}
        if data is None or not report.busy_elsewhere(data):
            items.append(halt.stop_item(number, halt.NOT_RUNNING, f"動いていない（状態: {halt.state_of(data)}）ので何もしていない"))
        else:
            busy.append(data)
    return items, busy, emptied


def _close_emptied(folder: Path, environ: Mapping[str, str], emptied: set[str], until: float) -> list[str]:
    return [
        f"tmux のセッション {name} を閉じられなかった" for name in sorted(emptied) if not detach.close_emptied(folder, environ, name, until)
    ]


def _same_process(folder: Path, busy: list[dict[str, Any]]) -> list[int]:
    """緊急停止する記録と同じプロセスで流している、ほかの Issue の番号。"""
    stopping = {(d["pid"], d["host"]) for d in busy}
    asked = {d["issue"] for d in busy}
    return [
        d["issue"]
        for d in report.issue_records(folder)
        if d["issue"] not in asked and d.get("status") == flow.RUNNING and (d.get("pid"), d.get("host")) in stopping
    ]


def _stop_now_one(folder: Path, data: Mapping[str, Any], reason: str) -> dict[str, Any]:
    """流している Issue 1 件を緊急停止し、結果の items の 1 件を返す。止めたことと工程を、プロセスを止める前に求めと止まりの記録へ書く。"""
    number, step = data["issue"], data.get("step")
    halt.request(folder, number, reason, now=True, step=step)  # 止めている間に起動された子も、その場で止まる
    stops.write(folder, [number], stops.emergency_note(step, halt.writer()), reason)
    pids = process_group.stop_process_tree(data["pid"], limits.seconds(NOW))
    try:
        pids += children.stop_recorded(folder, number)  # 本体の子孫から外れた子の組も止める
    except children.Refused as exc:
        return {**halt.stop_item(number, halt.REQUESTED, f"緊急停止したが、子を止められない: {exc}", pids), "step": step}
    if report.busy_elsewhere(data):
        why = f"緊急停止のシグナルを送ったが、プロセス {data['pid']} が終わったと確かめられない"
        return {**halt.stop_item(number, halt.REQUESTED, why, pids), "step": step}
    return {**halt.stop_item(number, halt.USER_STOP, reason, pids), "step": step}


def _await_halt(folder: Path, number: int, until: float, stopping: Collection[int]) -> dict[str, Any]:
    """Issue `number` の子の組を止めながら、流している側が止まりを記録するのを `until` まで待ち、結果の items の 1 件を返す。
    待ちの上限までに止まらなければ、固まったプロセスを終わらせる（`_end_frozen`。`stopping` は同じ呼び出しで止める Issue）。"""
    pids: list[int] = []

    def settled() -> bool:
        pids.extend(children.stop_recorded(folder, number))  # 求めを読む前に起動された子も止める
        [data] = report.issue_records(folder, [number])
        return not report.busy_elsewhere(data)

    if not halt.wait_until(settled, until):
        [data] = report.issue_records(folder, [number])
        ended = _end_frozen(folder, data, stopping)
        if ended is not None:
            return halt.stop_item(number, report.LOST, ended, pids)
        return halt.stop_item(
            number, halt.REQUESTED, "止める求めを書いたが、待ちの上限までに止まりを確かめられない。次の工程の境目で止まる", pids
        )
    [data] = report.issue_records(folder, [number])
    if data.get("status") == halt.USER_STOP:
        return halt.stop_item(number, halt.USER_STOP, halt.REASON, pids)
    halt.withdraw_request(folder, number)
    return halt.stop_item(number, halt.NOT_RUNNING, f"止める前に終わった（状態: {halt.state_of(data)}）", pids)


def _end_frozen(folder: Path, data: Optional[Mapping[str, Any]], stopping: Collection[int]) -> Optional[str]:
    """工程の境目に来ないまま待ちの上限を過ぎた記録 `data` のプロセスを終わらせ、items の理由を返す。終わらせないなら None。

    終わらせるのは、このホストで動いていると確かめられ、流している Issue がすべて `stopping` に入るプロセスだけ（ほかの Issue を道連れにしない）。"""
    if data is None or not report.busy_elsewhere(data) or not report.owner_confirmed(data):
        return None
    pid = data["pid"]
    if any(report.owner_confirmed(other) and other["pid"] == pid and other["issue"] not in stopping for other in _in_progress(folder)):
        return None
    grace = limits.seconds(process_group.STOP_TREE)
    with contextlib.suppress(psutil.NoSuchProcess):  # noqa: NDF402 外部コマンド: 送る前に終わったプロセスは終わらせたのと同じ
        proc = psutil.Process(pid)
        proc.terminate()
        if psutil.wait_procs([proc], timeout=grace)[1]:
            proc.kill()
            psutil.wait_procs([proc], timeout=grace)
    halt.withdraw_request(folder, data["issue"])
    return (
        f"止める求めを書いたが、待ちの上限までに工程の境目に来ない（固まっている。最後に工程を記録した時刻 {data.get('updated_at')}）ので、"
        f"プロセス {pid} を終わらせた。記録は工程 {data.get('step')} のまま残り、同じ番号でもう一度実行すると、その工程から続く"
    )


def _in_progress(folder: Path) -> list[dict[str, Any]]:
    """記録の保存先 `folder` の、進めている途中の Issue の記録。"""
    return [d for d in report.issue_records(folder) if d.get("status") == flow.RUNNING]
