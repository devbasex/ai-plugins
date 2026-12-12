"""後ろの行の `after`（`tail_after`）の畳み込み（#5101）。"""

from __future__ import annotations

import pytest

from ndf.progress import model
from plan_decls import fold_plan as _fold_plan


def _tail_change(**payload):
    return model.EventDraft("lane_changed", "workflow", "a", reason="移動", payload=payload)


def test_tail_after_is_folded_kept_and_replaced():
    # 値は tuple で持ち、`after`・`touches` だけの変更では残り、空の object で空になる
    view = _fold_plan(_tail_change(tail_after={"r3": ["lb/r1"]}))
    assert view.lanes["a"].tail_after == {"r3": ("lb/r1",)}
    kept = _fold_plan(_tail_change(tail_after={"r3": ["lb/r1"]}), _tail_change(after=["b/r1"]), _tail_change(touches=["x"]))
    assert kept.lanes["a"].tail_after == {"r3": ("lb/r1",)}
    assert _fold_plan(_tail_change(tail_after={"r3": ["lb/r1"]}), _tail_change(tail_after={})).lanes["a"].tail_after == {}
    assert view.scope_log[-1].tail_after == {"r3": ("lb/r1",)}


def test_a_plan_without_tail_after_folds_as_before():
    view = _fold_plan(_tail_change(after=["b/r1"]))
    assert view.lanes["a"].tail_after == {}
    assert view.scope_log[-1].tail_after is None


def test_a_tail_after_that_is_not_an_object_fails():
    with pytest.raises((TypeError, ValueError, AttributeError)):
        _fold_plan(_tail_change(tail_after=5))
