"""衝突を解いている PR を、また衝突させる PR が追い越さない（#6969）。"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters.git import Git
from ndf.domains.run import collide, flow, order
from ndf.domains.run.outside import Answer

from .conftest import git
from .test_run import Fake, drive
from .test_run_order import _in_line
from .test_run_order_conflicts import FILES, _conflicting, _keep, _merged, _waits


def _resolving(job: flow.Job, *, minutes_ago: float = 0) -> None:
    """`job` が衝突を解き始めた（`minutes_ago` 分前に）。"""
    order.start_resolving(job, "a" * 40, "b" * 40)
    job.data["hold"][order.RESOLVING_AT] = time.time() - minutes_ago * 60
    flow.keep(job)


def _collides(mine: bool, base: bool = False) -> order.Collides:
    """自分の先頭のマージが相手をまた衝突させるか（`mine`）・いまのマージ先がもうまた衝突させたか（`base`）を返す偽物。"""
    return lambda _hold, by_mine: mine if by_mine else base


def test_衝突を解いている相手をまた衝突させるなら_解き終えるのを待ち_待つ理由を出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolver, green = _in_line(tmp_path, 1, 1), _in_line(tmp_path, 2, 2)
    _resolving(resolver)
    shown: list[str] = []

    def resolved() -> None:
        shown.append(order.waiting_text(green.data["waiting"], datetime.now(timezone.utc)))
        _merged(tmp_path, 1)()

    seen = _waits(monkeypatch, resolved)
    turn = order.wait_turn(green, FILES, 60, 60, overtaking=order.Overtaking(lambda _repaired: True, _collides(True)))
    assert (turn, len(seen)) == (order.Turn.MINE, 1)
    assert shown[0].startswith("#1 が衝突を解き終えるのを待っている")


def test_衝突を解いている相手をまた衝突させなければ_今までどおり追い越す(tmp_path: Path) -> None:
    resolver, green = _in_line(tmp_path, 1, 1), _in_line(tmp_path, 2, 2)
    _resolving(resolver)
    assert (
        order.wait_turn(green, FILES, 60, 60, overtaking=order.Overtaking(lambda _repaired: True, _collides(False))) is order.Turn.OVERTAKE
    )


@pytest.mark.parametrize(("already", "want"), [(False, order.Turn.OVERTAKE), (True, order.Turn.MINE)])
def test_上限を過ぎても解き終えなければ_まだ誰もまた衝突させていない間だけ_1_件追い越す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, already: bool, want: order.Turn
) -> None:
    resolver, green = _in_line(tmp_path, 1, 1), _in_line(tmp_path, 2, 2)
    _resolving(resolver, minutes_ago=2)
    _waits(monkeypatch, _merged(tmp_path, 1))
    assert order.wait_turn(green, FILES, 60, 60, overtaking=order.Overtaking(lambda _repaired: True, _collides(True, already))) is want


def test_CI_の失敗を直している相手には_衝突を試さずに順番を譲られる(tmp_path: Path) -> None:
    resolver, green = _in_line(tmp_path, 1, 1), _in_line(tmp_path, 2, 2)
    _resolving(resolver)
    _keep(resolver, order.step_aside)
    assert order.wait_turn(green, FILES, 60, 60, overtaking=order.Overtaking(lambda _repaired: True, _collides(True))) is order.Turn.MINE


def test_急ぎの_Issue_は_衝突を解いている相手をまた衝突させても待たない(tmp_path: Path) -> None:
    resolver, _second, urgent = (_in_line(tmp_path, n, n) for n in (1, 2, 3))
    _keep(resolver, order.start_landing)  # 先頭へ移しても、マージを始めた相手は先にいる
    _resolving(resolver)
    assert order.move_first(urgent) is None
    assert (
        order.wait_turn(urgent, FILES, 60, 60, overtaking=order.Overtaking(lambda _repaired: True, _collides(True))) is order.Turn.OVERTAKE
    )


# --- 実際に衝突するかを git merge-tree で試す ------------------------------------------------


def _commit(repo: Path, start: str, files: dict[str, str]) -> str:
    git(repo, "checkout", "-q", "--detach", start)
    for name, text in files.items():
        (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "変える")
    return git(repo, "rev-parse", "HEAD").strip()


LINES = "1\n2\n3\n4\n5\n"


@pytest.fixture
def merges(repo: Path) -> dict[str, Any]:
    """作り直す `index.md` を設定したマージ先と、衝突を解いている PR（`c.txt` の 1 行目を変えた）と、その PR が衝突しているマージ先。"""
    project = repo / ".ndf/project.json"
    project.write_text(
        json.dumps({**json.loads(project.read_text()), "workflow": {"regenerate": [{"paths": ["index.md"], "command": "x"}]}})
    )
    start = _commit(repo, "HEAD", {"c.txt": LINES, "index.md": "i\n"})
    git(repo, "push", "-q", "origin", "HEAD:main")
    git(repo, "fetch", "-q")
    head = _commit(repo, start, {"a.txt": "R\n", "c.txt": LINES.replace("1", "R1"), "index.md": "R\n"})
    since = _commit(repo, start, {"a.txt": "B\n"})
    job = flow.Job.open(7, repo / ".ndf/run", repo, Fake(repo))
    job.data.update(worktree=str(repo), remote="origin", base="main")
    return {"job": job, "head": head, "since": since, "start": start}


@pytest.mark.parametrize(
    ("files", "want"),
    [
        ({"c.txt": LINES.replace("5", "M5")}, set()),  # 同じファイルでも、別の行なら衝突しない
        ({"c.txt": LINES.replace("1", "M1")}, {"c.txt"}),
        ({"index.md": "M\n"}, set()),  # 作り直すファイルは数えない
        ({"a.txt": "M\n"}, set()),  # 相手がもう衝突しているファイルは、新しい衝突に数えない
    ],
)
def test_重なりでなく実際に衝突するかで決め_作り直すファイルは数えない(
    repo: Path, merges: dict[str, Any], files: dict[str, str], want: set
) -> None:
    mine = _commit(repo, merges["since"], files)
    assert collide.new_conflicts(merges["job"], Git(repo), merges["head"], merges["since"], mine) == want


def test_押さえの先頭と自分の先頭を試す(repo: Path, merges: dict[str, Any]) -> None:
    hold = {order.RESOLVING_HEAD: merges["head"], order.RESOLVING_BASE: merges["since"]}
    collides = collide.checker(merges["job"])
    _commit(repo, merges["since"], {"c.txt": LINES.replace("1", "M1")})
    assert collides(hold, True)
    _commit(repo, merges["since"], {"c.txt": LINES.replace("5", "M5")})
    assert not collides(hold, True)
    assert not collides({}, True)  # 先頭を書かない前のバージョンの押さえは、今までどおり追い越す


# --- 衝突を解き終えて push する前に、進んだマージ先と衝突するなら続けて解く ------------------------


class Advancing(Fake):
    """衝突を最初に解く間に、マージ先が同じ行をもう一度変える。"""

    def __init__(self, main: Path, other: Path):
        super().__init__(main)
        self.other, self.resolved = other, 0

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        if "# 失敗の記録" in prompt and "と衝突" in prompt.split("# 失敗の記録")[-1]:
            self.resolved += 1
            if self.resolved == 1:
                git(self.other, "pull", "-q")
                (self.other / "a.txt").write_text("また別の変更\n")
                git(self.other, "commit", "-q", "-am", "また別の変更")
                git(self.other, "push", "-q")
        return super().ask(prompt, worktree, step, env)


def test_衝突を解き終えて_push_する前にマージ先と衝突するなら_続けて解いてから_push_する(repo: Path, tmp_path: Path) -> None:
    outside = Advancing(repo, tmp_path / "other")
    _conflicting(repo, tmp_path, outside, "a.txt")
    data = drive(repo, outside)
    assert (data["status"], data["conflicts"], outside.resolved) == ("done", 2, 2)
    assert len(outside.heads) == 2  # CI を待ったのは、最初の先頭と、2 回解いた後の先頭だけ
    tip = git(tmp_path / "origin.git", "rev-parse", "main").strip()
    assert git(repo, "merge-base", "--is-ancestor", tip, outside.heads[-1]) == ""
