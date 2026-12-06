"""入れる前・入れた後の確認で、自分より前に並ぶ項目が設定を変えうるかを読む（NDF だけで照らす経路。#5099）。`ci_queue` から分けた。"""

from __future__ import annotations

import dataclasses
from typing import Any, NamedTuple, Optional

from ndf.adapters import github_queue, merge_queue
from ndf.contracts import limits
from ndf.core.production_merge import PROJECT_FILE

RETRY = "release.dispatch-retry"


class Earlier(NamedTuple):
    """自分より前に並ぶ項目の確認。`blocking` は設定を変えうる PR の番号、`incomplete` はキューの一覧が不完全か。"""

    blocking: tuple[int, ...] = ()
    incomplete: bool = False


def earlier_entries(w: Any, mine: Optional[int], hint: Optional[int]) -> Earlier:
    """自分より前に並ぶ項目のうち、マージ先の設定を変えうる PR を調べる。

    `mine` が無ければ入れる前で、キューの全項目が前に並ぶ。あれば、その PR 番号の項目より位置が小さい項目だけを調べる。`hint`（前の周期で
    待つ原因になった PR）を先頭に読み、1 件でも変えうる PR が見つかれば残りを読まない。変更ファイルを読み切れない・項目の HEAD と
    読んだ HEAD が違う PR は、変えうるものとして数える。読み取りの失敗は `GitHubError` のまま送出する。"""
    read = github_queue.queue_items(w.hub, w.pull.base_ref, merge_queue.QUEUE_PAGES)
    position = next((i.position for i in read.items if i.number == mine), None) if mine is not None else None
    ahead = [i for i in read.items if i.number != w.pull.number and (position is None or i.position < position)]
    retries = int(limits.value(RETRY, "files_retries"))
    for item in sorted(ahead, key=lambda i: i.number != hint):
        files = github_queue.pull_files(w.hub, item.number, retries)
        if files.head != item.head:
            files = dataclasses.replace(files, complete=False)
        if github_queue.may_change(files, PROJECT_FILE):
            return Earlier((item.number,), not read.complete)
    return Earlier((), not read.complete)


def blocker_text(earlier: Earlier) -> str:
    """停止理由・進行の出力に書く、待つ原因の言い方。"""
    if earlier.blocking:
        return "先行 PR " + "、".join(f"#{n}" for n in earlier.blocking)
    return "キューの一覧（不完全で、変更ファイルを確かめきれない PR がある）"
