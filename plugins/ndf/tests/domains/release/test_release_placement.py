"""現状固定: PR の単位への振り分け（`placement.place`）の 4 行。"""

from __future__ import annotations

from ndf.contracts import facts
from ndf.domains.release.placement import Placement, place

NOTED = f"{facts.value('pr-body', 'changes', 'text')}\n\n- 変えた\n"


def test_place_puts_each_pull_by_the_directories_it_changed() -> None:
    pulls = {
        1: (frozenset({"a/x.py"}), NOTED),
        2: (frozenset({"a/x.py", "b/y.py"}), ""),
        3: (frozenset({"docs/z.md"}), NOTED),  # 単位の外・変更点がある
        4: (frozenset({"docs/z.md"}), ""),  # 単位の外・変更点が無い
        5: (frozenset({"docs/z.md"}), NOTED),  # 範囲の外だが、集める範囲にある
        6: (frozenset({"docs/z.md"}), NOTED),  # どちらの範囲にも無い
        7: (frozenset({"c/w.py"}), NOTED),  # 上げない単位を変えた
        8: (frozenset({"docs/z.md"}), NOTED),  # 範囲の中だが、集める範囲から除いた
    }
    got = place(
        {"a": "a", "b": "b", "c": "c"},
        {"a": frozenset({1, 2, 3, 4, 7, 8, 99}), "b": frozenset({2})},
        pulls,
        frozenset({3, 4, 5}),
        "a",
    )
    assert got == Placement({"a": (1, 2, 3, 5), "b": (2,)}, (3, 5), (4, 8))


def test_place_puts_every_ranged_pull_on_a_unit_at_the_root() -> None:
    pulls = {n: (frozenset({"docs/z.md"}), NOTED) for n in (1, 2)}
    assert place({"r": ""}, {"r": frozenset({1})}, pulls, frozenset({1, 2}), "r") == Placement({"r": (1,)}, (), ())
