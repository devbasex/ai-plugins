"""マージの列を、変えたファイルの重なりでなく、実際に衝突する PR の組だけに作る（#6980）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.run import collide, order

from .conftest import git
from .test_run_order import _in_line, _job
from . import test_run_order_collide
from .test_run_order_collide import LINES, _commit, _resolving
from .test_run_order_conflicts import FILES, _merged, _waits

merges = test_run_order_collide.merges  # 衝突を試すマージ先と PR を作る fixture を、この file でも使う


def _everyone(claims: Any) -> set[int]:
    """渡された先の相手と、どれも衝突しない。"""
    return set(claims)


def _no_one(_claims: Any) -> set[int]:
    """渡された先の相手と、どれも衝突する。"""
    return set()


# --- 順番の待ち --------------------------------------------------------------------------


def test_ファイルが重なっても衝突しない先の_PR_は待たずに進む(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _in_line(tmp_path, 1, 1)
    later = _in_line(tmp_path, 2, 2)
    seen = _waits(monkeypatch)  # 1 回でも待てば、行う手が無くて落ちる
    assert order.wait_turn(later, FILES, 60, 60, overtaking=order.Overtaking(apart=_everyone)) is order.Turn.MINE
    assert seen == []


def test_衝突する先の_PR_は今までどおりマージされるまで待つ(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _in_line(tmp_path, 1, 1)
    later = _in_line(tmp_path, 2, 2)
    seen = _waits(monkeypatch, _merged(tmp_path, 1))
    assert order.wait_turn(later, FILES, 60, 60, overtaking=order.Overtaking(apart=_no_one)) is order.Turn.MINE
    assert len(seen) == 1


def test_衝突を解いている先の_PR_は試さず_追い越しの決まりに任せる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    resolver, later = _in_line(tmp_path, 1, 1), _in_line(tmp_path, 2, 2)
    _resolving(resolver)
    seen = _waits(monkeypatch, _merged(tmp_path, 1))
    assert order.wait_turn(later, FILES, 60, 60, overtaking=order.Overtaking(apart=_everyone)) is order.Turn.MINE
    assert len(seen) == 1


def test_衝突しない組でも_マージ先の_CI_が落ちている間はマージを止めて待つ(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """文面では衝突しないが合わせると壊れる変更は、マージ先の push の CI が見つけ、マージの止め（#5894）で受ける。"""
    _in_line(tmp_path, 1, 1)
    later = _in_line(tmp_path, 2, 2)
    order.hold_merges(tmp_path, 1, "main の CI が落ちている")
    seen = _waits(monkeypatch, lambda: order.lift_merges(tmp_path))
    assert order.wait_turn(later, FILES, 60, 60, overtaking=order.Overtaking(apart=_everyone)) is order.Turn.MINE
    assert order.wait_base(later, 60) is False
    assert len(seen) == 1


def test_押さえに先頭を書き_先頭を渡さずに押さえ直しても残す(tmp_path: Path) -> None:
    job = _job(tmp_path)
    order.claim_turn(job, FILES, "a" * 40)
    order.claim_turn(job, FILES)
    assert job.data["hold"][order.HEAD] == "a" * 40


# --- git merge-tree で試す ---------------------------------------------------------------


def _claims(head: str) -> dict[int, dict[str, Any]]:
    return {1: {order.HEAD: head, "files": ["c.txt"]}}


@pytest.mark.parametrize(
    ("files", "want"),
    [
        ({"c.txt": LINES.replace("5", "M5")}, {1}),  # 同じファイルでも、別の行なら衝突しない
        ({"c.txt": LINES.replace("1", "M1")}, set()),
        ({"index.md": "M\n"}, {1}),  # 作り直すファイルは数えない
    ],
)
def test_先の_PR_の先頭と自分の先頭が衝突しなければ待たない(repo: Path, merges: dict[str, Any], files: dict[str, str], want: set) -> None:
    _commit(repo, merges["start"], files)
    assert collide.apart(merges["job"])(_claims(merges["head"])) == want


def test_先頭を読めないか_コミットを取れなければ_ファイルの重なりで待つ(repo: Path, merges: dict[str, Any]) -> None:
    _commit(repo, merges["start"], {"c.txt": LINES.replace("5", "M5")})
    claims = {1: {"files": ["c.txt"]}, 2: {order.HEAD: "f" * 40, "files": ["c.txt"]}}
    assert collide.apart(merges["job"])(claims) == set()


def test_同じ組の結果は使い回し_どちらかの先頭かマージ先が動けば試し直す(
    repo: Path, merges: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    tried: list[tuple[str, ...]] = []
    real = collide.new_conflicts

    def counted(job: Any, g: Any, *key: str) -> set[str]:
        tried.append(key)
        return real(job, g, *key)

    monkeypatch.setattr(collide, "new_conflicts", counted)
    apart, start = collide.apart(merges["job"]), merges["start"]
    mine = _commit(repo, start, {"c.txt": LINES.replace("5", "M5")})
    assert (apart(_claims(merges["head"])), apart(_claims(merges["head"])), len(tried)) == ({1}, {1}, 1)

    _commit(repo, start, {"c.txt": LINES.replace("1", "M1")})  # 自分の先頭が動いた
    assert (apart(_claims(merges["head"])), len(tried)) == (set(), 2)

    _commit(repo, start, {"b.txt": "B\n"})  # マージ先が動いた
    git(repo, "push", "-q", "origin", "HEAD:main")
    git(repo, "checkout", "-q", "--detach", mine)
    assert (apart(_claims(merges["head"])), len(tried)) == ({1}, 3)

    theirs = _commit(repo, start, {"c.txt": LINES.replace("2", "T2")})  # 相手の先頭が動いた
    git(repo, "checkout", "-q", "--detach", mine)
    assert (apart(_claims(theirs)), len(tried)) == ({1}, 4)
