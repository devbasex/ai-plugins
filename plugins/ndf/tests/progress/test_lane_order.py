"""重なりの知らせの既定の順序（`rules.default_order`。#4304 の決定 10）。DB を使わない純粋な関数として確かめる。

知らせを開く実装は #4295 が持つので、知らせの中身（`lanes`・`rows`・`design_files`・`reorderable`）を直接与える。
"""

from __future__ import annotations

import dataclasses

import pytest

from ndf.progress import lane
from ndf.progress.lane import rules
from ndf.progress.lane.merge_files import build_merge_files
from ndf.progress.plan import touches_decide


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


def _overlap(reorderable, lanes=("a", "b"), rows=("r1", "r1"), design=("src/a/x.py",)):
    return {
        "kind": rules.TOUCHES_OVERLAP,
        "lanes": list(lanes),
        "rows": list(rows),
        "design_files": list(design),
        "reorderable": list(reorderable),
    }


def test_4295_default_order_does_not_order_an_overlap_of_changed_files_only():
    """設定の外の変更だけの重なり（`design_files` が空）は、知らせるだけで `after` を足さない（#4295 の受け入れ条件 5）。"""
    rows = {"a": _lane_rows("pending"), "b": _lane_rows("pending")}
    assert rules.default_order(_view(_spec("a"), _spec("b")), rows, _overlap(["a", "b"], design=())) == ("base_sync", None, None)


@pytest.mark.parametrize("released", [("a", "r1"), ("b", "r1")])
def test_4295_default_order_does_not_order_after_a_released_row(released):
    """PR をマージした作業（`released`）は `after` の起点にも後の側にもしない（#4304 の I6）。"""
    view = dataclasses.replace(_view(_spec("a"), _spec("b")), released=frozenset({released}))
    rows = {"a": [_impl(implementing=True)], "b": _lane_rows("pending")}
    assert rules.default_order(view, rows, _overlap(["a", "b"])) == ("base_sync", None, None)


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


# --- 一覧のファイルだけの重なり（#5298 の受け入れ条件 4・5・8） ------------------------------------------------


LISTED_FILES = ("docs/a/x.md", "docs/glossary/*")


def _listed_view(lines=LISTED_FILES, *specs):
    view = _view(*(specs or (_spec("a"), _spec("b"))))
    return dataclasses.replace(view, merge_files=build_merge_files(lines))


def _pair(label, a, b=None, literal=True, same_repo=True):
    b = a if b is None else b
    return {"label": label, "a": {"value": a, "literal": literal}, "b": {"value": b, "literal": literal}, "same_repo": same_repo}


def _listed_notice(design, pairs, reorderable=("a", "b")):
    return {**_overlap(reorderable, design=design), "design_pairs": list(pairs)}


PENDING_TWO = {"a": _lane_rows("pending"), "b": _lane_rows("pending")}


def test_5298_4_an_overlap_only_of_listed_files_closes_without_after():
    md = "docs/a/x.md"
    notice = _listed_notice([md], [_pair(md, md)])
    assert rules.default_order(_listed_view(), PENDING_TWO, notice) == ("listed", None, None)


def test_5298_5_an_overlap_with_a_file_out_of_the_list_still_orders():
    md, py = "docs/a/x.md", "src/a/x.py"
    notice = _listed_notice([md, py], [_pair(md, md), _pair(py, py)])
    assert rules.default_order(_listed_view(), PENDING_TWO, notice) == ("ordered", "b", "a/r1")


@pytest.mark.parametrize("lines", [(), None])
def test_5298_8_without_a_list_the_order_is_the_same_as_before(lines):
    md = "docs/a/x.md"
    notice = _listed_notice([md], [_pair(md, md)])
    view = _view(_spec("a"), _spec("b")) if lines is None else _listed_view(lines)
    assert rules.default_order(view, PENDING_TWO, notice) == ("ordered", "b", "a/r1")


def test_5298_the_list_is_read_only_after_the_checks_that_already_close_with_base_sync():
    md = "docs/a/x.md"
    assert rules.default_order(_listed_view(), PENDING_TWO, _listed_notice([md], [_pair(md, md)], reorderable=())) == (
        "base_sync",
        None,
        None,
    )


def test_5298_same_label_from_another_pair_is_judged_by_its_own_pair():
    # レーン a が `docs/` と `docs`、b が `docs/` を触る場所に書いた組。（docs/, docs/）はパスに決まらないので解けない
    pairs = [_pair("docs", "docs", "docs/", literal=False), _pair("docs", "docs/", "docs/", literal=False)]
    assert not rules.design_listed(_listed_view(("docs",)), _listed_notice(["docs"], pairs))
    # 一覧に否定があれば、接頭辞どうしは解けず、リテラルどうしは解ける
    negated = _listed_view(("docs", "!docs/private.md"))
    assert not rules.design_listed(negated, _listed_notice(["docs"], [_pair("docs", "docs", literal=False)]))
    assert rules.design_listed(negated, _listed_notice(["docs"], [_pair("docs", "docs")]))


