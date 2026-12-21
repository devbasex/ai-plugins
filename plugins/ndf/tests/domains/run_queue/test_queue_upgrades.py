"""`ndf supervisor` が、NDF の新しいバージョンに合わせていない設定の残るリポジトリに、対応の Issue を 1 件だけ作る（#6855）。
残る項目は一時のリポジトリのコミットから選び、起票は偽物の外の口（`World`）で見る。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.core import upgrades
from ndf.domains.queue import plan, shape, upgrade_issue, upgrade_look
from ndf.domains.queue.scope import INSIDE

from .test_queue_filed import _labeled
from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む


def _commit(repo: Path, files: dict[str, Any]) -> None:
    for name, data in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(json.dumps(data), encoding="utf-8")
    git_sandbox.sh(repo, "add", "-A")
    git_sandbox.sh(repo, "commit", "-qm", "変更", identity=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """記録が無く、フェーズだけを決めてあるリポジトリ。"""
    place = tmp_path / "repo"
    place.mkdir()
    git_sandbox.sh(place, "init", "-q", "-b", "main")
    _commit(place, {".ndf/project.json": {"version": 1, "phase": "initial"}})
    return place


def _left(repo: Path) -> list[upgrades.Item]:
    return upgrade_look.left_at(repo, git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True))


def _record_all(repo: Path) -> None:
    rows = {i.id: {"state": "declined", "reason": "使わない", "ndf_version": None} for i in _left(repo)}
    _commit(repo, {".ndf/upgrades.json": {"version": 1, "items": rows}})


class Upgrading(Fake):
    """一時のリポジトリの残る項目を見る外の口。起票した Issue の題と本文を持つ。"""

    def __init__(self, repo: Path, answers: Optional[list[dict[str, Any]]] = None) -> None:
        super().__init__(answers or [answer()])
        self.repo, self.filed = repo, list[tuple[str, str]]()

    def upgrades_left(self, main: str) -> list[upgrades.Item]:
        return _left(self.repo)

    def titled_open(self, main: str, head: str) -> Optional[int]:
        return 900 if any(t.startswith(head) for t, _ in self.filed) and 900 not in self.closed else None

    def umbrella(self, main: str, title: str, body: str) -> int:
        self.filed.append((title, body))
        return super().umbrella(main, title, body)


def _observe(world: Upgrading, entry: dict[str, Any]) -> list[str]:
    """間隔がたった後の 1 回の見回り。"""
    if entry[upgrade_issue.UPGRADES] is not None:
        entry[upgrade_issue.UPGRADES]["at"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    return upgrade_issue.observe_upgrades(world, MAIN, entry)  # type: ignore[arg-type]


def test_残る項目をまとめた_Issue_を_1_件だけ作り_記録せずに閉じても繰り返さない(repo: Path) -> None:
    world, entry = Upgrading(repo), shape.new_entry()
    assert len(_observe(world, entry)) == 1
    title, body = world.filed[0]
    assert title.startswith(upgrade_issue.TITLE_HEAD)
    assert "| `branch-strategy` |" in body and "| `phase` |" not in body  # 決めてあるものは載せない
    assert "| `split-docs` |" not in body  # 切り替えの Issue は doc_split だけが作る
    assert _observe(world, entry) == [] and "#900" in entry[upgrade_issue.UPGRADES]["said"]
    world.closed.add(900)
    assert _observe(world, entry) == [] and len(world.filed) == 1


def test_別のマシンが作った対応の_Issue_が開いていれば作らない(repo: Path) -> None:
    world, entry = Upgrading(repo), shape.new_entry()
    world.filed.append((f"{upgrade_issue.TITLE_HEAD}（12.4.40）", ""))
    assert _observe(world, entry) == [] and len(world.filed) == 1


def test_記録がマージされれば残る項目は無い(repo: Path) -> None:
    _record_all(repo)
    world, entry = Upgrading(repo), shape.new_entry()
    assert _observe(world, entry) == [] and world.filed == []


def test_記録が壊れていれば作らずに理由を残す(repo: Path) -> None:
    _commit(repo, {".ndf/upgrades.json": {"version": 99}})
    world, entry = Upgrading(repo), shape.new_entry()
    assert _observe(world, entry) == [] and world.filed == []
    assert "upgrades.json" in entry[upgrade_issue.UPGRADES]["said"]


def test_計画の周で作った_Issue_は流してよい範囲に入る(repo: Path, tmp_path: Path) -> None:
    world = Upgrading(repo, [answer(queue=[900]), answer()])
    labels = _labeled(world)
    entry = plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]
    assert labels == {900: {"nd-factory-needs"}} and 900 in entry[INSIDE]
