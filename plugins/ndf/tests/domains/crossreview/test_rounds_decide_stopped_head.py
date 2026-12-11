"""`rounds_decide.stopped_head` の今の振る舞いを固定する（I-013: head の選択と空でない文字列かの検証を分ける前の固定）。

基本の場合は test_crossreview_exhausted_reuse.py にあり、ここは選択の境界（`advanced` の欠落・型違いの記録）と、
空でない文字列かの検証（空文字・文字列でない値）を縛る。"""

from __future__ import annotations

from typing import Any

import pytest

from ndf.domains.crossreview import rounds_decide as rd


@pytest.mark.parametrize(
    ("last", "head"),
    [
        # advanced が無い修正はコミットを進めたとみなす（False のときだけ飛ばす）
        ({"head": "h1", "fix": {"pushed": "p1"}}, "p1"),
        # advanced が偽でも False でなければ飛ばさない
        ({"head": "h1", "fix": {"pushed": "p1", "advanced": None}}, "p1"),
        ({"head": "h1", "fix": {"pushed": "p1", "advanced": 0}}, "p1"),
        # fix が無くテストの修正だけ
        ({"head": "h1", rd.TEST_FIXES: [{"pushed": "p2", "advanced": True}]}, "p2"),
        # Mapping でない修正は飛ばす
        ({"head": "h1", "fix": "p9", rd.TEST_FIXES: [None, 3, "x"]}, "h1"),
        ({"head": "h1", "fix": {"pushed": "p1", "advanced": True}, rd.TEST_FIXES: ["x", None]}, "p1"),
        # test_fixes が list でなければ無視する
        ({"head": "h1", "fix": {"pushed": "p1", "advanced": True}, rd.TEST_FIXES: {"pushed": "p2"}}, "p1"),
        ({"head": "h1", rd.TEST_FIXES: ({"pushed": "p2"},)}, "h1"),
        # すべての修正がコミットを進めなかった
        (
            {"head": "h1", "fix": {"advanced": False}, rd.TEST_FIXES: [{"pushed": "p2", "advanced": False}]},
            "h1",
        ),
        # 後ろの進めなかった修正を飛ばし、前の進めた修正を使う
        ({"head": "h1", rd.TEST_FIXES: [{"pushed": "p2"}, {"pushed": "p3", "advanced": False}]}, "p2"),
    ],
)
def test_stopped_head_selection(last: dict[str, Any], head: str) -> None:
    assert rd.stopped_head(last) == head


@pytest.mark.parametrize(
    "last",
    [
        # 進めた修正の pushed が空文字・文字列でない
        {"head": "h1", "fix": {"pushed": "", "advanced": True}},
        {"head": "h1", "fix": {"pushed": None, "advanced": True}},
        {"head": "h1", "fix": {"pushed": 123, "advanced": True}},
        {"head": "h1", "fix": {"pushed": ["p1"]}},
        # 進めた修正が pushed を持たないと、より前の修正の pushed や head へ戻らない
        {"head": "h1", "fix": {"pushed": "p1"}, rd.TEST_FIXES: [{"pushed": ""}]},
        # 修正を使わないときの head が空文字・文字列でない・無い
        {"head": ""},
        {"head": None},
        {"head": 1},
        {},
        {"fix": {"advanced": False}},
    ],
)
def test_stopped_head_rejects_missing_or_empty(last: dict[str, Any]) -> None:
    with pytest.raises(rd.Unjudgeable, match="止まったときの head を決められない"):
        rd.stopped_head(last)