def test_5298_a_label_without_material_or_a_notice_of_the_former_shape_is_not_listed():
    md = "docs/a/x.md"
    assert not rules.design_listed(_listed_view(), _listed_notice([md, "src/x.py"], [_pair(md, md)]))
    assert not rules.design_listed(_listed_view(), _overlap(["a", "b"], design=[md]))
    assert not rules.design_listed(_listed_view(), _listed_notice([], []))


def test_5298_a_pair_of_another_repository_is_not_listed():
    md = "docs/a/x.md"
    assert not rules.design_listed(_listed_view(), _listed_notice([md], [_pair(md, md, same_repo=False)]))


def test_5298_the_overlap_carries_the_pairs_that_made_the_design_overlap():
    md = "docs/a/x.md"
    specs = {n: lane.LaneSpec(n, f"m-{n}", "sprint", (md,)) for n in ("a", "b")}
    other = {"c": lane.LaneSpec("c", "m-c", "sprint", (md,), repo="https://example.invalid/o/other")}
    view = lane.PlanView("p", "p", "running", (), {}, None, {**specs, **other}, repo="https://example.invalid/o/r")
    row = lane.LaneRow("r1", {"kind": "sprint", "issues": []}, "running")
    side = lane.PlanSide(view, {n: [row] for n in view.lanes}, {"a": "o/r", "b": "o/r", "c": "o/r"})
    every = {lane.RowRef("p", n, "r1") for n in view.lanes}
    got = {(o.own.lane, o.other.lane): o.design_pairs for o in lane.overlap_pairs(side, (), every)}
    item = {"label": md, "a": {"value": md, "literal": False}, "b": {"value": md, "literal": False}}
    assert got[("a", "b")] == ({**item, "same_repo": True},)
    # 計画のリポジトリの外で動くレーンを含む組は、一覧に当たってもマージで解けると数えない
    assert got[("a", "c")] == ({**item, "same_repo": False},)


# --- 知らせの材料と作り直し（`touches_decide`） ---------------------------------------------------------------


def _ov(*pairs, files=None):
    own, other = lane.RowRef("p", "a", "r1"), lane.RowRef("p", "b", "r1")
    labels = sorted({p["label"] for p in pairs})
    scoped = tuple({"label": p["label"], "own": p["a"]["value"], "other": p["b"]["value"]} for p in pairs)
    return lane.Overlap(own, other, tuple(files or labels), scoped, tuple(pairs))


def _notice_view(lines=LISTED_FILES, requests=None, design_overlaps=()):
    view = _listed_view(lines)
    return dataclasses.replace(view, requests=requests or {}, design_overlaps=design_overlaps)


def _held(body, closed=None, rule=None, key="q1"):
    return {key: lane.Request(key, "a", body, None, closed=closed, closed_rule=rule)}


def test_5298_a_notice_carries_the_pairs_of_its_design_files():
    md = "docs/a/x.md"
    [body] = touches_decide.overlap_notices(_notice_view(), [_ov(_pair(md, md))], {lane.RowRef("p", "a", "r1")}).open
    assert body["design_files"] == [md] and body["design_pairs"] == [_pair(md, md)]


def test_5298_a_notice_is_made_again_when_the_pair_of_a_label_changes():
    path = "docs/guide.md"
    first = touches_decide.overlap_notices(_notice_view(), [_ov(_pair(path, path))], {lane.RowRef("p", "a", "r1")})
    [body] = first.open
    view = _notice_view(requests=_held(body), design_overlaps=first.design_overlaps)
    own = {lane.RowRef("p", "a", "r1")}
    # 同じ組なら作り直さない
    assert touches_decide.overlap_notices(view, [_ov(_pair(path, path))], own).open == ()
    # 表示値が増えなくても、リテラルどうしから接頭辞どうしへ変われば作り直す
    again = touches_decide.overlap_notices(view, [_ov(_pair(path, path, literal=False))], own)
    assert again.close == (("q1", touches_decide.CLOSE_REPAIRED),) and [b["design_pairs"] for b in again.open] == [
        [_pair(path, path, literal=False)]
    ]


def test_5298_pairs_of_labels_not_observed_again_are_kept_without_making_the_notice_again():
    x, y = "docs/glossary/a.json", "docs/glossary/b.json"
    own = {lane.RowRef("p", "a", "r1")}
    first = touches_decide.overlap_notices(_notice_view(), [_ov(_pair(x, x), _pair(y, y))], own)
    [body] = first.open
    view = _notice_view(requests=_held(body), design_overlaps=first.design_overlaps)
    assert touches_decide.overlap_notices(view, [_ov(_pair(x, x))], own).open == ()


def test_5298_pairs_out_of_the_design_files_are_not_kept():
    md, py = "docs/a/x.md", "src/a/x.py"
    current = lane.Request("q1", "a", {"design_files": [md], "design_pairs": [_pair(md, md)]}, None)
    assert touches_decide._kept_pairs(current, _ov(_pair(md, md), _pair(py, py)), {md}) == [_pair(md, md)]


