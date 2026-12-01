"""含む PR をバージョンの単位へ振り分ける（変更点のブロックに載せる先。#4882）。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple

from ndf.domains.release import changes_decide, gather, materials_decide, notes_decide


class Placement(NamedTuple):
    """PR の振り分け: 単位ごとに変更点へ載せる PR・代表の単位へ載せた単位の外の PR・どの単位の変更点にも載らない PR。"""

    placed: dict[str, tuple[int, ...]]
    outside: tuple[int, ...]
    unplaced: tuple[int, ...]


def changes_unit(files: frozenset[str], unit_dir: str) -> bool:
    """変えたファイルに単位のディレクトリ（根なら空文字で、すべてが当たる）の下のものがあるか。"""
    return unit_dir == "" or any(changes_decide.under(f, unit_dir) is not None for f in files)


def own_pulls(
    scope: gather.Scope, by_unit: Mapping[str, frozenset[int]], commits_by_since: Mapping[str, dict[int, str]], representative: str
) -> dict[str, frozenset[int]]:
    """代表でなくディレクトリが根でない単位の含む PR を、その単位のディレクトリの下を変えた PR に絞る。代表の単位はそのまま。

    単位の範囲の起点はその単位の前のリリース（タグが無ければバージョンが入ったコミット）なので、代表より古い起点の単位の範囲には、
    代表の前のリリースで出した PR が入る。絞らないと、それらが含む PR・`Ndf-Unit-Pulls`・リリース記録に載る（11.2.0 の組み立てで、
    README だけを変えたタグの無い単位の範囲の 260 件が載った。#4882）。"""
    dirs = {u.name: u.dir for u in scope.units}
    out = dict(by_unit)
    for unit, numbers in by_unit.items():
        if unit == representative or dirs[unit] == "":
            continue
        commits = commits_by_since[scope.since_by_unit[unit]]
        files = gather.changed_by_pull(scope.repo_git, {n: commits[n] for n in numbers})
        out[unit] = frozenset(n for n in numbers if changes_unit(files[n], dirs[unit]))
    return out


def place(
    dirs: Mapping[str, str],
    by_unit: Mapping[str, frozenset[int]],
    pulls: Mapping[int, tuple[frozenset[str], str]],
    eligible: frozenset[int],
    representative: str,
) -> Placement:
    """詳細設計の振り分けの表の 4 行。`dirs` は全単位のディレクトリ、`by_unit` は上げる単位ごとの範囲の含む PR（上げる単位の順）、
    `pulls` は本文を読めた PR（PR でない番号は入らない）の変えたファイルと本文、`eligible` は単位の外の PR を集める範囲の番号
    （除く番号を外したもの）。

    1. 単位のディレクトリが根なら、単位の範囲の含む PR をすべてその単位に載せる
    2. PR の変えたファイルに単位のディレクトリの下があれば、その単位に載せる（複数の単位に当たればそれぞれ）
    3. どの単位のディレクトリも変えず、本文に変更点（`has_notes`）があり、集める範囲にあれば、代表の単位に載せる
    4. どの単位のディレクトリも変えず、3 に当たらない範囲の含む PR は、どの単位の変更点にも載らない
    """
    placed = {u: [n for n in sorted(ns) if n in pulls and changes_unit(pulls[n][0], dirs[u])] for u, ns in by_unit.items()}
    ranged = frozenset().union(*by_unit.values())
    stray = sorted(n for n in pulls if (n in ranged or n in eligible) and not any(changes_unit(pulls[n][0], d) for d in dirs.values()))
    outside = tuple(n for n in stray if n in eligible and notes_decide.has_notes(pulls[n][1]))
    unplaced = tuple(n for n in stray if n in ranged and n not in outside)
    placed[representative] = sorted({*placed[representative], *outside})
    return Placement({u: tuple(ns) for u, ns in placed.items()}, outside, unplaced)


def place_pulls(
    scope: gather.Scope,
    by_unit: Mapping[str, frozenset[int]],
    reached: tuple[Mapping[str, dict[int, str]], Mapping[int, str]],
    fetched: Mapping[int, materials_decide.PullFact],
    representative: str,
) -> Placement:
    """本文を読めた PR（`fetched`）の変えたファイルを読み、単位へ振り分ける（`_place`）。

    `reached` は (範囲の起点ごとの含む PR とコミット, 単位の外の PR を集める範囲の PR とコミット)。ディレクトリを持つ単位が無ければ、
    変えたファイルは読まない。"""
    commits_by_since, eligible = reached
    found = scope.units
    commits = {n: sha for got in (*commits_by_since.values(), eligible) for n, sha in got.items() if n in fetched}
    files = gather.changed_by_pull(scope.repo_git, commits) if any(u.dir for u in found) else {}
    pulls = {n: (files[n] if n in files else frozenset(), fetched[n].body) for n in commits}
    return place({u.name: u.dir for u in found}, by_unit, pulls, frozenset(eligible), representative)
