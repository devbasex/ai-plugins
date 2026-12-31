"""依存の巡回の記録（#7705 のデータ構造・決定 11）: ほかの計画と 1 つの ref を共有し、公開の ref には公開でない所から読んだ中身を書かない。"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.adapters.github_limits import GitHubError
from ndf.domains.queue import dependency_record as dr
from ndf.domains.run import ref_notes

SECRET = "社外秘の決済の置き換え"
ROW = {
    **{"version": "2.0.0", "choice": "skip", "at": "2026-12-30T00:00:00+00:00", "issue": None},
    **{"reason": SECRET, "evidence": {"kind": "defect", "quote": SECRET}, "changes": [SECRET], "sources": ["o/lib"]},
}


class Hub:
    """公開範囲を返す GitHub。`seen` に無いリポジトリは `UNKNOWN`、`seen` が None なら読めない。"""

    repo = "o/main"

    def __init__(self, seen: Optional[dict[str, str]]) -> None:
        self.seen = seen

    def visibilities(self, repos: Iterable[str]) -> dict[str, str]:
        if self.seen is None:
            raise GitHubError("届かない")
        return {r: self.seen[r] if r in self.seen else "UNKNOWN" for r in repos}


@pytest.fixture
def clones(tmp_path: Path) -> tuple[Path, Path]:
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "origin.git")
    for name in ("one", "two"):
        git_sandbox.sh(tmp_path, "clone", "-q", "origin.git", name)
    return tmp_path / "one", tmp_path / "two"


def _write(main: Path, seen: Optional[dict[str, str]], record: dr.Record) -> Optional[dr.Record]:
    return dr.write_dependencies(main, Hub(seen), main / "run", record)  # type: ignore[arg-type]


def _pushed(main: Path) -> str:
    """ref に書いた文の全体。"""
    return git_sandbox.sh(main.parent / "origin.git", "log", "-1", "--format=%B", dr.REF)


def test_同じ記録を読んだ_2_つの計画のうち_書けるのは_1_つだけ(clones: tuple[Path, Path]) -> None:
    one, two = clones
    empty = dr.read_dependencies(one)
    assert empty == dr.Record() == dr.read_dependencies(two)
    mine = _write(one, {}, replace(empty, told=["npm"]))
    assert mine is not None and dr.read_dependencies(two) == mine
    assert _write(two, {}, replace(empty, told=["docker"])) is None
    assert dr.read_dependencies(one).told == ["npm"]


def test_書けない理由がほかの計画でなければ_理由を知らせる(clones: tuple[Path, Path], tmp_path: Path) -> None:
    hook = tmp_path / "origin.git/hooks/pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    with pytest.raises(ref_notes.NoteError, match="書けない"):
        _write(clones[0], {}, dr.Record(told=["npm"]))


@pytest.mark.parametrize(
    ("seen", "sources"),
    [
        ({"o/main": "PUBLIC", "o/lib": "PRIVATE"}, ["o/lib"]),
        ({"o/main": "PUBLIC"}, ["o/lib"]),  # 取得元の公開範囲を読めない
        ({"o/lib": "PRIVATE"}, ["o/lib"]),  # 書き先の公開範囲を読めない
        ({}, ["o/lib"]),
        (None, ["o/lib"]),  # GitHub に届かない
        ({"o/main": "PUBLIC", "o/open": "PUBLIC", "o/lib": "PRIVATE"}, ["o/open", "o/lib"]),  # 1 つでも公開でない
        ({"o/main": "PUBLIC"}, []),  # 読んだ所が分からない
        ({"o/main": "PUBLIC", "o/lib": "PRIVATE"}, ["o/lib", "OSV"]),
    ],
)
def test_公開の書き先と公開でない取得元の組では_理由と引用を_ref_に書かず手元に残す(
    clones: tuple[Path, Path], seen: Optional[dict[str, str]], sources: list[str]
) -> None:
    row = {**ROW, "sources": sources}
    wrote = _write(clones[0], seen, dr.Record(decisions={"git/lib": [row]}))
    assert wrote is not None and wrote.decisions == {"git/lib": [{k: ROW[k] for k in ("version", "choice", "at", "issue")}]}
    assert dr.read_dependencies(clones[1]) == wrote
    text = _pushed(clones[0])
    assert SECRET not in text and "o/open" not in text and "2.0.0" in text
    local = clones[0] / "run" / dr.LOCAL
    assert json.loads(local.read_text(encoding="utf-8")) == {"git/lib": [row]}
    # 落とした記録をもう一度書いても、手元の理由は消えない。記録から消えた判断は手元からも消える
    again = _write(clones[0], seen, replace(wrote, told=["npm"]))
    assert again is not None and json.loads(local.read_text(encoding="utf-8")) == {"git/lib": [row]}
    _write(clones[0], seen, replace(again, decisions={}))
    assert json.loads(local.read_text(encoding="utf-8")) == {}


@pytest.mark.parametrize(
    ("seen", "sources"),
    [
        ({"o/main": "PRIVATE", "o/lib": "PRIVATE"}, ["o/lib"]),
        ({"o/main": "PUBLIC", "o/lib": "PUBLIC"}, ["o/lib"]),
        ({"o/main": "PUBLIC"}, [dr.OPEN_REGISTRY]),
        ({"o/main": "PUBLIC"}, ["OSV"]),
        ({"o/main": "PUBLIC", "o/lib": "PUBLIC"}, ["o/lib", "OSV"]),
    ],
)
def test_書き先が公開でないか_取得元が公開なら_理由も_ref_に載る(
    clones: tuple[Path, Path], seen: dict[str, str], sources: list[str]
) -> None:
    decisions: dict[str, list[dict[str, Any]]] = {"npm/chalk": [{**ROW, "sources": sources}]}
    wrote = _write(clones[0], seen, dr.Record(decisions=decisions))
    assert wrote is not None and dr.read_dependencies(clones[1]).decisions == decisions
    assert not (clones[0] / "run" / dr.LOCAL).exists()
