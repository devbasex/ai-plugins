"""行の触る場所と、観測の記録の畳み込み（#4295）。DB を使わない純粋な関数として確かめる。"""

from __future__ import annotations

import dataclasses
from datetime import datetime

import pytest

from ndf.progress import lane, model
from ndf.progress.lane import rules
from ndf.progress.lane.merge_files import build_merge_files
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


# --- マージで解ける重なりの判定と計画の検査 I13（#5298） ----------------------------------------------------


def _lit(value):
    return rules.Touch(value, True)


def _pat(value):
    return rules.Touch(value, False)


@pytest.mark.parametrize(
    "a,b,path",
    [
        # 設計書の判定の表の 7 行
        (_lit("docs/guide.md"), _lit("docs/guide.md"), ("docs/guide.md", True)),
        (_pat("docs/"), _lit("docs/guide.md"), ("docs/guide.md", True)),
        (_pat("docs/guide.md"), _pat("docs/guide.md"), ("docs/guide.md", False)),
        (_pat("docs/"), _pat("docs/"), None),
        (_pat("docs/"), _pat("docs"), ("docs", False)),
        (_pat("docs/*.md"), _lit("docs/guide.md"), ("docs/guide.md", True)),
        (_pat("docs/*.md"), _pat("docs/"), None),
        # 同じパスで種類が違う組はリテラルの側を採る
        (_lit("docs"), _pat("docs"), ("docs", True)),
        # glob の文字を含むリテラルはファイル名。同じ文字を含むパターンは 1 つのパスに決まらない
        (_lit("docs/guide[ja].md"), _lit("docs/guide[ja].md"), ("docs/guide[ja].md", True)),
        (_pat("docs/guide[ja].md"), _pat("docs/guide[ja].md"), None),
        (_pat("docs/*.md"), _pat("docs/guide.md"), ("docs/guide.md", False)),
        (_pat("docs/*.md"), _pat("docs/*.md"), None),
        # 設計の記録の `/` で終わる値はディレクトリなので、1 つのパスに決まらない
        (_lit("docs/"), _lit("docs/"), None),
        (_lit("docs/"), _pat("docs/"), None),
        # 重ならない組
        (_lit("docs/a.md"), _lit("docs/b.md"), None),
    ],
)
def test_overlap_path_is_decided_only_when_one_side_is_a_single_path(a, b, path):
    assert rules.overlap_path(a, b) == path
    assert rules.overlap_path(b, a) == path


_GUIDE = ("docs/guide.md",)
_NEGATED = ("docs", "!docs/private.md")


@pytest.mark.parametrize(
    "lines,a,b,expected",
    [
        # 判定の表の 7 行（一覧は docs/guide.md）
        (_GUIDE, _lit("docs/guide.md"), _lit("docs/guide.md"), True),
        (_GUIDE, _pat("docs/"), _lit("docs/guide.md"), True),
        (_GUIDE, _pat("docs/guide.md"), _pat("docs/guide.md"), True),
        (_GUIDE, _pat("docs/"), _pat("docs/"), False),
        (_GUIDE, _pat("docs/"), _pat("docs"), False),
        (_GUIDE, _pat("docs/*.md"), _lit("docs/guide.md"), True),
        (_GUIDE, _pat("docs/*.md"), _pat("docs/"), False),
        (_GUIDE, _pat("docs/*.md"), _pat("docs/guide.md"), True),
        # 一覧に無いファイル
        (_GUIDE, _lit("docs/other.md"), _lit("docs/other.md"), False),
        # 否定のパターンがある一覧では、計画に書いた接頭辞の重なりを数える
        (("docs",), _pat("docs"), _pat("docs"), True),
        (_NEGATED, _pat("docs"), _pat("docs"), False),
        (_NEGATED, _lit("docs/guide.md"), _lit("docs/guide.md"), True),
        (_NEGATED, _lit("docs"), _pat("docs"), True),
        ((r"docs/guide\[ja\].md",), _lit("docs/guide[ja].md"), _lit("docs/guide[ja].md"), True),
        # 一覧が空
        ((), _lit("docs/guide.md"), _lit("docs/guide.md"), False),
    ],
)
def test_merge_solvable_follows_the_list(lines, a, b, expected):
    files = build_merge_files(lines)
    assert rules.merge_solvable(files, a, b, True) is expected
    assert rules.merge_solvable(files, b, a, True) is expected
    # 別のリポジトリのレーンを含む組は、一覧に当たっても解けると数えない
    assert rules.merge_solvable(files, a, b, False) is False


