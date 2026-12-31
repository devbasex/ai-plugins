"""`ndf supervisor` の定期の空きの確認と、閉じた Issue の作業場所の片付けのリクエスト（#6751）。"""

from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.adapters.github import Pull
from ndf.core import places
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import observe, plan, referee, shape, tidy_world
from ndf.domains.queue import world as world_mod
from ndf.domains.run import record

from .test_queue_cli import _last, repo  # noqa: F401 （fixture）
from .test_queue_plan import MAIN, Fake, answer

LOW = "/repo/a/.worktrees の空き 3.0 GiB が下限 20.0 GiB を下回ったので、新しい Issue を始めない。"


def test_空きが下限を下回ると新しい_Issue_を始めず_状態に理由が出る(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1, 2])], concurrency=2)
    world.low_disk = LOW
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
    record.stop_dbos()

    assert [c for c in world.calls if c[0] == "launch"] == []  # キューに入っても始めない
    monkeypatch.setattr(queue_cli.record, "stop_dbos", lambda: None)
    assert queue_cli.main(["--status"]) == 0
    disk = [i for i in _last(capsys)["items"] if i["kind"] == "disk"]
    assert [(i["repo"], i["result"], i["reason"]) for i in disk] == [(str(repo), "disk_low", LOW)]


def test_読み直しのたびに空きを確かめ_戻れば理由を消す() -> None:
    world, entry = Fake([]), shape.new_entry()
    world.low_disk = LOW
    now = datetime.now(timezone.utc)
    assert observe.look_repo(world, MAIN, entry, [], now, True)["disk"] == LOW
    world.low_disk = None
    assert observe.look_repo(world, MAIN, {**entry, "disk": LOW}, [], now, True)["disk"] is None


def _kept(issue: int) -> dict[str, Any]:
    return {
        "kind": "branch", "name": f"run/{issue}", "result": "kept", "issue": issue, "worktrees": [f"/w/run/{issue}"],
        "reason": "worktree を外せなかったため残す（追跡しているファイルに未コミットの変更が 5 件ある（a））",
    }  # fmt: skip


def test_消せない閉じた_Issue_の作業場所はオーガナイザーへ確かめと削除をリクエストし_自動では消さない() -> None:
    world, entry = Fake([]), shape.new_entry()
    world.kept_trees = [_kept(9)]
    observe.observe_repo(world, MAIN, entry, None)
    [row] = entry[shape.ESCALATED]
    assert (row["issue"], row["kind"], row["what"]) == (9, referee.WORKTREE_KIND, "run/9")
    assert "未コミットの変更が 5 件" in row["reason"] and "git worktree remove --force" in row["reason"] and "/w/run/9" in row["reason"]

    entry[shape.FACTS] = [{"issue": 9, "title": "t", "closed": True, "blocked_by": []}]
    observe.drop_closed(entry)  # Issue が閉じていても、作業場所が残る間はリクエストを外さない
    assert [e["issue"] for e in entry[shape.ESCALATED]] == [9]

    world.kept_trees = None  # 片付けの間隔の中は前のリクエストのまま
    observe.observe_repo(world, MAIN, entry, None)
    assert [e["issue"] for e in entry[shape.ESCALATED]] == [9]
    world.kept_trees = []  # 担当のセッションが消したら、次の片付けでリクエストを外す
    observe.observe_repo(world, MAIN, entry, None)
    assert entry[shape.ESCALATED] == []


def test_片付けは空きが足りていても間隔ごとに働き_閉じたかは_Issue_の管理先で読む(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = world_mod.World(1)
    asked: list[list[int]] = []
    tracker = type(
        "T", (), {"issue_facts": lambda self, ns: asked.append(list(ns)) or [{"issue": 9, "closed": True}, {"issue": 10, "closed": False}]}
    )()
    monkeypatch.setattr(real, "_issues", lambda main: tracker)
    monkeypatch.setattr(real, "_hub", lambda main: None)
    swept: list[str] = []

    def fake_sweep(main_dir: Path, hub: Any, in_use: Any, cwd: Any, closed: Any) -> Any:
        swept.append("worktrees")
        assert closed([9, 10]) == {9}
        rec = tidy_world.sweep.merged.Record()
        rec.add("branch", "run/9", "kept", "残す", issue=9, worktrees=["/w"])
        return rec

    monkeypatch.setattr(tidy_world.sweep, "sweep", fake_sweep)
    monkeypatch.setattr(tidy_world.issue_containers, "sweep", lambda main_dir, closed: swept.append("containers") or [])
    clock = iter([1000.0, 1001.0, 1000.0 + 1800])
    monkeypatch.setattr(tidy_world.time, "monotonic", lambda: next(clock))

    assert [i["issue"] for i in real.tidy(str(repo)) or []] == [9]
    assert real.tidy(str(repo)) is None  # 間隔の中は片付けない
    assert real.tidy(str(repo)) is not None
    assert swept == ["worktrees", "containers"] * 2 and asked == [[9, 10]] * 2
    assert real.disk_low(str(repo)) is None  # テストの空きは十分（conftest）


@pytest.mark.parametrize(("closed", "requested"), [(False, []), (True, [7])])
def test_同じ名前のブランチの前の_PR_がマージ済みでも_閉じた_Issue_の作業場所だけ削除をリクエストする(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    closed: bool,
    requested: list[int],
) -> None:
    """直しかけの設計（未コミットの変更）の残る、開いている Issue の作業場所を「閉じた」と書いて消させない（#7857）。"""

    def git(cwd: Path, *args: str) -> str:
        ident = ("-c", "user.name=t", "-c", "user.email=t@example.com")
        return subprocess.run(["git", *ident, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout

    tree = repo / ".worktrees/run/7"
    git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    git(repo, "worktree", "add", "-q", "-b", "run/7", str(tree))
    (tree / "design.md").write_text("直しかけの設計", encoding="utf-8")
    git(tree, "add", "design.md")
    head = git(repo, "rev-parse", "run/7").strip()
    pull = Pull(1, "closed", True, head, "run/7", "main", "", "", "u", "MEMBER")
    hub = SimpleNamespace(pulls_by_head=lambda names: {b: [pull] if b == "run/7" else [] for b in names})
    real = world_mod.World(1)
    monkeypatch.setattr(real, "_hub", lambda main: hub)
    monkeypatch.setattr(real, "_issues", lambda main: SimpleNamespace(issue_facts=lambda ns: [{"issue": n, "closed": closed} for n in ns]))
    monkeypatch.setattr(tidy_world.issue_containers, "sweep", lambda main_dir, closed: [])
    entry = shape.new_entry()

    observe._tidy(real, str(repo), entry)

    assert [e["issue"] for e in entry[shape.ESCALATED]] == requested
    assert all("は閉じたが" in e["reason"] for e in entry[shape.ESCALATED])
    assert tree.exists()
