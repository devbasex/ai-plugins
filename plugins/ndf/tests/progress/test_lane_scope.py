"""行の触る場所と、観測の記録の畳み込み（#4295）。DB を使わない純粋な関数として確かめる。"""

from __future__ import annotations

from datetime import datetime

import pytest

from ndf.progress import lane, model
from ndf.progress.lane import rules
from plan_decls import REPO

# --- 行の触る場所（#4295） ---------------------------------------------------------------------------

_DESIGN_MODES = frozenset({"standard"})


def _scoped_view(*lanes, records=(), marked=(), changes=()):
    """lanes は (名前, 触る場所)。records は (レーン, 行, 番号, 一覧)、marked は `touches_from_design` のレーン、changes は (番号, レーン, 一覧)。"""
    specs = {n: lane.LaneSpec(n, f"m-{n}", "sprint", tuple(t), touches_from_design=n in marked) for n, t in lanes}
    touches = {(ln, rk): lane.RowTouches(design_seq=seq, design=None if f is None else tuple(f)) for ln, rk, seq, f in records}
    log = tuple(lane.ScopeChange(seq, ln, files=tuple(f)) for seq, ln, f in changes)
    return lane.PlanView("p", "p1", "running", (), {}, None, specs, repo=REPO, touches=touches, scope_log=log, design_modes=_DESIGN_MODES)


def _pending(key="r1", *, args=(), kind="sprint", issue=1):
    return lane.LaneRow(key, {"kind": kind, "issues": [issue], "args": list(args)}, "pending")


def _values(scope):
    return [(t.value, t.literal) for t in scope]


@pytest.mark.parametrize(
    "records,changes,expected",
    [
        ([("a", "r1", 5, ["src/x.py"])], [], [("src/x.py", True)]),
        ([("a", "r1", 5, [])], [], []),
        ([("a", "r1", 5, None)], [], [("src", False)]),
        ([("a", "r1", 5, ["src/x.py"])], [(7, "a", ["src"])], [("src", False)]),
        ([("a", "r1", 5, ["src/x.py"])], [(3, "a", ["src"])], [("src/x.py", True)]),
        ([], [], [("src", False)]),
    ],
)
def test_row_scope_is_the_design_record_or_the_declaration(records, changes, expected):
    view = _scoped_view(("a", ["src"]), records=records, changes=changes)
    assert _values(rules.row_scope(view, "a", _pending())) == expected


@pytest.mark.parametrize(
    "marked,row,expected",
    [
        (("a",), _pending(), True),
        (("a",), _pending(args=["--mode", "light"]), False),
        (("a",), _pending(args=["--mode=standard"]), True),
        (("a",), _pending(kind="loop"), False),
        (("a",), lane.LaneRow("r1", {"kind": "sprint"}, "running", gated=True, implementing_seq=3), False),
        ((), _pending(), False),
    ],
)
def test_a_marked_row_waits_for_the_design_value_until_it_implements(marked, row, expected):
    view = _scoped_view(("a", ["src"]), marked=marked)
    assert rules.touches_unsettled(view, "a", row) is expected


def test_i13_compares_the_design_records_as_literal_paths():
    rows = {"a": [_pending()], "b": [_pending(issue=2)]}
    apart = _scoped_view(
        ("a", ["src"]),
        ("b", ["src"]),
        records=[("a", "r1", 5, ["data/report[1].csv"]), ("b", "r1", 6, ["data/report1.csv"])],
    )
    assert rules.plan_errors(apart, rows) == []
    same = _scoped_view(("a", ["lib/a"]), ("b", ["lib/b"]), records=[("a", "r1", 5, ["src/m.py"]), ("b", "r1", 6, ["src/m.py"])])
    assert ["I13" in e for e in rules.plan_errors(same, rows)] == [True]


def test_i13_does_not_compare_a_row_that_waits_for_the_design_value():
    rows = {"a": [_pending()], "b": [_pending(issue=2)]}
    view = _scoped_view(("a", ["src"]), ("b", ["src"]), marked=("a",))
    assert rules.plan_errors(view, rows) == []


@pytest.mark.parametrize(
    "a,b,expected",
    [
        (("src", False), ("src/main.py", True), True),
        (("src/*.py", False), ("src/main.py", True), True),
        (("data/report[1].csv", False), ("data/report1.csv", True), True),
        (("data/report[1].csv", True), ("data/report1.csv", True), False),
        (("src/", True), ("src/main.py", True), True),
        (("src/main.py", False), ("src", True), False),
    ],
)
def test_touches_meet_reads_only_declarations_as_patterns(a, b, expected):
    x, y = rules.Touch(*a), rules.Touch(*b)
    assert rules.touches_meet(x, y) is expected
    assert rules.touches_meet(y, x) is expected


def _found(seq, row, source, **body):
    draft = model.EventDraft("touches_found", "workflow", "a", payload={"row": row, "source": source, **body})
    return model.Event(seq, datetime(2026, 1, 1), model.recorded("plan", draft))


def test_touches_records_fold_by_row():
    created = model.EventDraft("created", "organizer", "@plan", payload={"name": "p", "rules": [], "formats": {}})
    added = model.EventDraft("lane_added", "organizer", "a", payload={"machine_id": "m", "kind": "sprint", "touches": ["src"], "after": []})
    events = [
        model.Event(1, datetime(2026, 1, 1), model.recorded("plan", created)),
        model.Event(2, datetime(2026, 1, 1), model.recorded("plan", added)),
        _found(3, "r1", "design", design_pr=9, files=["a.py"]),
        _found(4, "r1", "diff", files=["b.py"], pulls=[{"repo": "o/r", "pr": 1}], **{"from": []}),
        _found(5, "r1", "diff", files=["c.py"], **{"from": [{"repo": "o/r", "pr": 1, "base": "s", "head": "h"}]}),
        _found(6, "r1", "diff", files=[], final=True),
        _found(7, "r1", "diff", files=None, final=True, reason="読めない"),
        _found(8, "r2", "design", design_pr=None, files=None, reason="design_pr が無い"),
    ]
    view = lane.fold_plan("p", events)
    got = view.touches[("a", "r1")]
    assert (got.design_seq, got.design_pr, got.design, got.final_seq) == (3, 9, ("a.py",), 7)
    assert got.changed == {"b.py", "c.py"} and got.read == {("o/r", 1, "s", "h")} and got.pulls == {("o/r", 1)}
    assert (view.touches[("a", "r2")].design_seq, view.touches[("a", "r2")].design) == (8, None)
    assert [(c.seq, c.row) for c in view.scope_log] == [(2, None), (3, "r1"), (8, "r2")]