def test_5298_a_notice_closed_as_listed_opens_again_when_the_file_leaves_the_list():
    md = "docs/a/x.md"
    own = {lane.RowRef("p", "a", "r1")}
    first = touches_decide.overlap_notices(_notice_view(), [_ov(_pair(md, md))], own)
    [body] = first.open
    closed = _held(body, closed="一覧", rule="listed")
    # 一覧にあるままなら開かない
    view = _notice_view(requests=closed, design_overlaps=first.design_overlaps)
    assert touches_decide.overlap_notices(view, [_ov(_pair(md, md))], own).open == ()
    # 一覧から外すと、差分の新しい重なりが同じ観測にあっても、設計の全表示値で開く
    out = _notice_view(lines=("docs/glossary/*",), requests=closed, design_overlaps=first.design_overlaps)
    both = touches_decide.Context(reorderable={lane.RowRef("p", n, "r1"): True for n in ("a", "b")})
    [opened] = touches_decide.overlap_notices(out, [_ov(_pair(md, md), files=(md, "src/new.py"))], own, both).open
    assert (opened["source"], opened["design_files"], opened["design_pairs"]) == ("design", [md], [_pair(md, md)])
    assert rules.default_order(out, PENDING_TWO, opened) == ("ordered", "b", "a/r1")
    # base_sync で閉じた組は、一覧が変わっただけでは開かない
    synced = _notice_view(
        lines=("docs/glossary/*",), requests=_held(body, closed="同期", rule="base_sync"), design_overlaps=first.design_overlaps
    )
    assert touches_decide.overlap_notices(synced, [_ov(_pair(md, md))], own).open == ()


def test_5298_a_diff_only_notice_closed_after_listed_does_not_hide_the_listed_close():
    md, py = "docs/a/x.md", "src/new.py"
    own = {lane.RowRef("p", "a", "r1")}
    first = touches_decide.overlap_notices(_notice_view(), [_ov(_pair(md, md))], own)
    [body] = first.open
    closed = _held(body, closed="一覧", rule="listed")
    # 一覧にあるまま差分だけの新しい重なりが見つかると、設計の重なりを持たない知らせが開き、base_sync で閉じる
    view = _notice_view(requests=closed, design_overlaps=first.design_overlaps)
    [diff] = touches_decide.overlap_notices(view, [_ov(_pair(md, md), files=(md, py))], own).open
    assert (diff["source"], diff["design_files"]) == ("diff", [])
    both = {**closed, **_held(diff, closed="同期", rule="base_sync", key="q2")}
    # 一覧から外すと、設計の重なりを最後に扱った知らせが listed で閉じているので開き直し、既定の順序が after を足す
    out = _notice_view(lines=("docs/glossary/*",), requests=both, design_overlaps=first.design_overlaps)
    every = touches_decide.Context(reorderable={lane.RowRef("p", n, "r1"): True for n in ("a", "b")})
    [opened] = touches_decide.overlap_notices(out, [_ov(_pair(md, md), files=(md, py))], own, every).open
    assert (opened["source"], opened["design_files"]) == ("design", [md])
    assert rules.default_order(out, PENDING_TWO, opened) == ("ordered", "b", "a/r1")


def test_5298_an_open_diff_only_notice_is_replaced_when_the_list_changes_before_it_closes():
    md, py = "docs/a/x.md", "src/new.py"
    own = {lane.RowRef("p", "a", "r1")}
    first = touches_decide.overlap_notices(_notice_view(), [_ov(_pair(md, md))], own)
    [body] = first.open
    closed = _held(body, closed="一覧", rule="listed")
    view = _notice_view(requests=closed, design_overlaps=first.design_overlaps)
    [diff] = touches_decide.overlap_notices(view, [_ov(_pair(md, md), files=(md, py))], own).open
    # 差分だけの知らせが開いている（まだ base_sync で閉じていない）間に、一覧から外す
    both = {**closed, **_held(diff, key="q2")}
    out = _notice_view(lines=("docs/glossary/*",), requests=both, design_overlaps=first.design_overlaps)
    every = touches_decide.Context(reorderable={lane.RowRef("p", n, "r1"): True for n in ("a", "b")})
    got = touches_decide.overlap_notices(out, [_ov(_pair(md, md), files=(md, py))], own, every)
    # 一覧の変更を通り過ぎるこの観測で、差分だけの知らせを閉じ、設計の重なりを含む知らせに置き換える
    assert got.close == (("q2", touches_decide.CLOSE_RELISTED),)
    [opened] = got.open
    assert (opened["source"], opened["design_files"]) == ("design", [md])
    assert rules.default_order(out, PENDING_TWO, opened) == ("ordered", "b", "a/r1")
    # 一覧にあるままなら、差分だけの知らせは置き換えない
    kept = _notice_view(requests=both, design_overlaps=first.design_overlaps)
    assert touches_decide.overlap_notices(kept, [_ov(_pair(md, md), files=(md, py))], own).close == ()
