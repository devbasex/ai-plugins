"""マージ済みの設計を開き直したときの作り直し（#4520 の決定 8）: 記録・作業場所・今の作業場所へのマージ・片付け。

git は一時リポジトリ（bare のリモートを持つ）で実際に動かし、ステートマシンの DB も本物にする。作業（プラン）と
GitHub は偽物にする。`ndf worktree` は同じプロセスで打ち、子のプロセスを起動しない。
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import merge_hub
import pytest
from result_json import last_result

from ndf.adapters.git import Git, picked_marker
from ndf.domains.worktree import cli as worktree_cli
from ndf.progress import command, model, redo, redo_decide, run, stage_inputs
from ndf.progress.gate import finishing

# 設計承認ゲートが工程「設計」にある並びで確かめる（#3702 で承認ゲートはドキュメントレビューの終わりへ移った）
pytestmark = pytest.mark.usefixtures("design_gate_in_the_design_stage")

ISSUE = 4520
DESIGN = "設計"
DETAIL = "詳細設計"
DESIGN_PR = 7
SPRINT = "sprint/s1"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lanes = _load("lanes")


# --- 判断（ファイルも git も読まない） --------------------------------------------------------


def test_a_redo_is_needed_only_for_a_merged_pr_without_a_record():
    assert redo_decide.redo_needed(None, True)
    assert not redo_decide.redo_needed(None, False)
    assert not redo_decide.redo_needed({"needed": False}, True)
    assert not redo_decide.redo_needed({"needed": True}, True)


def test_the_branch_name_carries_the_issue_the_machine_and_the_generation():
    name = redo_decide.branch_name(ISSUE, "m-1", 2)
    assert name.startswith(f"design/{ISSUE}-redo-") and name.endswith("-2")
    assert len(name.split("-")[-2]) == 8 and name != redo_decide.branch_name(ISSUE, "m-2", 2)


def test_only_commits_after_the_last_merged_head_are_moved():
    assert redo_decide.commits_to_move(["a", "b", "c"], ["a"], []) == ["b", "c"]
    assert redo_decide.commits_to_move(["a", "b", "c"], ["b", "a"], []) == ["c"]


def test_without_a_merged_pr_every_own_commit_is_moved():
    assert redo_decide.commits_to_move(["a", "b"], [], []) == ["a", "b"]
    assert redo_decide.commits_to_move(["a", "b"], ["z"], []) == ["a", "b"]


def test_applied_commits_are_skipped():
    assert redo_decide.commits_to_move(["a", "b", "c"], [], ["b"]) == ["a", "c"]


# --- 一時リポジトリ ---------------------------------------------------------------------------


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    assert done.returncode == 0, f"git {' '.join(args)}: {done.stderr}"
    return done.stdout.strip()


def _commit(cwd: Path, name: str, text: str, message: str) -> str:
    (cwd / name).write_text(text, encoding="utf-8")
    _git(cwd, "add", name)
    _git(cwd, "commit", "-q", "-m", message)
    return _git(cwd, "rev-parse", "HEAD")


@pytest.fixture
def world(repo, tmp_path, monkeypatch):
    """bare のリモートを持つメインディレクトリと、スプリントの作業場所（設計の 1 コミット）。"""
    for key, value in (("NAME", "t"), ("EMAIL", "t@example.invalid")):
        monkeypatch.setenv(f"GIT_AUTHOR_{key}", value)
        monkeypatch.setenv(f"GIT_COMMITTER_{key}", value)
    monkeypatch.delenv("NDF_ORGANIZER_DIR", raising=False)
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(repo, "checkout", "-q", "-b", "main")
    (repo / ".ndf").mkdir()
    real = json.loads((Path(__file__).parents[4] / ".ndf/project.json").read_text(encoding="utf-8"))["branch_strategy"]
    (repo / ".ndf/project.json").write_text(json.dumps({"version": 1, "branch_strategy": real}), encoding="utf-8")
    (repo / ".gitignore").write_text(".worktrees/\n", encoding="utf-8")
    _git(repo, "add", ".gitignore", ".ndf/project.json")
    _git(repo, "commit", "-q", "-m", "init")
    _commit(repo, "design.md", "初版\n", "design base")
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "main")
    sprint = repo / ".worktrees" / SPRINT
    _git(repo, "worktree", "add", "-q", "-b", SPRINT, str(sprint), "main")
    design_head = _commit(sprint, "design.md", "初版\n設計 1\n", "設計")
    return SimpleNamespace(main=repo, origin=origin, sprint=sprint, design_head=design_head)


def _squash_into_main(world, branch: str, message: str = "squash") -> None:
    """`branch` を main へ squash でマージしてリモートへ出す（メインディレクトリの HEAD は変えない）。"""
    other = world.main.parent / f"merge-{len(list(world.main.parent.glob('merge-*')))}"
    _git(world.main.parent, "clone", "-q", str(world.origin), str(other))
    _git(other, "fetch", "-q", str(world.main), branch)
    _git(other, "merge", "--squash", "-q", "FETCH_HEAD")
    _git(other, "commit", "-q", "-m", message)
    _git(other, "push", "-q", "origin", "main")


def _push_main(world, name: str, text: str) -> None:
    other = world.main.parent / f"merge-{len(list(world.main.parent.glob('merge-*')))}"
    _git(world.main.parent, "clone", "-q", str(world.origin), str(other))
    _commit(other, name, text, f"main: {name}")
    _git(other, "push", "-q", "origin", "main")


@pytest.fixture
def env(world, st, monkeypatch):
    """作業と GitHub の偽物の `Env`。`ndf worktree` は同じプロセスで打つ。"""
    values = lanes.values(world.sprint, SPRINT)
    calls: list[SimpleNamespace] = []
    script: dict[str, list] = {}
    hub = merge_hub.MergeHub()
    hub.pulls_of[DESIGN_PR] = merge_hub.pull(DESIGN_PR, head=world.design_head, merged=True)
    commands: list[list[str]] = []

    def ndf(words: list[str], cwd: Path):
        commands.append(words)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            worktree_cli.main(words[2:])
        return last_result(out.getvalue())

    monkeypatch.setattr(redo, "run_ndf", ndf)

    def invoker(r, cwd, work_dir, answer):
        calls.append(SimpleNamespace(step=r.step, inputs=dict(r.inputs), work_dir=work_dir))
        queued = script.get(r.step)
        return queued.pop(0)(r, work_dir) if queued else lanes.ok_result(r, values)

    e = run.Env(
        facts=lambda words, ctx, cwd: {w: True for w in words},
        launch=lambda st_, tid, cwd: None,
        invoker=invoker,
        prepare=lambda r, work_dir, cwd: None,
        records=lambda cwd: lambda _kind: lanes._NoRecords(),
        sleep=lambda s: None,
        pull_of=lambda number: hub.pulls_of.get(number),
        pulls_of_head=lambda branch: hub.pulls_by_head([branch])[branch],
    )
    monkeypatch.setattr(finishing, "shared_hub", lambda cwd: lambda: hub)
    monkeypatch.setattr(finishing, "tracker_records", lambda cwd: lambda _kind: lanes._NoRecords())
    return SimpleNamespace(env=e, values=values, calls=calls, script=script, hub=hub, commands=commands)


def _new(capsys) -> str:
    code = command.main(["new", "s1", "--mode", "standard", "--issues", str(ISSUE)])
    out = last_result(capsys.readouterr().out)
    assert code == 0, out
    return out["metrics"]["machine_id"]


def _finish(capsys, world, tid: str, stage: str, outputs: dict) -> dict:
    path = world.main.parent / "outputs.json"
    path.write_text(json.dumps({"steps": [], "summary": f"{stage} を手で行った", "outputs": outputs}))
    finishing.main(["finish", tid, stage, "--output", str(path), "--reason", "手で"])
    return last_result(capsys.readouterr().out)


def _before_design(capsys, world) -> str:
    """設計より前の工程を手で終えたステートマシン。"""
    tid = _new(capsys)
    # 要求と受け入れ条件の工程は要求仕様書のパスを出す（#4735）
    docs = {"requirements_docs": lanes.written_docs(world.main, [ISSUE])}
    assert _finish(capsys, world, tid, "要求と受け入れ条件", docs)["status"] == "ok"
    assert _finish(capsys, world, tid, "作業場所の用意", {"worktree": str(world.sprint), "branch": SPRINT})["status"] == "ok"
    return tid


def _approve_design(world, st, env, tid: str) -> None:
    out = lanes.turn(st, tid, world.main, env.env)
    assert out["status"] == "gate" and out["metrics"]["stage"] == DESIGN, out
    lanes.answer(st, tid, DESIGN, "approved", "承認する")


def _retry(capsys, tid: str, stage: str = DESIGN, later: str = "reopen") -> None:
    finishing.main(["retry", tid, stage, "--reason", "変更を求められた", "--later", later])
    assert last_result(capsys.readouterr().out)["status"] == "ok"


def _designed_then_reopened(capsys, world, st, env) -> str:
    """設計の工程（設計 PR 7）を終えてから、開き直したステートマシン。"""
    tid = _before_design(capsys, world)
    _approve_design(world, st, env, tid)
    out = lanes.turn(st, tid, world.main, env.env)
    assert out["status"] == "gate" and out["metrics"]["stage"] == "デプロイ", out
    _retry(capsys, tid)
    env.calls.clear()
    return tid


def _record(st, tid: str):
    v = run.read(st, tid)
    return redo_decide.current(v.events, redo_decide.design_names(v.snap), v.rev)


def _design_commit(env, text: str, name: str = "design.md"):
    """偽の設計の作業: 渡された作業場所に 1 コミット足す。"""

    def work(r, work_dir):
        _commit(Path(r.inputs["worktree"]), name, text, "作り直した設計")
        return lanes.ok_result(r, env.values)

    return work


def _merge_step(world, env, number: int):
    """偽のマージの作業: 作業場所のブランチを main へ squash し、GitHub の偽物にマージ済みの PR を置く。"""

    def work(r, work_dir):
        made = Path(r.inputs["worktree"])
        branch = _git(made, "rev-parse", "--abbrev-ref", "HEAD")
        head = _git(made, "rev-parse", "HEAD")
        _squash_into_main(world, branch)
        env.hub.pulls_of[number] = merge_hub.pull(number, head=head, ref=branch, merged=True)
        return lanes.ok_result(r, env.values)

    return work


# --- 記録と作業場所 ----------------------------------------------------------------------------


def test_a_merged_design_is_redone_in_a_new_worktree_from_the_current_base(world, st, env, capsys):
    tid = _designed_then_reopened(capsys, world, st, env)
    _push_main(world, "other.md", "ほかの変更\n")

    out = lanes.turn(st, tid, world.main, env.env)

    assert out["status"] == "gate" and out["metrics"]["stage"] == DESIGN, out
    rec = _record(st, tid)
    assert rec["needed"] and rec["created"] and rec["design_pr"] == DESIGN_PR and rec["design_head"] == world.design_head
    assert rec["worktree"] == str(world.sprint) and rec["branch"] == SPRINT and rec["base"] == "main"
    made = Path(rec["workspace"]["path"])
    assert (made / "other.md").exists() and rec["workspace"]["branch"].startswith(f"design/{ISSUE}-redo-")
    design = [c for c in env.calls if c.step == "design"]
    assert design and design[0].inputs["worktree"] == str(made)
    # `ndf records mvv gate --machine` が組む入力も同じ
    assert stage_inputs.stage_inputs_of(world.main, tid, "design-mvv")["worktree"] == str(made)
    # 実装の作業場所は変えない
    assert _git(world.sprint, "rev-parse", "HEAD") == world.design_head


def test_an_unmerged_design_pr_is_recorded_as_not_needed_and_not_read_again(world, st, env, capsys):
    env.hub.pulls_of[DESIGN_PR] = merge_hub.pull(DESIGN_PR, head=world.design_head, merged=False)
    tid = _designed_then_reopened(capsys, world, st, env)
    read: list[int] = []
    env.env = replace(env.env, pull_of=lambda n: read.append(n) or env.hub.pulls_of.get(n))

    lanes.turn(st, tid, world.main, env.env)

    assert _record(st, tid) == {**_record(st, tid), "needed": False}
    assert env.commands == [] and [c.inputs["worktree"] for c in env.calls if c.step == "design"] == [str(world.sprint)]
    env.hub.pulls_of[DESIGN_PR] = merge_hub.pull(DESIGN_PR, head=world.design_head, merged=True)
    lanes.answer(st, tid, DESIGN, "approved", "承認する")
    lanes.turn(st, tid, world.main, env.env)
    assert read == [DESIGN_PR] and env.commands == []


def test_a_branch_of_the_same_name_is_not_taken_over(world, st, env, capsys):
    tid = _designed_then_reopened(capsys, world, st, env)
    name = redo_decide.branch_name(ISSUE, tid, 1)
    _git(world.main, "branch", name, "main")

    out = lanes.turn(st, tid, world.main, env.env)

    assert out["status"] == "stopped" and out["cause"]["kind"] == "precondition", out
    assert name in out["cause"]["detail"] and env.calls == [] and env.commands == []


def test_a_planned_workspace_that_already_exists_is_not_taken_over_after_an_interruption(world, st, env, capsys, monkeypatch):
    tid = _designed_then_reopened(capsys, world, st, env)
    real = redo.run_ndf

    def interrupted(words, cwd):
        real(words, cwd)
        raise KeyboardInterrupt

    monkeypatch.setattr(redo, "run_ndf", interrupted)
    with pytest.raises(KeyboardInterrupt):
        lanes.turn(st, tid, world.main, env.env)
    assert not _record(st, tid)["created"]
    monkeypatch.setattr(redo, "run_ndf", real)

    out = lanes.turn(st, tid, world.main, env.env)

    assert out["status"] == "stopped" and out["cause"]["kind"] == "precondition", out
    assert Path(_record(st, tid)["workspace"]["path"]).exists() and env.calls == []


def test_finishing_the_reopened_design_by_hand_records_the_redo_without_a_workspace(world, st, env, capsys, monkeypatch):
    monkeypatch.setattr(finishing, "judge_invoker", lambda r, cwd, work_dir, answer=None: lanes.ok_result(r, env.values))
    tid = _designed_then_reopened(capsys, world, st, env)
    env.hub.pulls_of[9] = merge_hub.pull(9, head=merge_hub.OTHER)

    assert _finish(capsys, world, tid, DESIGN, {"design_pr": 9})["status"] == "ok"

    rec = _record(st, tid)
    assert rec["needed"] and rec["design_pr"] == DESIGN_PR and not rec["created"] and rec["workspace"] is None
    assert env.commands == []


# --- 今の作業場所へのマージと片付け --------------------------------------------------------------------------


def _redone(world, st, env, capsys) -> tuple[str, dict]:
    """開き直した設計を作り直し用の作業場所で流し、承認したステートマシン（次の `next` がマージする）。"""
    tid = _designed_then_reopened(capsys, world, st, env)
    env.script["design"] = [_design_commit(env, "初版\n設計 2\n")]
    env.script["design-merge"] = [_merge_step(world, env, 9)]
    _approve_design(world, st, env, tid)
    return tid, _record(st, tid)


def test_the_base_is_taken_into_the_sprint_worktree_and_the_workspace_is_removed(world, st, env, capsys):
    _commit(world.sprint, "impl.py", "x = 1\n", "実装")
    tid, rec = _redone(world, st, env, capsys)
    made, branch = Path(rec["workspace"]["path"]), rec["workspace"]["branch"]

    out = lanes.turn(st, tid, world.main, env.env)

    after = _record(st, tid)
    assert after["done"] and after["merged"] and after["merged"][0]["pr"] == 9, (out, after)
    assert (world.sprint / "design.md").read_text(encoding="utf-8") == "初版\n設計 2\n"
    assert (world.sprint / "impl.py").exists()
    assert not made.exists()
    # squash のマージではブランチが残り、消すコマンドを知らせる（`-D` は打たない）
    assert _git(world.main, "branch", "--list", branch) and any(branch in w for w in after["left"])
    assert any(branch in w for w in out.get("warnings", [])), out


def test_unmerged_commits_are_cherry_picked_into_the_sprint_worktree(world, st, env, capsys):
    tid, rec = _redone(world, st, env, capsys)
    made = Path(rec["workspace"]["path"])
    # 設計 PR のマージの後に流す詳細設計のコミットは、どの PR にもマージされない
    env.script["design-detail"] = [_design_commit(env, "詳細\n", "detail.md")]

    lanes.turn(st, tid, world.main, env.env)

    extra = _record(st, tid)["take_in"]["commits"][-1]
    assert (world.sprint / "detail.md").read_text(encoding="utf-8") == "詳細\n"
    assert picked_marker(extra) in _git(world.sprint, "log", "--format=%B")
    assert _record(st, tid)["done"] and not made.exists()


def _stopped_take_in(world, st, env, capsys) -> tuple[str, dict]:
    """今の作業場所と作り直した設計が同じファイルを別に変えたため、cherry-pick の衝突で止まる状態。"""
    tid, rec = _redone(world, st, env, capsys)
    env.script["design-detail"] = [_design_commit(env, "作り直し\n", "notes.md")]
    _commit(world.sprint, "notes.md", "実装の側\n", "実装のメモ")
    out = lanes.turn(st, tid, world.main, env.env)
    return tid, out


def test_a_conflict_that_cannot_be_resolved_stops_and_leaves_the_worktree_clean(world, st, env, capsys):
    tid, _ = _stopped_take_in(world, st, env, capsys)

    out = lanes.turn(st, tid, world.main, env.env)

    assert out["status"] == "stopped" and out["cause"]["kind"] == "precondition", out
    failed = _record(st, tid)["take_in"]["commits"][-1]
    # 失敗した cherry-pick のコミットだけを案内する（ベースのマージは済んでいるので打ち直させない）
    assert "notes.md" in out["cause"]["detail"] and f"git cherry-pick -x {failed}" in out["cause"]["detail"]
    assert "git merge" not in out["cause"]["detail"]
    assert _git(world.sprint, "status", "--porcelain") == "" and not _record(st, tid)["done"]


def test_an_interrupted_take_in_resumes_with_the_recorded_commits(world, st, env, capsys):
    tid, _ = _stopped_take_in(world, st, env, capsys)
    planned = _record(st, tid)["take_in"]
    _push_main(world, "later.md", "後から\n")
    # 利用者が衝突を解いて `--continue` した後は、適用済みを飛ばす
    done = subprocess.run(["git", "cherry-pick", "-x", planned["commits"][-1]], cwd=world.sprint, capture_output=True, check=False)
    assert done.returncode != 0
    (world.sprint / "notes.md").write_text("解いた\n", encoding="utf-8")
    _git(world.sprint, "add", "notes.md")
    _git(world.sprint, "-c", "core.editor=true", "cherry-pick", "--continue")
    head = _git(world.sprint, "rev-parse", "HEAD")

    lanes.turn(st, tid, world.main, env.env)

    assert _record(st, tid)["done"] and _git(world.sprint, "rev-parse", "HEAD") == head
    assert not (world.sprint / "later.md").exists()


def test_a_merge_conflict_takes_the_base_when_the_branch_still_has_the_reopened_design(world, st, env, capsys):
    tid = _before_design(capsys, world)
    # 前の設計 PR を squash でマージする（スプリントのブランチと main は履歴を分け合わない）
    _squash_into_main(world, SPRINT, "設計 PR 7")
    _approve_design(world, st, env, tid)
    lanes.turn(st, tid, world.main, env.env)
    _retry(capsys, tid)
    env.script["design"] = [_design_commit(env, "初版\n設計 2\n")]
    env.script["design-merge"] = [_merge_step(world, env, 9)]
    _approve_design(world, st, env, tid)

    out = lanes.turn(st, tid, world.main, env.env)

    assert _record(st, tid)["done"], out
    assert (world.sprint / "design.md").read_text(encoding="utf-8") == "初版\n設計 2\n"


def test_the_sprint_worktree_on_another_branch_is_not_merged_into(world, st, env, capsys):
    tid, _ = _redone(world, st, env, capsys)
    _git(world.sprint, "checkout", "-q", "-b", "other")

    out = lanes.turn(st, tid, world.main, env.env)

    assert out["status"] == "stopped" and SPRINT in out["cause"]["detail"], out
    assert _git(world.sprint, "rev-parse", "HEAD") == world.design_head and not _record(st, tid)["done"]


def test_nothing_is_removed_while_a_commit_is_not_taken_in(world, st, env, capsys):
    tid, rec = _redone(world, st, env, capsys)
    _commit(Path(rec["workspace"]["path"]), "detail.md", "詳細\n", "詳細設計")

    got = redo.run_ndf(["ndf", "worktree", "--cwd", str(world.main), "remove", "--machine", tid, "--redo", str(rec["redo"])], world.main)

    assert got["status"] == "stopped" and Path(rec["workspace"]["path"]).exists(), got
    assert _git(world.main, "branch", "--list", rec["workspace"]["branch"])


def test_a_workspace_ndf_did_not_create_is_never_removed(world, st, env, capsys):
    tid, rec = _redone(world, st, env, capsys)
    v = run.read(st, tid)
    forged = {**rec, "created": False}
    run._write(st, tid, model.EventDraft(redo_decide.REDO_EVENT, "workflow", None, payload=forged, rev=v.rev))

    got = redo.run_ndf(["ndf", "worktree", "--cwd", str(world.main), "remove", "--machine", tid, "--redo", str(rec["redo"])], world.main)

    assert got["status"] == "stopped" and Path(rec["workspace"]["path"]).exists(), got


def test_a_machine_without_a_redo_keeps_the_context_worktree(world, st, env, capsys):
    tid = _before_design(capsys, world)

    _approve_design(world, st, env, tid)

    assert _record(st, tid) is None and env.commands == []
    assert [c.inputs["worktree"] for c in env.calls if c.step == "design"] == [str(world.sprint)]


def _remove(world, tid: str, rec: dict) -> dict:
    words = ["ndf", "worktree", "--cwd", str(world.main), "remove", "--machine", tid, "--redo", str(rec["redo"])]
    return redo.run_ndf(words, world.main)


def test_a_branch_left_without_its_worktree_is_not_removed(world, st, env, capsys):
    tid, rec = _redone(world, st, env, capsys)
    lanes.turn(st, tid, world.main, env.env)
    assert not Path(rec["workspace"]["path"]).exists()

    got = _remove(world, tid, rec)

    # squash のマージで残ったブランチは、利用者が作り直したものと見分けられないので、打ち直しでも消さない
    assert got["status"] == "stopped" and rec["workspace"]["branch"] in got["cause"]["detail"], got
    assert _git(world.main, "branch", "--list", rec["workspace"]["branch"])


def test_nothing_is_removed_when_the_sprint_worktree_moved_to_another_branch(world, st, env, capsys, monkeypatch):
    tid, rec = _redone(world, st, env, capsys)
    monkeypatch.setattr(redo, "discard_workspace", lambda *a: [])
    lanes.turn(st, tid, world.main, env.env)
    assert _record(st, tid)["done"]
    _git(world.sprint, "checkout", "-q", "-b", "other")

    got = _remove(world, tid, rec)

    assert got["status"] == "stopped" and SPRINT in got["cause"]["detail"], got
    assert Path(rec["workspace"]["path"]).exists()


def test_a_mode_change_since_the_reopened_design_is_left_for_a_person(tmp_path, monkeypatch):
    for key, value in (("NAME", "t"), ("EMAIL", "t@example.invalid")):
        monkeypatch.setenv(f"GIT_AUTHOR_{key}", value)
        monkeypatch.setenv(f"GIT_COMMITTER_{key}", value)
    r = tmp_path / "r"
    _git(tmp_path, "init", "-q", "-b", "main", str(r))
    _commit(r, "run.sh", "echo\n", "init")
    _git(r, "checkout", "-q", "-b", "base")
    _git(r, "rm", "-q", "run.sh")
    _git(r, "commit", "-q", "-m", "ベースが消した")
    _git(r, "checkout", "-q", "main")
    design = _git(r, "rev-parse", "HEAD")
    os.chmod(r / "run.sh", 0o755)
    _git(r, "add", "run.sh")
    _git(r, "commit", "-q", "-m", "設計の後に実行可能にした")
    assert subprocess.run(["git", "merge", "-q", "base"], cwd=r, capture_output=True, check=False).returncode != 0

    assert redo._take_base_side(Git(r), ["run.sh"], design) == ["run.sh"]
    assert (r / "run.sh").exists()


@pytest.mark.parametrize("operation", ["merge", "cherry-pick"])
def test_taking_in_does_not_overwrite_an_ignored_file(tmp_path, monkeypatch, operation):
    for key, value in (("NAME", "t"), ("EMAIL", "t@example.invalid")):
        monkeypatch.setenv(f"GIT_AUTHOR_{key}", value)
        monkeypatch.setenv(f"GIT_COMMITTER_{key}", value)
    r = tmp_path / "r"
    _git(tmp_path, "init", "-q", "-b", "main", str(r))
    _commit(r, ".gitignore", "local/\n", "init")
    _git(r, "checkout", "-q", "-b", "incoming")
    (r / "local").mkdir()
    (r / "local" / "notes").write_text("theirs\n", encoding="utf-8")
    _git(r, "add", "-f", "local/notes")
    _git(r, "commit", "-q", "-m", "無視するパスを足す")
    incoming = _git(r, "rev-parse", "HEAD")
    _git(r, "checkout", "-q", "main")
    _commit(r, "own.txt", "own\n", "分岐させる")
    (r / "local").mkdir(exist_ok=True)
    (r / "local" / "notes").write_text("mine\n", encoding="utf-8")
    plan = {"base_commit": incoming, "commits": [incoming], "merges": [], "start_head": _git(r, "rev-parse", "HEAD")}

    with pytest.raises(redo.Stop) as got:
        if operation == "merge":
            redo._merge_the_base(Git(r), {}, plan)
        else:
            redo._pick_commits(Git(r), plan)

    assert "local/notes" in got.value.detail
    assert (r / "local" / "notes").read_text(encoding="utf-8") == "mine\n"
