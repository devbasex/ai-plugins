"""検査の工程が、結果の変わり得ない suite を順番を待つ前に飛ばす（#8081）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.run import check_suites, flow, steps
from ndf.domains.run.outside import Behind, Failed
from ndf.testing import command as slot_command
from ndf.testing import slots

from .conftest import git
from .test_run import Fake, drive

APP = {"name": "app", "command": "app-test", "paths": ["src"]}
WHOLE = {"name": "whole", "command": "whole-test"}
STEP = {"seconds": 30}
NOT_COVERED = "対象（paths）が変えたファイルを含まない"
SAME = "同じ中身でもう通っている"


class Checks(Fake):
    """流した検査のコマンド（順番を待つエントリポイント）を `ran` に残す。`results` は検査ごとの、先頭から返す結果。尽きたら通る。"""

    def __init__(self, main: Path) -> None:
        super().__init__(main)
        self.ran: list[str] = []
        self.results: dict[str, list[Optional[str]]] = {}

    def command(self, command: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Optional[str]:
        self.ran.append(command)
        left = self.results.get(command)
        return left.pop(0) if left else None

    def rerun(self, job: flow.Job) -> list[str]:
        """検査の工程をもう 1 回流し、流れたコマンドを返す。"""
        self.ran = []
        steps.check(job, STEP, None)
        return self.ran


def _write(root: Path, path: str, text: str) -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(text)


def _settings(root: Path, *suites: dict[str, Any], **project: Any) -> None:
    _write(root, ".ndf/project.json", json.dumps({"test": {"suites": list(suites)}, **project}))


def _push(root: Path) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-m", "変更")
    git(root, "push")


@pytest.fixture
def outside(repo: Path) -> Checks:
    _settings(repo, APP, WHOLE)
    _write(repo, "src/app.py", "0\n")
    _push(repo)
    return Checks(repo)


@pytest.fixture
def job(repo: Path, outside: Checks) -> flow.Job:
    """マージ先から分かれた作業場所を持つ、検査の工程の前の Issue。"""
    return _job(repo, outside)


def _job(repo: Path, outside: Checks) -> flow.Job:
    tree = repo.parent / "tree"
    git(repo, "worktree", "add", "-b", "work", str(tree), "origin/main")
    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(7, folder, repo, outside)
    job.data.update(worktree=str(tree), remote="origin", base="main", branch="work")
    return job


def test_対象が変えたファイルを含まない_suite_だけを飛ばし_理由を記録と知らせに残す(job, outside, capsys) -> None:
    _write(job.tree, "README.md", "1\n")
    assert outside.rerun(job) == ["whole-test"]
    assert job.data[check_suites.SKIPPED] == [{"name": "app", "reason": NOT_COVERED}]
    assert f"app を飛ばす: {NOT_COVERED}" in capsys.readouterr().err


@pytest.mark.parametrize("path", ["src/app.py", "src/new.py"], ids=["コミットしていない変更", "新しいファイル"])
def test_対象が変えたファイルを含めば流す(job, outside, path) -> None:
    _write(job.tree, path, "1\n")
    assert outside.rerun(job) == ["app-test", "whole-test"]


def test_コミットした変更も変えたファイルに数える(job, outside) -> None:
    _write(job.tree, "src/app.py", "1\n")
    git(job.tree, "add", "-A")
    git(job.tree, "commit", "-m", "変更")
    assert outside.rerun(job) == ["app-test", "whole-test"]


def test_同じ中身で通った_suite_は流し直さず_中身が変われば流す(job, outside) -> None:
    _write(job.tree, "src/app.py", "1\n")
    outside.rerun(job)
    assert outside.rerun(job) == []
    assert [row["reason"] for row in job.data[check_suites.SKIPPED]] == [SAME, SAME]
    _write(job.tree, "src/app.py", "2\n")
    assert outside.rerun(job) == ["app-test", "whole-test"]


def test_設定を変えたら_対象に含まれなくても流す(job, outside) -> None:
    _write(job.tree, "README.md", "1\n")
    outside.rerun(job)
    _settings(job.tree, {**APP, "needs": ["db"]}, WHOLE)
    assert outside.rerun(job) == ["app-test", "whole-test"]


def test_git_が無視する設定でも_suite_の設定が変われば流す(job, outside) -> None:
    git(job.tree, "rm", "--cached", ".ndf/project.json")
    _write(job.tree, ".gitignore", ".ndf/\n")
    _write(job.tree, "src/app.py", "1\n")
    outside.rerun(job)
    _settings(job.tree, {**APP, "needs": ["db"]}, WHOLE)
    assert outside.rerun(job) == ["app-test"]


@pytest.mark.parametrize("fallen", ["終了コード 1", "30 秒で終わらない"])
def test_落ちたか時間切れの_suite_は_同じ中身でも流し直す(job, outside, fallen) -> None:
    _write(job.tree, "src/app.py", "1\n")
    outside.results["app-test"] = [fallen]
    with pytest.raises(Failed):
        outside.rerun(job)
    assert outside.rerun(job) == ["app-test"]


def test_途中で止まった_suite_は_同じ中身でも流し直す(job, outside, monkeypatch) -> None:
    _write(job.tree, "src/app.py", "1\n")

    def stopped(*args: Any, **kwargs: Any) -> None:
        raise Failed("メモリで止めた", transient=True)

    with monkeypatch.context() as patch:
        patch.setattr(outside, "command", stopped)
        with pytest.raises(Failed):
            steps.check(job, STEP, None)
    assert outside.rerun(job) == ["app-test", "whole-test"]


def test_流している間に中身が変わったら_通ったと数えない(job, outside, monkeypatch) -> None:
    _write(job.tree, "src/app.py", "1\n")
    ran = outside.command

    def edits(command: str, *args: Any, **kwargs: Any) -> Optional[str]:
        if len(outside.ran) == 0:
            _write(job.tree, "src/app.py", "2\n")
        return ran(command, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(outside, "command", edits)
        steps.check(job, STEP, None)
    _write(job.tree, "src/app.py", "1\n")
    assert outside.rerun(job) == ["app-test", "whole-test"]


def test_変えたファイルを読めなければ_通った結果があってもすべて流す(job, outside) -> None:
    _write(job.tree, "README.md", "1\n")
    outside.rerun(job)
    job.data["base"] = "無いブランチ"
    assert outside.rerun(job) == ["app-test", "whole-test"]


def test_マージ先をマージしたら_マージした変更も変えたファイルに数える(repo, job, outside) -> None:
    _write(job.tree, "README.md", "1\n")
    git(job.tree, "add", "-A")
    git(job.tree, "commit", "-m", "変更")
    assert outside.rerun(job) == ["whole-test"]
    _write(repo, "src/app.py", "1\n")
    _push(repo)
    git(job.tree, "merge", "-m", "main をマージする", "origin/main")
    assert outside.rerun(job) == ["app-test", "whole-test"]


@pytest.mark.parametrize(
    "extra", [{"ci": {"required_checks": ["test"]}}, {"test": {"ci": {"only": True}}}], ids=["required_checks", "ci.only"]
)
def test_テストを_CI_に任せる設定では_静的解析を今までどおりすべて流す(repo, outside, extra) -> None:
    lint = {"name": "lint", "kind": "lint", "command": "lint", "paths": ["src"]}
    project = {"test": {"suites": [lint, APP], **extra.get("test", {})}, **{k: v for k, v in extra.items() if k != "test"}}
    _write(repo, ".ndf/project.json", json.dumps(project))
    _push(repo)
    job = _job(repo, outside)
    _write(job.tree, "README.md", "1\n")
    assert outside.rerun(job) == ["lint"]
    assert outside.rerun(job) == ["lint"]
    assert check_suites.SKIPPED not in job.data


# --- 作業の AI が設定のコマンドのまま流したテスト（`ndf test-slot run`） ---


@pytest.fixture
def real(repo: Path, outside: Checks, monkeypatch: pytest.MonkeyPatch) -> flow.Job:
    """設定のコマンドが、作業場所に `src/ok` があれば通るテストのリポジトリ。"""
    _settings(repo, {**APP, "command": "test -f src/ok"})
    _push(repo)
    job = _job(repo, outside)
    monkeypatch.setenv(slots.SLOTS_DIR_ENV, str(repo.parent / "slots"))
    monkeypatch.setenv(slots.HELD_ENV, "1")  # 本物のスロットとメモリを待たない
    monkeypatch.chdir(job.tree)
    return job


def test_AI_が設定のコマンドのまま通した結果を使う(real, outside) -> None:
    _write(real.tree, "src/ok", "1\n")
    assert slot_command.main(["run", "--", "test -f src/ok"]) == 0
    assert git(real.tree, "status", "--porcelain").split() == ["??", "src/ok"]  # AI のインデックスに触れない
    assert outside.rerun(real) == []


@pytest.mark.parametrize("command", ["test -f src/none", "test -f src/ok && true"], ids=["落ちた", "設定と違うコマンド"])
def test_AI_の落ちた結果と_設定と違うコマンドの結果は使わない(real, outside, command) -> None:
    _write(real.tree, "src/ok", "1\n")
    slot_command.main(["run", "--", command])
    assert outside.rerun(real) == ["test -f src/ok"]


def test_通った後に同じ中身で落ちたら_前の結果を使わない(real, outside) -> None:
    _settings(real.tree, {**APP, "command": "test ! -e ../broken"})
    assert slot_command.main(["run", "--", "test ! -e ../broken"]) == 0
    (real.tree.parent / "broken").touch()
    assert slot_command.main(["run", "--", "test ! -e ../broken"]) == 1
    assert outside.rerun(real) == ["test ! -e ../broken"]


# --- PR の本文 ---


def test_飛ばした_suite_と理由を_PR_の本文に載せる(repo, outside) -> None:
    data = drive(repo, outside)  # Fake の AI は a.txt だけを変える
    assert data["status"] == "done", data["reason"]
    assert f"- app: {NOT_COVERED}" in outside.bodies[0]


def test_マージ先をマージして流した_suite_は_PR_の本文の飛ばした検査から外す(repo, outside, monkeypatch) -> None:
    create = outside.create_pr

    def advanced(*args: Any, **kwargs: Any) -> int:
        """PR を出した後に、マージ先の src が進む。"""
        _write(repo, "src/app.py", "1\n")
        _push(repo)
        return create(*args, **kwargs)

    monkeypatch.setattr(outside, "create_pr", advanced)
    outside.merge_errors = [Behind("遅れている")]
    data = drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert "- app:" in outside.bodies[0]
    assert "- app:" not in outside.updated[0][2]
    assert outside.ran == ["whole-test", "app-test", "whole-test"]
