"""`ndf run --stop <番号>...` の止める側: 求めを書き、止まりを確かめて、結果の items を作る（#5874）。

求めのファイルの読み書きと、進める側が求めを読む決まりは `halt` が持つ。ここは止める側の手順（止められるかの見分け・
`--detach` のセッションからの番号の外し・止まりの待ち・空になったセッションの片付け）だけを持つ。結果 JSON は `cli` が出す。

待ちの上限までに工程の境目に来ない（固まった）プロセスは、そのプロセスが流す Issue をすべて止めるときに限り、SIGTERM から猶予の後の
SIGKILL まで送って終わらせる。記録は工程の途中の `running` のまま残るので、`--status` は `lost` と出し、同じ番号でもう一度実行すると
その工程から続く（#6424）。ほかの Issue も流すプロセスは終わらせず、求めを残す（`requested`）。
"""

from __future__ import annotations

import contextlib
from collections.abc import Collection
from pathlib import Path
from typing import Any, Mapping, Optional

import psutil

from ndf import process_group
from ndf.contracts import limits
from ndf.domains.run import children, detach, flow, halt, report


def stop_issues(folder: Path, numbers: list[int], environ: Mapping[str, str]) -> tuple[list[dict[str, Any]], list[str]]:
    """別のプロセスが流している Issue を止め、結果の items と知らせる文を返す。動いていない番号には何もせず、items で知らせる。"""
    found = {d["issue"]: d for d in report.issue_records(folder, numbers)}
    items: list[dict[str, Any]] = []
    asked: list[int] = []
    emptied: set[str] = set()
    for number in dict.fromkeys(numbers):
        data = found.get(number)
        left = detach.drop_issue(folder, environ, number)  # 起動し直しで進め直さない
        emptied |= {s.name for s in left if not s.issues}
        if data is None or not report.busy_elsewhere(data):
            items.append(halt.stop_item(number, halt.NOT_RUNNING, f"動いていない（状態: {halt.state_of(data)}）ので何もしていない"))
        else:
            halt.request(folder, number)
            asked.append(number)
    until = halt.wait_end()
    for number in asked:
        items.append(_await_halt(folder, number, until, asked))
    notes = [
        f"tmux のセッション {name} を閉じられなかった" for name in sorted(emptied) if not detach.close_emptied(folder, environ, name, until)
    ]
    return items, notes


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
