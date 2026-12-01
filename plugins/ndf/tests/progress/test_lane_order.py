"""重なりの知らせの既定の順序（`rules.default_order`。#4304 の決定 10）。DB を使わない純粋な関数として確かめる。

知らせを開く実装は #4295 が持つので、知らせの中身（`lanes`・`rows`・`reorderable`）を直接与える。
"""

from __future__ import annotations

import pytest

from ndf.progress import lane
from ndf.progress.lane import rules


def _spec(name, after=()):
    return lane.LaneSpec(name=name, machine_id=f"t-{name}", kind="sprint", touches=("src/a",), after=tuple(after))


def _view(*specs):
    lanes = {s.name: s for s in specs}
    return lane.PlanView(machine_id="p", name="p6", state="running", rules=(), formats={}, ndf_version=None, lanes=lanes)


def _lane_rows(*states):
    return [lane.LaneRow(key=f"r{i + 1}", input={"kind": "sprint", "issues": []}, state=s) for i, s in enumerate(states)]


def _impl(implementing=False):
    """実行中の行（`gated` と実装の開始の記録を持たせる）。"""
    seq = 3 if implementing else 0
    entered = {"implement": seq} if implementing else {}
    return lane.LaneRow(
        key="r1", input={"kind": "sprint", "issues": []}, state="running", gated=True, entered=entered, implementing_seq=seq
    )


def _overlap(reorderable, lanes=("a", "b"), rows=("r1", "r1")):
    return {"kind": rules.TOUCHES_OVERLAP, "lanes": list(lanes), "rows": list(rows), "reorderable": list(reorderable)}


@pytest.mark.parametrize(
    ("rows", "notice", "after_of_a", "got"),
    [
        # after が効くレーンが無ければ、後にマージする側がベースブランチをマージして直す
        ({"a": _lane_rows("pending"), "b": _lane_rows("pending")}, _overlap([]), (), ("base_sync", None, None)),
        # 片方が実装のフェーズに入っていれば、入っていない側を後にする
        ({"a": [_impl(implementing=True)], "b": _lane_rows("pending")}, _overlap(["b"]), (), ("ordered", "b", "a/r1")),
        ({"a": _lane_rows("pending"), "b": [_impl(implementing=True)]}, _overlap(["a"]), (), ("ordered", "a", "b/r1")),
        # 両方が未着手なら、レーンの名前の辞書順で後の側を後にする（知らせの並びの順によらない）
        ({"a": _lane_rows("pending"), "b": _lane_rows("pending")}, _overlap(["a", "b"]), (), ("ordered", "b", "a/r1")),
        (
            {"a": _lane_rows("pending"), "b": _lane_rows("pending")},
            _overlap(["a", "b"], lanes=("b", "a")),
            (),
            ("ordered", "b", "a/r1"),
        ),
        # 後にする側が reorderable に無ければ入れ替える。入れ替えても無ければ base_sync
        ({"a": _lane_rows("pending"), "b": _lane_rows("pending")}, _overlap(["a"]), (), ("ordered", "a", "b/r1")),
        ({"a": _lane_rows("pending"), "b": _lane_rows("pending")}, _overlap(["c"]), (), ("base_sync", None, None)),
        # 足す after が順序のグラフで輪になる組は開いたまま残す
        ({"a": _lane_rows("pending"), "b": _lane_rows("pending")}, _overlap(["a", "b"]), ("b/r1",), ("cycle", None, None)),
    ],
)
def test_4304_default_order_puts_the_lane_not_yet_implementing_after_the_other(rows, notice, after_of_a, got):
    view = _view(_spec("a", after=after_of_a), _spec("b"))
    assert rules.default_order(view, rows, notice) == got
