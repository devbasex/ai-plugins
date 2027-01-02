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
SAME_COVERED = f"対象（paths）が{SAME}"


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


def _commit(root: Path) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-m", "変更")


def _push(root: Path) -> None:
    _commit(root)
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
    assert [row["reason"] for row in job.data[check_suites.SKIPPED]] == [SAME_COVERED, SAME]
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


@pytest.fixture
def passing(job: flow.Job, outside: Checks) -> flow.Job:
    """対象のファイルを変えてコミットし、検査が通った後の Issue。"""
    _write(job.tree, "src/app.py", "1\n")
    _commit(job.tree)
    assert outside.rerun(job) == ["app-test", "whole-test"]
    return job


def test_対象の外だけを変えたら_対象を書いた_suite_だけを飛ばす(passing, outside, capsys) -> None:
    _write(passing.tree, "README.md", "1\n")
    assert outside.rerun(passing) == ["whole-test"]
    assert passing.data[check_suites.SKIPPED] == [{"name": "app", "reason": SAME_COVERED}]
    assert f"app を飛ばす: {SAME_COVERED}" in capsys.readouterr().err
    assert f"- app: {SAME_COVERED}" in check_suites.skipped_note(passing.data)


@pytest.mark.parametrize("committed", [False, True], ids=["コミットしていない", "コミットした"])
@pytest.mark.parametrize(
    "change",
    [
        lambda src: (src / "app.py").write_text("2\n"),
        lambda src: (src / "new.py").write_text("1\n"),
        lambda src: (src / "app.py").unlink(),
        lambda src: (src / "app.py").rename(src / "moved.py"),
        lambda src: (src / "app.py").rename(src.parent / "app.py"),
    ],
    ids=["変更", "追加", "削除", "改名", "対象の外への改名"],
)
def test_通った後に対象のファイルが変われば流す(passing, outside, change, committed) -> None:
    change(passing.tree / "src")
    if committed:
        _commit(passing.tree)
    assert outside.rerun(passing) == ["app-test", "whole-test"]


@pytest.mark.parametrize(
    ("path", "ran"), [("README.md", ["whole-test"]), ("src/other.py", ["app-test", "whole-test"])], ids=["対象の外", "対象の中"]
)
def test_通った後にマージ先をマージしたら_対象のファイルが変わったときだけ流す(repo, passing, outside, path, ran) -> None:
    _write(repo, path, "1\n")
    _push(repo)
    git(passing.tree, "fetch", "origin")
    git(passing.tree, "merge", "-m", "main をマージする", "origin/main")
    assert outside.rerun(passing) == ran


def test_通った後に設定のファイルを変えたら_suite_の設定が同じでも流し_通れば次は飛ばす(passing, outside) -> None:
    _settings(passing.tree, APP, WHOLE, branches={})
    assert outside.rerun(passing) == ["app-test", "whole-test"]
    _write(passing.tree, "README.md", "1\n")
    assert outside.rerun(passing) == ["whole-test"]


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


LINT = {"name": "lint", "kind": "lint", "command": "lint", "paths": ["src"]}
TYPES = {"name": "types", "kind": "lint", "command": "types"}
IN_CI = pytest.mark.parametrize(
    "extra", [{"ci": {"required_checks": ["test"]}}, {"test": {"ci": {"only": True}}}], ids=["required_checks", "ci.only"]
)


def _declare(root: Path, extra: dict[str, Any], *suites: dict[str, Any]) -> None:
    """`suites` を、テストを CI に任せる設定 `extra` と重ねて書く。"""
    _write(root, ".ndf/project.json", json.dumps({**extra, "test": {"suites": list(suites), **extra.get("test", {})}}))
    _push(root)


@IN_CI
def test_テストを_CI_に任せる設定では_関係し同じ中身で通っていない静的解析だけを流す(repo, outside, extra) -> None:
    _declare(repo, extra, LINT, TYPES, APP)
    job = _job(repo, outside)
    _write(job.tree, "README.md", "1\n")
    assert outside.rerun(job) == ["types"]
    assert job.data[check_suites.SKIPPED] == [{"name": "lint", "reason": NOT_COVERED}]
    _write(job.tree, "src/app.py", "1\n")
    assert outside.rerun(job) == ["lint", "types"]
    assert outside.rerun(job) == []
    _write(job.tree, "README.md", "2\n")
    assert outside.rerun(job) == ["types"]


def test_手元でテストを流す設定では_テストも型検査も静的解析も_同じ中身なら流し直さない(repo, outside) -> None:
    _settings(repo, LINT, TYPES, APP)
    _push(repo)
    job = _job(repo, outside)
    _write(job.tree, "src/app.py", "1\n")
    assert outside.rerun(job) == ["lint", "types", "app-test"]
    assert outside.rerun(job) == []
    _write(job.tree, "src/app.py", "2\n")
    assert outside.rerun(job) == ["lint", "types", "app-test"]


def test_手元の静的解析を飛ばしても_マージの前に必須のチェックを待つ(repo, outside, monkeypatch) -> None:
    _declare(repo, {"ci": {"required_checks": ["全体"]}}, LINT, APP)
    waited: list[object] = []
    merge = outside.merge

    def merged(pr: int, head: str, checks: object, *args: Any, **kwargs: Any) -> None:
        waited.append(checks)
        merge(pr, head, checks, *args, **kwargs)

    monkeypatch.setattr(outside, "merge", merged)
    data = drive(repo, outside)  # Fake の AI は a.txt だけを変える
    assert data["status"] == "done", data["reason"]
    assert (outside.ran, waited) == ([], [("全体",)])


# --- 実装と直しの AI へ渡す検査のコマンド ---


@IN_CI
@pytest.mark.parametrize(
    ("while_working", "head"),
    [(None, check_suites.AT_END_HEAD), ("touched", check_suites.AT_END_HEAD), ("whole", check_suites.ANY_TIME_HEAD)],
    ids=["書かない", "touched", "whole"],
)
def test_実装と直しの指示は_途中で流すものと_全体の静的解析を流す時点を分けて伝える(repo, outside, extra, while_working, head) -> None:
    _declare(repo, extra, {**LINT, "scope_command": "lint {paths}"}, TYPES, {**APP, "scope_command": "app-test {paths}"})
    if while_working is not None:
        _write(repo, ".ndf/resources.json", json.dumps({"checks": {"while_working": while_working}}))
    outside.results["types"] = ["型の誤り"]
    data = drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    build, fix = outside.prompts
    touched = f"{check_suites.TOUCHED_HEAD}\n- lint {{paths}}（{{paths}} は変えたファイル）\n- app-test {{paths}}（{{paths}} は触った所のテスト）\n\n"
    for prompt in (build, fix):
        assert f"{touched}{head}\n- lint\n- types\n\n" in prompt


def test_範囲のコマンドの無いテストは_手元で流す設定でも_途中に絞って流すと伝える(job) -> None:
    told = check_suites.commands_guide(job.tree)
    assert told.startswith(check_suites.TOUCHED_HEAD) and "- app-test（" in told and check_suites.AT_END_HEAD not in told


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
