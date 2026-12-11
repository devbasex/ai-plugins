"""最終ゲートとテンプレートの試走の判断。

- #3038: 最終ゲートの直しが、全体テストの失敗を直すためにリファクタリング計画の対象範囲の外を変える
- #2680: 最終ゲートが、衝突して CI の始まらない Pull Request を上限まで待って止まる
- #2158: 着手前のテストが上限の近くで通ると、テンプレートの試走の残りが数秒になり init が止まる
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest

from ndf.adapters import ci, git
from ndf.contracts import causes
from ndf.domains.crossrefactor import drive, final_gate, final_gate_decide, launch_decide, probe_decide, workspace

from failed_hub import FakeHub, art, xml, zip_of

from . import _drive_world as world_of


def test_fix_that_changes_a_file_outside_the_plan_is_not_taken():
    # volareinc/carte の PR #81 の形: 範囲は backend なのに、直しが frontend/vite.config.ts を変えた
    got = final_gate_decide.verify_final_fix(
        {"a1": ["backend/app/models.py"], "b2": ["backend/app/views.py", "frontend/vite.config.ts"]},
        ["backend/app"],
    )
    assert not got.ok
    assert got.accepted == ("a1",)
    assert got.outside == (("b2", "frontend/vite.config.ts"),)
    assert got.record(["tests/test_ui.py::test_build"]) == {
        "failed_tests": ["tests/test_ui.py::test_build"],
        "outside_files": ["frontend/vite.config.ts"],
        "commits": ["b2"],
    }


def test_fix_inside_the_plan_is_taken():
    got = final_gate_decide.verify_final_fix({"a1": ["backend/app/models.py"]}, ["backend/app"])
    assert got.ok and got.accepted == ("a1",)


def test_new_file_outside_the_plan_counts_as_outside():
    got = final_gate_decide.verify_final_fix({"c3": ["scripts/new_helper.py"]}, ["backend"])
    assert got.outside == (("c3", "scripts/new_helper.py"),)


def test_missing_target_scope_is_an_error_not_a_pass():
    with pytest.raises(ValueError, match="target_scope"):
        final_gate_decide.verify_final_fix({"a1": ["x.py"]}, [])


def test_stop_causes_route_outside_fixes_to_a_human_and_conflicts_to_the_base_merge():
    outside = final_gate_decide.verify_final_fix({"b2": ["frontend/vite.config.ts"]}, ["backend"]).cause()
    assert causes.row(outside["kind"]).route == "human" and "frontend/vite.config.ts" in outside["detail"]
    assert final_gate_decide.before_ci_wait("CONFLICTING", "DIRTY").cause()["kind"] == "base_conflict"
    assert final_gate_decide.before_ci_wait("MERGEABLE", "CLEAN").cause() is None


@pytest.mark.parametrize(
    ("mergeable", "state", "kind"),
    [
        ("CONFLICTING", "DIRTY", "conflict"),
        ("MERGEABLE", "DIRTY", "conflict"),
        ("UNKNOWN", "UNKNOWN", "recheck"),
        (None, None, "recheck"),
        ("MERGEABLE", "BLOCKED", "wait"),
        ("MERGEABLE", "CLEAN", "wait"),
    ],
)
def test_conflicting_pull_request_is_not_waited_for(mergeable, state, kind):
    # PR #2676・#2979 の形: CONFLICTING・DIRTY の PR は CI が 1 本も始まらない
    assert final_gate_decide.before_ci_wait(mergeable, state).kind == kind


def test_probe_budget_keeps_the_floor_when_the_baseline_used_almost_everything():
    assert probe_decide.probe_budget(540, 100, 120) == 440
    assert probe_decide.probe_budget(540, 533.9, 120) == 120


def test_probe_floor_comes_from_the_limits_ndf_settings():
    assert probe_decide.probe_floor() == 120


# --- 最後の確かめが落ちたテストを読む（#3616） ---

FAILED = ci.Reading([ci.Check("pytest", "done", "failure", 1)], [], [], [], [], [], True)
PASSED = ci.Reading([], [], [], [], [], [], True)


class _Git:
    """最後の確かめが読む git（直しのコミットは無い）。`cwd` は設定ファイルを置いた作業場所。"""

    def __init__(self, cwd: Path) -> None:
        self.cwd = cwd

    def workdir(self) -> Path:
        return self.cwd

    def rev_parse(self, ref: str) -> str:
        return "a" * 40

    def run(self, *args: str) -> str:
        return ""


def _artifact_hub(**kw: Any) -> FakeHub:
    """ジョブ 1 は実行 9（pytest.yml）で、成果物 junit-0 に落ちたテストが 1 件ある偽の GitHub。"""
    return _NoLog(
        {1: 9},
        {9: ".github/workflows/pytest.yml"},
        artifacts={9: [art(31)]},
        zips={31: zip_of(xml(("tests/test_a.py", "t")))},
        **kw,
    )


class _NoLog(FakeHub):
    def job_log(self, job_id: int) -> str:
        raise AssertionError("成果物から読めたのにログを読んだ")


def test_final_gate_passes_the_work_ndf_settings_to_the_failed_test_assembly(tmp_path, monkeypatch):
    decl = {"test": {"ci": {"junit_artifacts": "junit-*"}, "suites": [{"name": "pytest", "runner": "pytest", "command": "pytest"}]}}
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "project.json").write_text(json.dumps(decl), encoding="utf-8")
    monkeypatch.setattr(final_gate, "send", lambda g, branch: "b" * 40)
    monkeypatch.setattr(final_gate, "ensure_mergeable", lambda hub, pr, sleep: None)
    # 作業場所は git の無いディレクトリなので、起点の前の作り直しは通さない
    monkeypatch.setattr(workspace, "reset_results", lambda g, coding: False)
    results = [ci.WatchResult(FAILED, 1, 0.0, 0.0), ci.WatchResult(PASSED, 1, 0.0, 0.0)]
    seen: list[Any] = []

    def failed_tests(hub: Any, watched: ci.WatchResult, source: ci.FailedTestSource) -> list[str]:
        seen.append(source)
        # 追跡するファイルは git の無い作業場所では空なので、照らす先を足して既定の組み立てへ渡す
        return final_gate._failed_tests(
            hub, watched, ci.FailedTestSource(source.junit_artifacts, source.suites, frozenset({"tests/test_a.py"}))
        )

    fixed: list[Any] = []
    port = final_gate.CiPort(lambda hub, sha, cfg: results.pop(0), failed_tests)
    cfg = final_gate.GateConfig(7, "b", ("pytest",), ("pytest",), ("tests",), 1)
    got = final_gate.run_gate(_Git(tmp_path), _artifact_hub(), cfg, lambda failed, n: fixed.append(failed) or True, lambda s: None, port)  # type: ignore[arg-type]
    assert got["status"] == "passed"
    assert seen[0].junit_artifacts == "junit-*" and [s["name"] for s in seen[0].suites] == ["pytest"]
    assert fixed == [["tests/test_a.py::t"]]


class _Stderr:
    """書き出し（flush）が済んだ分だけを `flushed` に持つ標準エラー（打ち切られた後に残る分）。"""

    def __init__(self) -> None:
        self.buffer = ""
        self.flushed = ""

    def write(self, text: str) -> int:
        self.buffer += text
        return len(text)

    def flush(self) -> None:
        self.flushed += self.buffer
        self.buffer = ""


class _Cut(BaseException):
    """プランのステップの上限による打ち切り。"""


def _cut(*args: Any) -> Any:
    raise _Cut


@pytest.mark.parametrize("waiting_for", ["mergeable", "ci"])
def test_the_waited_pr_and_head_remain_when_the_gate_is_cut_while_waiting(tmp_path, monkeypatch, waiting_for):
    # #4716: 打ち切りの理由だけでは、何を待っていたかが読めない
    monkeypatch.setattr(final_gate, "send", lambda g, branch: "b" * 40)
    monkeypatch.setattr(final_gate, "ensure_mergeable", _cut if waiting_for == "mergeable" else lambda hub, pr, sleep: None)
    err = _Stderr()
    monkeypatch.setattr("sys.stderr", err)
    cfg = final_gate.GateConfig(7, "b", ("pytest",), ("pytest",), ("tests",), 1)
    with pytest.raises(_Cut):
        final_gate.run_gate(_Git(tmp_path), None, cfg, lambda failed, n: True, lambda s: None, final_gate.CiPort(_cut))  # type: ignore[arg-type]
    assert err.flushed == f"最終ゲート: PR #7 の HEAD {'b' * 40} の CI を待つ（1 周目）\n"


def test_the_waited_head_is_written_once_for_each_round(tmp_path, monkeypatch, capsys):
    heads = ["b" * 40, "c" * 40]
    monkeypatch.setattr(final_gate, "send", lambda g, branch: heads.pop(0))
    monkeypatch.setattr(final_gate, "ensure_mergeable", lambda hub, pr, sleep: None)
    monkeypatch.setattr(workspace, "reset_results", lambda g, coding: False)
    results = [ci.WatchResult(FAILED, 1, 0.0, 0.0), ci.WatchResult(PASSED, 1, 0.0, 0.0)]
    port = final_gate.CiPort(lambda hub, sha, cfg: results.pop(0), lambda hub, watched, source: ["t"])
    cfg = final_gate.GateConfig(7, "b", ("pytest",), ("pytest",), ("tests",), 1)
    final_gate.run_gate(_Git(tmp_path), None, cfg, lambda failed, n: True, lambda s: None, port)  # type: ignore[arg-type]
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [
        f"最終ゲート: PR #7 の HEAD {'b' * 40} の CI を待つ（1 周目）",
        f"最終ゲート: PR #7 の HEAD {'c' * 40} の CI を待つ（2 周目）",
    ]
    assert captured.out == ""


def test_final_gate_default_reader_returns_empty_when_nothing_is_read():
    watched = ci.WatchResult(FAILED, 1, 0.0, 0.0)
    assert final_gate._failed_tests(_artifact_hub(broken_jobs=frozenset({1})), watched, ci.FailedTestSource()) == []  # type: ignore[arg-type]


def test_excluded_files_count_as_outside_even_inside_the_scope():
    # #4566: 手元の経路では、テストの定義のファイルを範囲の外として扱う
    got = final_gate_decide.verify_final_fix({"a1": ["src/conftest.py", "src/a.py"]}, ["src"], lambda p: p.endswith("conftest.py"))
    assert got.outside == (("a1", "src/conftest.py"),)


# --- 起点を取る前の `.cross_refactoring/` の作り直し（#4244 の 12） ---

LEFTOVER = f"{launch_decide.RESULT_DIR}/old-progress.log"


def _tracked(cwd: Path) -> str:
    return git.Git(cwd).run("ls-files", "--", launch_decide.RESULT_DIR)


def _subject(cwd: Path, commit: str) -> str:
    return git.Git(cwd).run("log", "-1", "--format=%s", commit).strip()


def _repo_with_leftover(tmp_path: Path, monkeypatch) -> git.Git:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    work = tmp_path / "work"
    git_sandbox.sh(tmp_path, "init", "-q", "-b", "main", str(work))
    world_of.commit_in(work, {"src/a.py": "x = 1\n", LEFTOVER: "前の起動\n"}, "初め")
    return git.Git(work)


def test_the_final_fix_starts_after_the_removal_commit_and_passes_the_scope_check(tmp_path, monkeypatch):
    g = _repo_with_leftover(tmp_path, monkeypatch)
    monkeypatch.setattr(final_gate, "send", lambda g, branch: g.rev_parse("HEAD"))
    monkeypatch.setattr(final_gate, "ensure_mergeable", lambda hub, pr, sleep: None)
    results = [ci.WatchResult(FAILED, 1, 0.0, 0.0), ci.WatchResult(PASSED, 1, 0.0, 0.0)]
    port = final_gate.CiPort(lambda hub, sha, cfg: results.pop(0), lambda hub, watched, source: ["t"])
    cfg = final_gate.GateConfig(7, "main", ("pytest",), ("pytest",), ("src",), 1)
    seen: list[str] = []

    def fix(failed: Any, n: int) -> bool:
        seen.extend([_tracked(g.cwd), _subject(g.cwd, "HEAD")])
        world_of.commit_in(g.cwd, {"src/a.py": "x = 2\n"}, "直す")
        return True

    got = final_gate.run_gate(g, None, cfg, fix, lambda s: None, port)  # type: ignore[arg-type]
    assert got["status"] == "passed"
    assert seen == ["", launch_decide.RESET_SUBJECT]


def test_an_item_starts_at_the_removal_commit_and_the_leftover_is_not_pushed(tmp_path, monkeypatch):
    world = world_of.make_world(tmp_path, monkeypatch)
    world_of.commit_in(world.main, {LEFTOVER: "前の起動\n"}, "作業ファイルが入った")
    world_of.sh(world.main, "push", "-q", "origin", f"HEAD:refs/heads/{world_of.BRANCH}")
    starts: list[str] = []
    acts = world_of.base_acts()
    add_tests = acts["add-tests"]

    def watch(spec, submit):
        starts.append(_subject(spec.cwd, "HEAD"))
        return add_tests(spec, submit)

    acts["add-tests"] = watch
    ci_port = world_of.fake_ci(world_of.Watched(None))
    got = drive.drive(world.config(), world_of.ports(world_of.FakeAgents(acts), world_of.FakeHub("clean"), ci=ci_port))
    assert got.kind == "ok", got.detail
    assert starts == [launch_decide.RESET_SUBJECT]
    item = drive.store.load(drive.store.path_of(world.root()))["items"][0]
    assert item["status"] == "adopted" and _subject(world.main, item["start"]) == launch_decide.RESET_SUBJECT
    assert world_of.sh(world.origin, "ls-tree", "-r", "--name-only", f"refs/heads/{world_of.BRANCH}", "--", LEFTOVER) == ""


def test_the_flaky_fix_takes_its_base_after_the_removal_commit(tmp_path, monkeypatch):
    g = _repo_with_leftover(tmp_path, monkeypatch)
    seen: list[str] = []
    monkeypatch.setattr(drive, "_attempt_flaky_fix", lambda run, pending: seen.append(_subject(g.cwd, "HEAD")) or ([], "none"))
    monkeypatch.setattr(drive.flaky_decide, "results", lambda keys, commits, kind: [])
    run = SimpleNamespace(work=g, state={"flaky_request": {"keys": []}}, state_get=lambda k, d: d, save=lambda: None)
    drive._flaky_fix(run)  # type: ignore[arg-type]
    assert seen == [launch_decide.RESET_SUBJECT] and _tracked(g.cwd) == ""


def test_sending_is_not_blocked_by_a_progress_file_the_remote_head_still_tracks(tmp_path, monkeypatch):
    g = _repo_with_leftover(tmp_path, monkeypatch)
    origin = tmp_path / "origin.git"
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git_sandbox.sh(g.cwd, "remote", "add", "origin", str(origin))
    git_sandbox.sh(g.cwd, "push", "-q", "origin", "main")
    # 削除のコミットは手元にだけあり、担当が前の実行と同じ名前の進捗ファイルを書いた
    assert workspace.reset_results(g, coding=True) is True
    (g.cwd / LEFTOVER).write_text("今の起動\n", encoding="utf-8")
    sha = final_gate.send(g, "main")
    assert git.Git(origin).run("rev-parse", "refs/heads/main").strip() == sha
    assert git.Git(origin).run("ls-tree", "-r", "--name-only", sha, "--", LEFTOVER) == ""


def test_dropping_untracked_results_removes_ignored_files_and_keeps_tracked_ones_and_link_targets(tmp_path, monkeypatch):
    g = _repo_with_leftover(tmp_path, monkeypatch)
    assert g.cwd is not None
    folder = g.cwd / launch_decide.RESULT_DIR
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.log").write_text("外\n", encoding="utf-8")
    (folder / ".gitignore").write_text("*\n", encoding="utf-8")
    (folder / "深い").mkdir()
    (folder / "深い" / "進捗 1.log").write_text("今の起動\n", encoding="utf-8")
    (folder / "link").symlink_to(outside)
    (g.cwd / "memo.txt").write_text("外の未追跡\n", encoding="utf-8")
    workspace.drop_untracked_results(g)
    assert g.run("ls-files", "-z", "--others", "--", launch_decide.RESULT_DIR) == ""
    assert (g.cwd / LEFTOVER).is_file() and (g.cwd / "memo.txt").is_file() and (outside / "keep.log").is_file()
