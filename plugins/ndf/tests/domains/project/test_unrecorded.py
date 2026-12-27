"""解析の記録が無いリポジトリでの `ndf project check`（#7428）。取り出したばかりの clone で確かめる。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import git_sandbox
import pytest

from ndf.domains.project import cli

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures/branch_strategy"
TRUNK, DEVELOP = (json.loads((FIXTURES / f"{n}.json").read_text(encoding="utf-8")) for n in ("web-trunk", "web-develop"))
WORKFLOW = "on: pull_request\njobs:\n  unit:\n    runs-on: ubuntu-latest\n    steps: [{run: pytest}]\n"
SUITE = {
    "name": "unit",
    "runner": "pytest",
    "command": "pytest tests",
    "paths": ["tests"],
    "ci_jobs": [".github/workflows/ci.yml#unit"],
}
SETTINGS = {
    "version": 1,
    "branch_strategy": TRUNK,
    "test": {"suites": [SUITE]},
    "ci": {"required_checks": ["unit"]},
    "materials": {"seeds": {"libraries": [{"name": "requests"}]}},
    "analysis": {"written": {"test": "x"}},
}
PYPROJECT = '[project]\nname = "x"\nversion = "{version}"\ndependencies = [{deps}]\n'
FILES = {
    "pyproject.toml": PYPROJECT.format(version="1", deps='"requests", "pytest"'),
    "tests/test_a.py": "",
    ".github/workflows/ci.yml": WORKFLOW,
    ".ndf/project.json": json.dumps(SETTINGS),
}


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _commit(repo: Path, changes: dict[str, str | None]) -> None:
    for name, text in changes.items():
        path = repo / name
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "change")


@pytest.fixture
def origin(tmp_path, monkeypatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    (tmp_path / "gitconfig").write_text("", encoding="utf-8")
    path = tmp_path / "origin"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@example.com")
    _git(path, "config", "user.name", "t")
    _commit(path, FILES)
    return path


@pytest.fixture
def judged(origin, tmp_path, capsys, last_result):
    """`origin` を clone して判定し、(終了コード, 判定の種類の集合, 理由をつないだ文) を返す。"""

    def run(*clone_args: str, edit: str | None = None) -> tuple[int, set[str], str]:
        clone = tmp_path / "clone"
        _git(tmp_path, "clone", "-q", *clone_args, origin.as_uri(), str(clone))
        if edit is not None:
            (clone / ".ndf/project.json").write_text(edit, encoding="utf-8")
        code = cli.main(["check", "--root", str(clone)])
        items = last_result(capsys.readouterr().out)["items"]
        return code, {i["kind"] for i in items}, "\n".join(i["reason"] for i in items)

    return run


def _settings(**changes) -> str:
    return json.dumps({**SETTINGS, **changes})


def _suite(**changes) -> str:
    return _settings(test={"suites": [{**SUITE, **changes}]})


def test_settings_that_match_a_fresh_clone_are_fresh(judged):
    assert judged() == (0, set(), "")


def test_changes_outside_the_inputs_keep_the_settings_fresh(origin, judged):
    _commit(origin, {"src/app.py": "x = 1\n"})
    assert judged()[0] == 0


def test_an_input_change_that_does_not_reach_the_settings_is_fresh(origin, judged):
    _commit(origin, {"pyproject.toml": PYPROJECT.format(version="2", deps='"requests", "pytest"')})
    assert judged()[0] == 0


def test_a_workflow_change_that_keeps_the_jobs_and_the_tests_is_fresh(origin, judged):
    _commit(origin, {".github/workflows/ci.yml": WORKFLOW.replace("ubuntu-latest", "ubuntu-26.04")})
    assert judged()[0] == 0


def test_a_test_place_that_is_only_made_when_needed_is_not_a_mismatch(origin, judged):
    _commit(origin, {".ndf/project.json": _suite(paths=["tests", "allowed"])})
    assert judged()[0] == 0


@pytest.mark.parametrize(
    "changes,named",
    [
        ({".github/workflows/ci.yml": None}, ".github/workflows/ci.yml#unit"),
        ({".github/workflows/ci.yml": WORKFLOW.replace("unit:", "other:")}, ".github/workflows/ci.yml#unit"),
        ({"tests/test_a.py": None, "spec/test_a.py": ""}, "tests"),
        ({"package.json": json.dumps({"devDependencies": {"vitest": "3"}})}, "vitest"),
        ({"pyproject.toml": PYPROJECT.format(version="1", deps='"httpx", "pytest"')}, "requests"),
        ({".ndf/project.json": _settings(branch_strategy=DEVELOP)}, "develop"),
        ({".ndf/project.json": _suite(container={"service": "app", "compose_files": ["compose.test.yml"]})}, "compose.test.yml"),
    ],
)
def test_settings_that_do_not_match_are_stale_and_name_the_item(origin, judged, changes, named):
    _commit(origin, changes)
    code, kinds, reasons = judged()
    assert (code, kinds) == (3, {"stale"})
    assert "合わない項目: " in reasons and named in reasons


def test_a_removed_service_that_a_suite_runs_in_is_stale(origin, judged):
    compose = "services:\n  app: {image: php}\n  db: {image: mysql}\n"
    _commit(origin, {"compose.yml": compose, ".ndf/project.json": _suite(container={"service": "app"})})
    _commit(origin, {"compose.yml": compose.replace("app:", "web:")})
    code, _, reasons = judged()
    assert code == 3 and "app" in reasons


def test_a_human_only_setting_does_not_hide_an_older_mismatch(origin, judged):
    """人だけが書く項目（phase）を後から直しても、解析の値を書いた時点からの変化を見る。"""
    _commit(origin, {"package.json": json.dumps({"devDependencies": {"vitest": "3"}})})
    _commit(origin, {".ndf/project.json": _settings(phase="initial")})
    code, _, reasons = judged()
    assert code == 3 and "vitest" in reasons


def test_rewritten_settings_are_fresh_again(origin, judged):
    _commit(origin, {".github/workflows/ci.yml": WORKFLOW + "  lint: {runs-on: ubuntu-latest}\n"})
    _commit(origin, {".ndf/project.json": _settings(analysis={"written": {"test": "y"}})})
    assert judged()[0] == 0


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({".github/workflows/ci.yml": WORKFLOW + "  lint: {runs-on: ubuntu-latest}\n"}, ".github/workflows/ci.yml"),
        ({"package.json": json.dumps({"scripts": {"test:e2e": "x"}})}, "package.json"),
        ({".ndf/project.json": json.dumps({"version": 1})}, "解析が書いた設定ではない"),
    ],
)
def test_changes_that_cannot_be_judged_are_unknown_with_a_reason(origin, judged, changes, reason):
    _commit(origin, changes)
    code, kinds, reasons = judged()
    assert (code, kinds) == (1, {"unknown"}) and reason in reasons


def test_uncommitted_settings_are_unknown(judged):
    code, kinds, reasons = judged(edit=_settings(ci={"required_checks": []}))
    assert (code, kinds) == (1, {"unknown"}) and "コミットされていない" in reasons


def test_a_shallow_clone_is_unknown(judged):
    code, kinds, reasons = judged("--depth", "1")
    assert (code, kinds) == (1, {"unknown"}) and "履歴が浅く" in reasons


def test_a_shallow_clone_with_a_missing_job_is_stale(origin, judged):
    _commit(origin, {".github/workflows/ci.yml": None})
    assert judged("--depth", "1")[:2] == (3, {"stale"})


def test_a_single_branch_clone_does_not_call_the_other_branch_missing(origin, judged):
    _git(origin, "branch", "develop")
    _commit(origin, {".ndf/project.json": _settings(branch_strategy=DEVELOP)})
    code, kinds, reasons = judged("--single-branch")
    assert (code, kinds) == (1, {"unknown"}) and "develop" in reasons
