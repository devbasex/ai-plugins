"""棚卸しの人の判断待ちを、人の承認へ直に出さずにレフェリーが捌く（#6505）。外の口は偽物で、Issue の本文と質問は本物の形で残す。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf.core import places
from ndf.domains.ask import store
from ndf.domains.queue import decisions, referee, shape, stocktake_asks, stocktake_run
from ndf.domains.run import leftover, start_conditions

from .test_queue_referee import World as RefereeWorld
from .test_queue_referee import _close, _entry, _judge  # noqa: F401 クリーンアップの fixture を持ち込む


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    return repo


class World(RefereeWorld):
    """Issue 123 の本文を持ち、レフェリーの決めたことを本文に残し、人に問う判断待ちを本物の `ndf ask` の質問にする外の口。"""

    def __init__(self, folder: Path) -> None:
        super().__init__("本文\n")
        self.folder = folder

    def referee_stocktake(self, main: str, number: int, line: str, approved: bool) -> None:
        start_conditions.add_line(self.issues, number, leftover.PROGRESS_SECTION, line)
        if approved:
            stocktake_run.add_referee_approved(self.folder, number)

    def ask_stocktake(self, main: str, row: Any) -> None:
        stocktake_asks.keep_stocktake_question(main, row, self.issues.link(int(row["issue"])))


def _pending(entry: dict[str, Any], action: str) -> None:
    referee.hand_stocktake(entry, {"issue": 123, "action": action, "reason": "利用先が待つ", "depth": "diff"})


def _questions(main: Path) -> list[dict[str, Any]]:
    folder = places.resolve("ndf-ask", main)
    return [q for q in store.questions(folder, True) if q["source"] == stocktake_asks.SOURCE] if folder.is_dir() else []


def test_レフェリーが決めた前倒しは_Issue_に決めたことと理由の_1_行が残り_次の棚卸しへ渡り_人に問わない(main: Path, tmp_path: Path) -> None:
    world = World(tmp_path / "run")
    entry = _entry(world, main)
    _pending(entry, "前倒し")
    decided = {"issue": 123, "choice": "前倒し", "reason": "MVV の Value 5（速さ）"}
    errors = _judge(world, main, entry, stocktake=[decided])
    progress = leftover.progress_of(world.issues.bodies[123]) or ""
    assert errors == [] and progress.count(decisions.DECIDED) == 1
    assert "前倒しを反映する" in progress and "MVV の Value 5（速さ）" in progress
    assert stocktake_run.take_referee_approved(tmp_path / "run") == [123]
    assert stocktake_run.take_referee_approved(tmp_path / "run") == []  # 渡した番号は次から渡さない
    assert _questions(main) == [] and entry[shape.STOCKTAKE_PENDING] == []


def test_レフェリーが反映しないと決めたら_Issue_に_1_行だけ残し_次の棚卸しへ渡さない(main: Path, tmp_path: Path) -> None:
    world = World(tmp_path / "run")
    entry = _entry(world, main)
    _pending(entry, "後ろ倒し")
    _judge(world, main, entry, stocktake=[{"issue": 123, "choice": referee.SKIP, "reason": "指針「直近を膨らませない」"}])
    progress = leftover.progress_of(world.issues.bodies[123]) or ""
    assert f"→ {referee.SKIP}" in progress
    assert stocktake_run.take_referee_approved(tmp_path / "run") == [] and _questions(main) == []


def test_人に上がるのは_やらないと_レフェリーが決められなかったものだけで_承認した後に何が起きるかを書く(
    main: Path, tmp_path: Path
) -> None:
    world = World(tmp_path / "run")
    entry = _entry(world, main)
    _pending(entry, "後ろ倒し")
    _judge(world, main, entry)  # 回答に無い判断待ちは、次の判断まで待たせる
    assert _questions(main) == [] and len(entry[shape.STOCKTAKE_PENDING]) == 1
    _judge(world, main, entry, stocktake=[{"issue": 123, "choice": None, "reason": "業務の優先度が必要"}])
    (asked,) = _questions(main)
    approve = next(o for o in asked["options"] if o["label"] == stocktake_asks.APPROVE)
    assert "#123" in asked["question"] and "後ろ倒し" in asked["question"] and "次のマイルストーンへ移す" in approve["changes"]
    _pending(entry, "前倒し")
    _judge(world, main, entry, stocktake=[{"issue": 123, "choice": "やらない", "reason": "目的が無くなった"}])
    closing = next(q for q in _questions(main) if q["happens_next"] == stocktake_asks.AFTER["やらない"])
    assert any("次の棚卸しが Issue を閉じる" in o["changes"] for o in closing["options"])
    assert stocktake_run.take_referee_approved(tmp_path / "run") == []


def test_そのほかはレフェリーが決められなくても承認の行にならず_オーガナイザーへ上がる(main: Path, tmp_path: Path) -> None:
    world = World(tmp_path / "run")
    entry = _entry(world, main)
    _pending(entry, "そのほか")
    errors = _judge(world, main, entry, stocktake=[{"issue": 123, "choice": None, "reason": "仕組みの不具合を調べる要がある"}])
    assert errors == [] and _questions(main) == []
    (up,) = [e for e in entry[shape.ESCALATED] if e["kind"] == referee.STOCKTAKE_KIND]
    assert (up["issue"], up["reason"]) == (123, "仕組みの不具合を調べる要がある")
