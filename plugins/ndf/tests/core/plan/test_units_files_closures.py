"""`units_files._parallel_rows` が使う、間接を含む単位の依存のたどり方を固定する（I-002 の前）。"""

from __future__ import annotations

from ndf.core.plan import units_decide as ud
from ndf.core.plan import units_files as uf


def _view(name: str, order: int, *after: tuple[str, str], file: str = "a.json", touches=None, issues=(7,)) -> ud.View:
    return ud.View(
        file=file,
        name=name,
        order=order,
        merge=1,
        after=tuple((f, n, "理由") for f, n in after),
        issues=issues,
        tasks=("T1",),
        criteria=(),
        lines=10,
        actual_lines=None,
        touches=touches if touches is not None else (f"src/{file}/{name}.py",),
    )


def _parallel(views) -> dict[str, list[str]]:
    """単位の名前 → 並列に流せる相手の表記。"""
    out = {}
    for row in uf._parallel_rows(views, views):
        for line in row[2].split("\n"):
            name, _, others = line.partition(": ")
            out[name] = [] if others == uf._NONE else others.split(uf._JOIN)
    return out


def test_indirect_dependency_is_not_parallel():
    a = _view("A", 1)
    b = _view("B", 2, ("a.json", "A"))
    c = _view("C", 3, ("a.json", "B"))
    d = _view("D", 1)
    got = _parallel([a, b, c, d])
    assert got == {"A": ["D"], "D": ["A", "B", "C"], "B": ["D"], "C": ["D"]}


def test_diamond_dependency_keeps_siblings_parallel():
    a = _view("A", 1)
    b = _view("B", 2, ("a.json", "A"))
    c = _view("C", 2, ("a.json", "A"))
    d = _view("D", 3, ("a.json", "B"), ("a.json", "C"))
    got = _parallel([a, b, c, d])
    assert got == {"A": [], "B": ["C"], "C": ["B"], "D": []}


def test_cycle_and_units_behind_it_are_not_parallel():
    a = _view("A", 0, ("a.json", "B"))
    b = _view("B", 0, ("a.json", "A"))
    c = _view("C", 0, ("a.json", "A"))
    d = _view("D", 1)
    got = _parallel([a, b, c, d])
    assert got == {"A": ["D"], "B": ["D"], "C": ["D"], "D": ["A", "B", "C"]}


def test_self_loop_does_not_hide_the_other_units():
    a = _view("A", 0, ("a.json", "A"))
    b = _view("B", 1)
    assert _parallel([a, b]) == {"A": ["B"], "B": ["A"]}


def test_dependency_across_files_is_followed_indirectly():
    a = _view("A", 1, file="a.json", issues=(7,))
    b = _view("B", 2, ("a.json", "A"), file="b.json", issues=(9,))
    c = _view("C", 3, ("b.json", "B"), file="c.json", issues=(11,))
    e = _view("E", 1, file="c.json", issues=(11,))
    got = _parallel([a, b, c, e])
    assert got["C"] == ["E"]
    assert got["A"] == ["E（#11）"]


def test_shared_touches_block_parallel_even_without_dependency():
    a = _view("A", 1, touches=("src/x.py",))
    b = _view("B", 1, touches=("src/x.py",))
    c = _view("C", 1, touches=("src/y.py",))
    assert _parallel([a, b, c]) == {"A": ["C"], "B": ["C"], "C": ["A", "B"]}
