"""単位の作業場所で、スプリントブランチとの衝突を解く手順（#2037 の決定 11）。

git は手元の作業場所で本物を打つ。プランの実行（`call_plan`）は偽にし、解くか止まるかを台本で決める。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ndf.contracts import result
from ndf.core import route
from ndf.core.plan import runner as plan_runner
from ndf.progress import invoke, units_conflict
from ndf.progress.plan_runs import StageResult, StageRun

OVERRIDES = {"branch": "u1", "base": "sprint/s1", "remote": "origin", "unit_file": ""}


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args], capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _commit(repo: Path, name: str, text: str) -> str:
    (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", text.strip())
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    """単位のブランチ u1 に居て、取得済みのスプリントブランチ（`refs/remotes/origin/sprint/s1`）と a.txt が衝突する作業場所。"""
    path = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
        _git(path, "config", key, value)
    _commit(path, "a.txt", "始め\n")
    _commit(path, "other.txt", "触らない\n")
    _git(path, "switch", "-q", "-c", "u1")
    _commit(path, "a.txt", "単位\n")
    _git(path, "switch", "-q", "main")
    tip = _commit(path, "a.txt", "スプリント\n")
    _git(path, "update-ref", "refs/remotes/origin/sprint/s1", tip)
    _git(path, "switch", "-q", "u1")
    return path


def _start_merge(repo: Path, unit_dir: Path) -> str:
    head = _git(repo, "rev-parse", "HEAD")
    units_conflict.begin_merge(unit_dir, head)
    subprocess.run(["git", "-C", str(repo), "merge", "-q", "origin/sprint/s1"], capture_output=True)
    return head


class _Caller:
    """偽の `call_plan`。`act` が作業場所を動かし、返す結果を実行の記録と一緒に残す。"""

    def __init__(self, act):
        self.act = act
        self.runs: list[tuple[StageRun, Path]] = []

    def call_plan(self, run: StageRun, round_dir: Path) -> StageResult:
        self.runs.append((run, round_dir))
        round_dir.mkdir(parents=True, exist_ok=True)
        (round_dir / plan_runner.RUN_FILE).write_text("{}", encoding="utf-8")
        return StageResult(self.act(), {})


def _run() -> StageRun:
    return StageRun("plan", "impl", {"issues": [3]}, (), "s", "implement", per_unit=True)


def _resolve(repo: Path, unit_dir: Path, act, resume: bool = False) -> tuple[StageResult, _Caller]:
    caller = _Caller(act)
    return units_conflict.resolve(_run(), OVERRIDES, repo, unit_dir, caller, resume), caller


def _solving(repo: Path):
    def act():
        subprocess.run(["git", "-C", str(repo), "merge", "-q", "origin/sprint/s1"], capture_output=True)
        (repo / "a.txt").write_text("両方\n", encoding="utf-8")
        _git(repo, "add", "a.txt")
        _git(repo, "commit", "-q", "--no-edit")
        return result.result("plan", result.OK, "解いた")

    return act


def _stopping(repo: Path, kind: str = "check_failed"):
    def act():
        subprocess.run(["git", "-C", str(repo), "merge", "-q", "origin/sprint/s1"], capture_output=True)
        return result.stopped("plan", kind, "解けない")

    return act


def _steps(run: StageRun) -> list[str]:
    return [s["id"] for s in route.expanded(run.template)["steps"]]


def test_a_resolved_merge_succeeds_and_drops_the_record(repo, tmp_path):
    unit_dir = tmp_path / "unit"

    got, caller = _resolve(repo, unit_dir, _solving(repo))

    assert got.status == "ok"
    run, round_dir = caller.runs[0]
    assert _steps(run) == ["base-sync", "fix-base"] and round_dir == unit_dir / "base-sync" / "1"
    assert run.inputs["worktree"] == str(repo) and run.per_unit is False
    assert not (unit_dir / units_conflict.MARK_FILE).exists()


@pytest.mark.parametrize("kind", ["check_failed", "usage_limit"])
def test_an_unsolved_merge_stays_and_a_retry_resumes_without_base_sync(repo, tmp_path, kind):
    unit_dir = tmp_path / "unit"

    got, _ = _resolve(repo, unit_dir, _stopping(repo, kind))

    assert got.status == "stopped" and got.cause["kind"] == kind
    assert _git(repo, "rev-parse", "MERGE_HEAD")
    assert units_conflict.interrupted(repo, unit_dir, "origin", "sprint/s1") is True

    def finish():
        (repo / "a.txt").write_text("両方\n", encoding="utf-8")
        _git(repo, "add", "a.txt")
        _git(repo, "commit", "-q", "--no-edit")
        return result.result("plan", result.OK, "解いた")

    again, caller = _resolve(repo, unit_dir, finish, resume=True)

    assert again.status == "ok"
    run, round_dir = caller.runs[0]
    assert _steps(run) == ["fix-base"] and round_dir.name == "2"
    # 解く手順が結果を返して止まった後の再開は、写しを作らない
    assert not (round_dir / "before").exists()


def test_an_ok_result_that_leaves_the_merge_is_a_base_conflict(repo, tmp_path):
    def act():
        subprocess.run(["git", "-C", str(repo), "merge", "-q", "origin/sprint/s1"], capture_output=True)
        return result.result("plan", result.OK, "解いたつもり")

    got, _ = _resolve(repo, tmp_path / "unit", act)

    assert got.cause["kind"] == "base_conflict"


def test_resuming_an_interrupted_run_keeps_the_changes_before_solving(repo, tmp_path):
    unit_dir = tmp_path / "unit"
    _start_merge(repo, unit_dir)
    (repo / "a.txt").write_text("解きかけ\n", encoding="utf-8")
    assert units_conflict.interrupted(repo, unit_dir, "origin", "sprint/s1") is True

    _, caller = _resolve(repo, unit_dir, lambda: result.stopped("plan", "check_failed", "止まる"), resume=True)

    kept = caller.runs[0][1] / "before" / "a.txt"
    assert kept.read_text(encoding="utf-8") == "解きかけ\n"
    assert kept.stat().st_mode & 0o077 == 0


def test_a_record_without_a_merge_is_dropped(repo, tmp_path):
    unit_dir = tmp_path / "unit"
    units_conflict.begin_merge(unit_dir, _git(repo, "rev-parse", "HEAD"))

    assert units_conflict.interrupted(repo, unit_dir, "origin", "sprint/s1") is False
    assert not (unit_dir / units_conflict.MARK_FILE).exists()


@pytest.mark.parametrize("change", ["記録なし", "HEAD が違う", "取り込み元が違う", "外の変更", "止まった後の変更"])
def test_a_merge_that_is_not_ours_or_was_touched_is_not_resumed(repo, tmp_path, change):
    unit_dir = tmp_path / "unit"
    head = _start_merge(repo, unit_dir)
    if change == "記録なし":
        units_conflict.end_merge(unit_dir)
    elif change == "HEAD が違う":
        units_conflict.begin_merge(unit_dir, "0" * len(head))
    elif change == "取り込み元が違う":
        _git(repo, "update-ref", "refs/remotes/origin/sprint/s1", head)
    elif change == "外の変更":
        (repo / "利用者.txt").write_text("書きかけ\n", encoding="utf-8")
    else:
        _git(repo, "merge", "--abort")
        units_conflict.end_merge(unit_dir)
        _resolve(repo, unit_dir, _stopping(repo))
        (repo / "a.txt").write_text("利用者の手直し\n", encoding="utf-8")
    before = _git(repo, "status", "--porcelain")

    assert units_conflict.interrupted(repo, unit_dir, "origin", "sprint/s1") is False
    assert _git(repo, "status", "--porcelain") == before


def test_the_values_of_the_resumed_plan_hold_what_fix_base_reads(repo, tmp_path):
    """`base-sync` を外した再開でも、作業 `fix-base` の入力（branch・base）が決まる。"""
    unit_dir = tmp_path / "unit"
    _start_merge(repo, unit_dir)
    _, caller = _resolve(repo, unit_dir, lambda: result.stopped("plan", "check_failed", "止まる"), resume=True)
    run = caller.runs[0][0]

    ready = invoke.prepare_plan(run, tmp_path / "values", repo)

    assert ready.values["base"] == "sprint/s1" and ready.values["branch"] == "u1"
