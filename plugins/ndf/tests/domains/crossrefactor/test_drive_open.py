"""drive の `_open`（状態ファイルを開き、完了の記録を再利用するか・確かめ直すか・空にするかを決める）の振る舞い。

- #2057: 完了の記録は先頭と引数が今と同じときだけ再利用する
- #4566: 手元の経路で確かめ直すときは完了の記録を残し、空にするときは片付けの記録（`KEEP_ON_RESET`）だけを引き継ぐ
- #4634: `--base` の表記だけが違えば同じベースとみなし、ブランチの取得は 1 回の `_open` で多くとも 1 回
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

import pytest

from ndf.adapters import git
from ndf.domains.crossrefactor import drive, store, target

from ._drive_world import BRANCH, FakeAgents, FakeHub, Watched, World, base_acts, commit_in, fake_ci, make_world, ports, sh
from .test_drive_local import PROJECT, SuiteRuns, _local
from .test_drive_local import _ports as _local_ports


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


@pytest.fixture
def local_world(world: World) -> World:
    commit_in(world.main, {".ndf/project.json": json.dumps(PROJECT), "check.sh": "true\n"}, "テストの設定")
    sh(world.main, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    return world


def _state(world: World) -> dict[str, Any]:
    return store.load(store.path_of(world.root()))


def _finish(world: World, **over: Any):
    got = drive.drive(world.config(**over), ports(FakeAgents(base_acts()), FakeHub("clean"), ci=fake_ci(Watched(None))))
    assert got.kind == "ok", got.detail
    assert "done" in _state(world)
    return got


def _opened_state(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """`_open` の後の工程（`_steps`）を止め、そこへ渡った状態の写しを返す箱を作る。"""
    seen: dict[str, Any] = {}

    def stop(run: Any) -> None:
        seen.update(copy.deepcopy(run.state))
        raise KeyboardInterrupt

    monkeypatch.setattr(drive, "_steps", stop)
    return seen


def _remote_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """打った `git fetch`・`git ls-remote` を順に積む。"""
    seen: list[str] = []
    held = git.Git.attempt

    def counted(self: git.Git, *args: str) -> git.Completed:
        if args and args[0] in ("fetch", "ls-remote"):
            seen.append(args[0])
        return held(self, *args)

    monkeypatch.setattr(git.Git, "attempt", counted)
    return seen


def _advance(world: World) -> str:
    """PR のブランチの先頭へ、中身の同じコミットを 1 つ足して push する（完了の記録の先頭と違えるため）。"""
    sh(world.main, "fetch", "-q", "origin")
    tip = sh(world.main, "rev-parse", f"origin/{BRANCH}")
    new = sh(world.main, "commit-tree", f"{tip}^{{tree}}", "-p", tip, "-m", "他者の変更")
    sh(world.main, "push", "-q", "origin", f"{new}:refs/heads/{BRANCH}")
    return new


# --- 完了の記録を再利用する ---


def test_a_finished_run_with_a_local_base_name_is_reused_with_the_remote_spelling(world, monkeypatch) -> None:
    first = _finish(world, base="main")
    calls = _remote_calls(monkeypatch)
    monkeypatch.setattr(target, "fetch_both", lambda *a: pytest.fail("取得し直した"))
    again, hub = FakeAgents(base_acts()), FakeHub("clean")
    got = drive.drive(world.config(base="origin/main"), ports(again, hub, ci=fake_ci(Watched(None))))
    assert got.as_json() == first.as_json()
    assert again.seen == []
    assert calls == ["fetch"] and hub.reads == 0


# --- 完了の記録を捨てて空から始める ---


def test_a_finished_run_on_a_moved_head_starts_over_keeping_only_the_cleanup_records(local_world, tmp_path, monkeypatch, capsys) -> None:
    world = local_world
    done = drive.drive(_local(world, tmp_path), _local_ports(FakeAgents(base_acts()), SuiteRuns()))
    assert done.kind == "ok", done.detail
    before = _state(world)
    assert before["gate_logs"]
    # git の作業場所でないディレクトリは取り除かずに残す（残した記録は空にしても引き継ぐ）
    stray = tmp_path / "stray"
    stray.mkdir()
    store.save(store.path_of(world.root()), {**before, "verify_trees": [str(stray)]})
    _advance(world)
    opened = _opened_state(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        drive.drive(_local(world, tmp_path), _local_ports(FakeAgents({}), SuiteRuns()))
    assert set(opened) <= set(drive.KEEP_ON_RESET)
    assert opened["gate_logs"] == before["gate_logs"]
    assert opened["verify_trees"] == [str(stray)]
    assert "検証用の作業場所を残した" in capsys.readouterr().err


def test_a_finished_run_with_different_args_starts_over(world, monkeypatch) -> None:
    _finish(world)
    opened = _opened_state(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        drive.drive(world.config(scope=("src", "docs")), ports(FakeAgents({}), FakeHub("clean"), ci=fake_ci(Watched(None))))
    assert "done" not in opened and "items" not in opened and "args" not in opened


def test_a_finished_run_with_a_local_base_name_on_a_moved_head_fetches_only_once(world, monkeypatch) -> None:
    _finish(world, base="main")
    head = _advance(world)
    calls = _remote_calls(monkeypatch)
    monkeypatch.setattr(target, "fetch_both", lambda *a: pytest.fail("取得し直した"))
    opened = _opened_state(monkeypatch)
    hub = FakeHub("clean")
    seen: dict[str, Any] = {}
    prepare = drive.workspace.prepare

    def prepared(repo, pr, pr_head, runtimes):
        seen["head"] = pr_head
        return prepare(repo, pr, pr_head, runtimes)

    monkeypatch.setattr(drive.workspace, "prepare", prepared)
    with pytest.raises(KeyboardInterrupt):
        drive.drive(world.config(base="origin/main"), ports(FakeAgents({}), hub, ci=fake_ci(Watched(None))))
    assert calls == ["fetch"] and hub.reads == 0
    assert seen["head"] == head
    assert "done" not in opened and "items" not in opened


# --- 完了の記録を残して送った SHA を確かめ直す（手元の経路） ---


def test_a_finished_local_run_with_a_changed_path_keeps_the_record_to_reverify(local_world, tmp_path, monkeypatch) -> None:
    world = local_world
    done = drive.drive(_local(world, tmp_path), _local_ports(FakeAgents(base_acts()), SuiteRuns()))
    assert done.kind == "ok", done.detail
    before = _state(world)
    monkeypatch.setenv("PATH", os.environ["PATH"] + ":/nowhere")
    opened = _opened_state(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        drive.drive(_local(world, tmp_path), _local_ports(FakeAgents({}), SuiteRuns()))
    assert opened["done"] == before["done"]
    assert opened["items"] == before["items"] and opened["args"] == before["args"]


# --- 未完了の状態を続ける ---


def test_a_resumed_run_with_the_other_base_spelling_records_the_current_spelling(world, monkeypatch) -> None:
    stopped = drive.drive(world.config(base="main"), ports(FakeAgents(base_acts()), FakeHub("clean"), ci=fake_ci(Watched("ci_failed"))))
    assert stopped.kind == "ci_failed", stopped.detail
    items = _state(world)["items"]
    opened = _opened_state(monkeypatch)
    cfg = world.config(base="origin/main")
    with pytest.raises(KeyboardInterrupt):
        drive.drive(cfg, ports(FakeAgents({}), FakeHub("clean"), ci=fake_ci(Watched(None))))
    assert (opened["base"], opened["args"]) == ("origin/main", cfg.args())
    assert opened["items"] == items