@pytest.mark.parametrize(
    "lines,literal,same_repo,expected",
    [
        (_NEGATED, True, True, True),
        (_NEGATED, False, True, False),
        (_NEGATED, True, False, False),
        ((), True, True, False),
    ],
)
def test_pair_solvable_judges_a_recorded_pair_again(lines, literal, same_repo, expected):
    view = dataclasses.replace(_scoped_view(), merge_files=build_merge_files(lines))
    touch = {"value": "docs", "literal": literal}
    assert rules.pair_solvable(view, {"label": "docs", "a": touch, "b": touch, "same_repo": same_repo}) is expected


def _listed_view(lines, *lanes, repos=None, **kwargs):
    """一覧 `lines` を持つ計画。`repos` はレーンの名前 → レーンのリポジトリ（無いレーンは計画のリポジトリ）。"""
    view = _scoped_view(*lanes, **kwargs)
    specs = {n: dataclasses.replace(s, repo=(repos or {}).get(n)) for n, s in view.lanes.items()}
    return dataclasses.replace(view, lanes=specs, merge_files=build_merge_files(lines))


def _rows(*names):
    return {n: [_pending(issue=i)] for i, n in enumerate(names, 1)}


def _i13(lanes, hits):
    return f"同時に動き得る行 {lanes} の触る場所が重なる（I13）: {hits}"


@pytest.mark.parametrize(
    "lines,a,b,errors",
    [
        # 一覧のファイルだけの重なりは数えない
        (_GUIDE, ["src/a", "docs/guide.md"], ["src/b", "docs/guide.md"], []),
        # 一覧の外が 1 つでも残れば断る（文には残った組だけを載せる）
        (_GUIDE, ["src/m.py", "docs/guide.md"], ["src/m.py", "docs/guide.md"], [_i13("a/r1・b/r1", "src/m.py・src/m.py")]),
        # 一覧が空なら、変える前と同じ
        ((), ["docs/guide.md"], ["docs/guide.md"], [_i13("a/r1・b/r1", "docs/guide.md・docs/guide.md")]),
        # どのレーンの触る場所にも当たらない一覧は、検査を失敗させない
        (("no/such/file.md", "no/such/dir/*"), ["src/a"], ["src/b"], []),
        (("no/such/file.md",), ["src/a"], ["src/a"], [_i13("a/r1・b/r1", "src/a・src/a")]),
    ],
)
def test_i13_does_not_count_an_overlap_the_merge_solves(lines, a, b, errors):
    view = _listed_view(lines, ("a", a), ("b", b))
    assert rules.plan_errors(view, _rows("a", "b")) == errors


def test_i13_applies_the_list_to_the_design_records():
    records = [("a", "r1", 5, ["docs/guide.md"]), ("b", "r1", 6, ["docs/guide.md"])]
    view = _listed_view(_GUIDE, ("a", ["src"]), ("b", ["src"]), records=records)
    assert rules.plan_errors(view, _rows("a", "b")) == []


def test_i13_uses_the_list_only_for_the_lanes_of_the_plan_repository():
    # 同じパスを定義した組が、計画のリポジトリ（a・b）と別のリポジトリ（c・d）にある。比較は共有しても除くのは前者だけ
    lanes = [(n, ["docs/guide.md"]) for n in "abcd"]
    view = _listed_view(_GUIDE, *lanes, repos={"b": REPO, "c": "x/other", "d": "x/other"})
    assert rules.plan_errors(view, _rows(*"abcd")) == [_i13("c/r1・d/r1", "docs/guide.md・docs/guide.md")]
