"""人に使われるもののバージョン種別は、人が挙げていなければ、判断の AI の回答によらず PATCH にする（#8168）。"""

from __future__ import annotations

from typing import Any, Optional

import pytest
from ndf.domains.queue import settle, shape

from .test_queue_plan import MAIN, Fake, answer

RELEASE = {"release_pr": True, "versioned": True}
GUARDED = {"rules": {"phase": "initial", "approval": {"production": True}, "release": RELEASE}}


def _settle(entry: dict[str, Any], wish: Optional[str] = None, judged: Optional[dict[str, Any]] = None, **over: Any) -> list[str]:
    wishes = [] if wish is None else [{"text": wish}]
    return settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(**over), **(judged or {})}, wishes)


@pytest.mark.parametrize("judged", [{}, GUARDED])
@pytest.mark.parametrize("basis", ["product", None])
@pytest.mark.parametrize("level", ["minor", "major"])
def test_人が挙げていない_minor_と_major_は問わずに_patch_で出す(level: str, basis: Optional[str], judged: dict[str, Any]) -> None:
    entry = shape.new_entry()
    assert _settle(entry, judged=judged, release=level, release_basis=basis) == []
    assert (entry["release"], entry["release_ask"]) == ("patch", None)


def test_判断の_AI_が人の回答と読み違えても_要望が幅もバージョンも挙げていなければ_patch_で出す() -> None:
    entry = shape.new_entry()
    _settle(entry, "バージョンを出して", release="major", release_basis="product", release_answered=True)
    assert (entry["release"], entry["release_ask"]) == ("patch", None)


@pytest.mark.parametrize("wish", ["minor で出す", "12.3.0 で出す"])
def test_人が幅か次のバージョンを挙げたら_その幅で出し_後の判断でも変えない(wish: str) -> None:
    entry = shape.new_entry()
    assert _settle(entry, wish, release="minor", release_basis="product", release_answered=True) == []
    assert (entry["release"], entry["release_ask"]) == ("minor", None)
    _settle(entry, release="patch", release_basis="product")
    assert entry["release"] == "minor"


def test_承認を求める要望が幅を挙げたら_その幅で出し_後の判断でも変えない() -> None:
    entry = shape.new_entry()
    wish = "minor で出す。承認はオーナーに求める"
    assert _settle(entry, wish, release="minor", release_basis="product", release_approval=True) == []
    assert (entry["release"], entry["release_ask"]) == ("minor", None)
    _settle(entry, release="patch", release_basis="product")
    assert entry["release"] == "minor"


@pytest.mark.parametrize("basis", ["library", "project"])
@pytest.mark.parametrize("level", ["minor", "major"])
def test_ライブラリーと自分の決まりを持つリポジトリは_今までどおり人に問うか承認で決める(level: str, basis: str) -> None:
    entry = shape.new_entry()
    _settle(entry, release=level, release_basis=basis)
    assert (entry["release"], entry["release_ask"]["level"]) == (None, level)
    entry = shape.new_entry()
    _settle(entry, judged=GUARDED, release=level, release_basis=basis)
    assert (entry["release"], entry["release_ask"]) == (level, None)


def test_前のバージョンが出した上げてよいかの質問は_次に出すと決めた判断で外す() -> None:
    entry = shape.new_entry()
    _settle(entry, release="major", release_basis="library")
    _settle(entry, release="patch", release_basis="product")
    assert (entry["release"], entry["release_ask"]) == ("patch", None)
