"""`ndf run --stop <番号>...` の止める側: 求めを書き、止まりを確かめて、結果の items を作る（#5874）。

求めのファイルの読み書きと、進める側が求めを読む決まりは `halt` が持つ。ここは止める側の手順（止められるかの見分け・
`--detach` のセッションからの番号の外し・止まりの待ち・空になったセッションの片付け）だけを持つ。結果 JSON は `cli` が出す。
"""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any, Mapping

from ndf.domains.run import children, detach, halt, report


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
        elif data.get("host") != socket.gethostname():
            items.append(halt.stop_item(number, halt.REFUSED, f"別のホスト {data.get('host')} で動いていて、ここからは止められない"))
        else:
            halt.request(folder, number)
            asked.append(number)
    until = halt.wait_end()
    for number in asked:
        items.append(_await_halt(folder, number, until))
    notes = [
        f"tmux のセッション {name} を閉じられなかった" for name in sorted(emptied) if not detach.close_emptied(folder, environ, name, until)
    ]
    return items, notes


def _await_halt(folder: Path, number: int, until: float) -> dict[str, Any]:
    """Issue `number` の子の組を止めながら、流している側が止まりを記録するのを `until` まで待ち、結果の items の 1 件を返す。"""
    pids: list[int] = []

    def settled() -> bool:
        pids.extend(children.stop_recorded(folder, number))  # 求めを読む前に起動された子も止める
        [data] = report.issue_records(folder, [number])
        return not report.busy_elsewhere(data)

    if not halt.wait_until(settled, until):
        return halt.stop_item(
            number, halt.REQUESTED, "止める求めを書いたが、待ちの上限までに止まりを確かめられない。次の工程の境目で止まる", pids
        )
    [data] = report.issue_records(folder, [number])
    if data.get("status") == halt.USER_STOP:
        return halt.stop_item(number, halt.USER_STOP, halt.REASON, pids)
    halt.withdraw_request(folder, number)
    return halt.stop_item(number, halt.NOT_RUNNING, f"止める前に終わった（状態: {halt.state_of(data)}）", pids)
