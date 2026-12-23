"""`ndf run` の工程 prepare: 作業場所を作る前に、ディスクの空きと commit の hook に必要な道具を確かめる。"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from ndf.domains.run import flow, outcome

from .conftest import git
from .test_run import Fake, Hub, _merged_tree, drive


def _low_disk(monkeypatch: pytest.MonkeyPatch, free: int, after_prune: int) -> list[str]:
    """空きを `free` GiB、`uv cache prune` を打った後は `after_prune` GiB とし、打った記録を返す。下限は 10 GiB。

    古いバージョンと tmux のサーバーの片付けは、呼んだことを記録に `stale:<名前>` で残すだけにする（手元のキャッシュを消さない）。
    """
    from collections import namedtuple

    from ndf.core import disk_space
    from ndf.domains.run import room, stale

    usage, pruned = namedtuple("usage", "total used free"), []

    def disk_usage(path: Path) -> object:
        return usage(1000 * 2**30, 0, (after_prune if any(p.startswith("uv") for p in pruned) else free) * 2**30)

    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        pruned.append(" ".join(args))
        return subprocess.CompletedProcess(args, 0, "", "")

    real = room.prune_uv_cache
    monkeypatch.setattr(disk_space, "disk_usage", disk_usage)
    monkeypatch.setattr(disk_space, "configured_floor", lambda cwd: 10.0)
    monkeypatch.setattr(room, "which", lambda name: "/usr/bin/uv")
    monkeypatch.setattr(room, "prune_uv_cache", lambda main: real(main, run))
    monkeypatch.setattr(stale, "clean_old_versions", lambda: pruned.append("stale:versions") or [])
    monkeypatch.setattr(stale, "close_idle_servers", lambda main, folder: pruned.append("stale:tmux") or [])
    return pruned


def test_空きが下限を下回れば片付けてから_uv_のキャッシュを縮め_戻れば作業場所を作る(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    done, done_pull = _merged_tree(repo, "feat/a")
    git(repo, "fetch", "-q", "origin")
    outside = Fake(repo)
    outside.pull_reader = lambda: Hub({"feat/a": [done_pull]})  # type: ignore[method-assign]
    pruned = _low_disk(monkeypatch, 5, 50)
    data = drive(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert not done.exists()  # マージ済みの作業場所は片付けで消えた
    # 作業場所を作る前に、古いバージョンを消してから uv のキャッシュを縮める。空きが戻れば tmux の片付けまでは進まない
    assert pruned[0] == "stale:versions" and pruned[1:] and all(p == "uv cache prune" for p in pruned[1:])
    assert "disk" not in data


def test_空きを作っても足りなければ理由を記録と結果に出して止め_作業場所は作らない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outside = Fake(repo)
    outside.pull_reader = lambda: Hub({})  # type: ignore[method-assign]
    called = _low_disk(monkeypatch, 3, 4)
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "prepare")
    assert "下限 10.0 GiB を下回った" in data["reason"] and "空けた量: 1.0 GiB" in data["reason"]
    assert data["disk"]["freed_gib"] == 1.0 and data["disk"]["items"][0]["result"] == "low"
    assert len(data["disk"]["tried"]) == 4 and outside.calls == []
    assert called[0] == "stale:versions" and called[-1] == "stale:tmux"
    assert not (repo / ".worktrees/run/7").exists()

    item = outcome.job_item(flow.Job.open(7, repo / ".ndf/run", repo, outside))
    assert item["disk"]["freed_gib"] == 1.0


def test_commit_の_hook_に要る道具が無ければ_AI_を呼ぶ前に止め_入れてもう一度実行すれば通る(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = json.loads((repo / ".ndf/project.json").read_text())
    config["workflow"] = {"commit_tools": ["git", "ndf-test-leak-scan"]}
    (repo / ".ndf/project.json").write_text(json.dumps(config))
    outside = Fake(repo)
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "prepare")
    assert "ndf-test-leak-scan" in data["reason"] and "git," not in data["reason"]
    assert outside.calls == [] and not (repo / ".worktrees/run/7").exists()
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "ndf-test-leak-scan").write_text("#!/bin/sh\n")
    (tools / "ndf-test-leak-scan").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    assert drive(repo, outside)["status"] == "done"


def _drop_tree(repo: Path, swept: bool, number: int = 7) -> None:
    """作業場所のディレクトリが消えた。`swept` なら片付けのように worktree の登録とローカルの作業ブランチも消し、
    偽なら人がディレクトリだけを消したように、登録とブランチを残す。"""
    import shutil

    shutil.rmtree(repo / f".worktrees/run/{number}")
    if swept:
        git(repo, "worktree", "prune")
        git(repo, "branch", "-D", f"run/{number}")


def _stepped(data: dict) -> list[str]:
    return [row["step"] for row in data["times"]]


def test_止まった後に作業場所とブランチが消えても_流し直すと作り直して続きから進む(repo: Path) -> None:
    from ndf.domains.run.outside import Answer, Failed

    class StopsOnce(Fake):
        """1 回目のコードを書く工程で止まる AI。"""

        def __init__(self, main: Path):
            super().__init__(main)
            self.stops = 1

        def ask(self, prompt: str, worktree: Path, step: object, env: object = None) -> Answer:
            if self.stops:
                self.stops -= 1
                raise Failed("#700 のマージの後に始める")
            return super().ask(prompt, worktree, step, env)  # type: ignore[arg-type]

    outside = StopsOnce(repo)
    assert drive(repo, outside)["step"] == "build"
    _drop_tree(repo, swept=True)
    data = drive(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert _stepped(data)[:6] == [
        "review_criteria",
        "split",
        "prepare",
        "build",
        "prepare",
        "build",
    ]  # 止まった工程の前に作業場所をもう一度作った
    assert outside.heads and git(repo, "merge-base", "--is-ancestor", "origin/main", outside.heads[-1]) == ""


@pytest.mark.parametrize("swept", [True, False])
def test_push_済みの作業ブランチの_PR_が開いていれば_作業場所はそのブランチから作り直す(repo: Path, swept: bool) -> None:
    from ndf.domains.run.outside import Failed

    outside = Fake(repo)
    outside.merge_errors = [Failed("CI が終わらない")]
    first = drive(repo, outside)
    assert first["step"] == "merge"
    pushed = git(repo.parent / "origin.git", "rev-parse", "run/7").strip()
    _drop_tree(repo, swept)
    again = Fake(repo)  # 開いた PR の作業ブランチは、マージ済みの PR の先頭ではない
    data = drive(repo, again)
    assert data["status"] == "done", data.get("reason")
    assert again.heads == [pushed] and data["prior"] == pushed


def test_作業場所が残っていれば_流し直しても作り直さない(repo: Path) -> None:
    from ndf.domains.run.outside import Failed

    outside = Fake(repo)
    outside.merge_errors = [Failed("CI が終わらない")]
    first = drive(repo, outside)
    head = git(Path(first["worktree"]), "rev-parse", "HEAD").strip()
    again = Fake(repo)
    data = drive(repo, again)
    assert data["status"] == "done" and again.calls == ["merge", "close"]
    assert _stepped(data).count("prepare") == 1 and again.heads == [head]
