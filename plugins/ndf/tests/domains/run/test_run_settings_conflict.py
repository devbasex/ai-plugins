"""`ndf run` の、`.ndf/` の設定のファイルがマージ先と衝突したとき（#8105）: 衝突マーカーの残る設定を読まずに AI に解かせ、
解いた後の検査は解いた設定で流し、解いた後も壊れていれば直す工程へ渡す。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

from ndf.domains.run.outside import Answer, Behind, Failed

from .conftest import git
from .test_run import Fake, drive

GLOSSARY = {"source": "words.json", "document": "docs/words.md", "terms_dir": "words"}


def _project(command: str, **more: object) -> str:
    return json.dumps({"test": {"suites": [{"name": "l", "kind": "lint", "command": command}]}, **more})


def _glossary(name: str) -> str:
    return json.dumps({**GLOSSARY, "note": name})


class Colliding(Fake):
    """実装の AI が設定のファイル `path` を `text("mine")` に変える間に、マージ先が `text("theirs")` に変える。

    その後の AI は、呼ばれるたびに `fixes` の先頭の中身をファイルに書く（例外なら上げる）。尽きたら変えない。"""

    def __init__(self, main: Path, other: Path, path: str, text: Callable[[str], str], fixes: list[Any]):
        super().__init__(main)
        self.other, self.path, self.text, self.fixes = other, path, text, fixes
        self.seen: list[str] = []  # 衝突を解くか失敗を直す AI が呼ばれた時点の、ファイルの中身
        self.commands: list[str] = []
        self.merge_errors = [Behind("衝突")]

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        answer = super().ask(prompt, worktree, step, env)
        if len(self.prompts) == 1:
            (worktree / self.path).write_text(self.text("mine"))
            (self.other / self.path).write_text(self.text("theirs"))
            git(self.other, "commit", "-am", "マージ先の設定")
            git(self.other, "push")
            return answer
        self.seen.append((worktree / self.path).read_text())
        fix = self.fixes.pop(0) if self.fixes else None
        if isinstance(fix, Exception):
            raise fix
        if fix is not None:
            (worktree / self.path).write_text(fix)
        return answer

    def command(self, command: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Optional[str]:
        self.commands.append(command)
        return super().command(command, worktree, seconds, env)


@pytest.fixture
def other(repo: Path, tmp_path: Path) -> Path:
    """用語集の設定もあるリポジトリの、別の clone。"""
    place = tmp_path / "other"
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(place))
    (place / ".ndf/glossary.json").write_text(_glossary("始め"))
    (place / "words.json").write_text(json.dumps({"contexts": [{"id": "c", "name": "c"}], "terms": []}))
    git(place, "add", "-A")
    git(place, "commit", "-m", "用語集")
    git(place, "push")
    git(repo, "pull")
    return place


def _assembled(repo: Path, other: Path) -> None:
    (other / ".ndf/project.json").write_text(_project("lint", workflow={"assembled_docs": "release"}))
    git(other, "commit", "-am", "まとめの文書を版上げで組み立てる")
    git(other, "push")
    git(repo, "pull")


def test_project_json_の衝突は_作業ブランチの先頭の設定で_AI_に解かせ_解いた後の_suite_で検査する(repo: Path, other: Path) -> None:
    outside = Colliding(repo, other, ".ndf/project.json", _project, [_project("both")])
    data = drive(repo, outside)
    assert (data["status"], data["conflicts"], data["repairs"]) == ("done", 1, 0), data.get("reason")
    assert "<<<<<<<" in outside.seen[0]
    assert "- mine\n" in outside.prompts[1]
    assert outside.commands == ["mine", "both"]


@pytest.mark.parametrize("assembled", [False, True])
def test_用語集の設定の衝突も_AI_に解かせる(repo: Path, other: Path, assembled: bool) -> None:
    if assembled:
        _assembled(repo, other)
    outside = Colliding(repo, other, ".ndf/glossary.json", _glossary, [_glossary("both")])
    data = drive(repo, outside)
    assert (data["status"], data["conflicts"]) == ("done", 1), data.get("reason")
    assert "<<<<<<<" in outside.seen[0]
    assert "words.json" in outside.prompts[1]


@pytest.mark.parametrize(("path", "text"), [(".ndf/project.json", _project), (".ndf/glossary.json", _glossary)])
def test_解いた後も設定が壊れていれば_検査の失敗として理由を添えて直す工程へ渡す(
    repo: Path, other: Path, path: str, text: Callable[[str], str]
) -> None:
    outside = Colliding(repo, other, path, text, ["{壊れた", text("both")])
    data = drive(repo, outside)
    assert (data["status"], data["conflicts"], data["repairs"]) == ("done", 1, 1), data.get("reason")
    assert outside.seen[1] == "{壊れた"
    assert "JSON として読めない" in outside.prompts[2] and f"{path}: " in outside.prompts[2]
    assert outside.commands[1:] == (["both"] if path.endswith("project.json") else ["lint"])


@pytest.mark.parametrize(("path", "text"), [(".ndf/project.json", _project), (".ndf/glossary.json", _glossary)])
def test_衝突を解く途中で止まっても_流し直すと続きから解く(repo: Path, other: Path, path: str, text: Callable[[str], str]) -> None:
    _assembled(repo, other)
    outside = Colliding(repo, other, path, text, [Failed("AI が落ちた"), text("both")])
    assert drive(repo, outside)["status"] == "stopped"
    outside.merge_errors = [Behind("衝突")]
    data = drive(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert "<<<<<<<" in outside.seen[1]


def _source(name: str) -> str:
    return json.dumps({"contexts": [{"id": "c", "name": name}], "terms": []})


@pytest.mark.parametrize("assembled", [False, True])
def test_用語集の元データの衝突も_AI_に解かせて続きへ進む(repo: Path, other: Path, assembled: bool) -> None:
    if assembled:
        _assembled(repo, other)
    outside = Colliding(repo, other, "words.json", _source, [_source("both")])
    data = drive(repo, outside)
    assert (data["status"], data["conflicts"], data["repairs"]) == ("done", 1, 0), data.get("reason")
    assert "<<<<<<<" in outside.seen[0]


@pytest.mark.parametrize("assembled", [False, True])
def test_衝突を解いた後の用語集の元データが読めなければ_理由を添えて直す工程へ渡す(repo: Path, other: Path, assembled: bool) -> None:
    if assembled:
        _assembled(repo, other)
    outside = Colliding(repo, other, "words.json", _source, ["{壊れた", _source("both")])
    data = drive(repo, outside)
    assert (data["status"], data["conflicts"], data["repairs"]) == ("done", 1, 1), data.get("reason")
    assert outside.seen[1] == "{壊れた"
    assert "用語集の元データが読めない" in outside.prompts[2] and "words.json" in outside.prompts[2]


def test_衝突していない用語集の元データが壊れていれば_AI_を呼ばずに理由を出して止まる(repo: Path, other: Path) -> None:
    (other / "words.json").write_text("{壊れた")
    _assembled(repo, other)
    outside = Fake(repo)
    data = drive(repo, outside)
    assert data["status"] == "stopped"
    assert "読むためのまとめの文書を組み立てられない" in data["reason"] and "words.json" in data["reason"]
    assert outside.prompts == []


def test_ほかのファイルの衝突を解く間に_用語集の元データが壊れていれば止まる(repo: Path, other: Path) -> None:
    _assembled(repo, other)
    outside = Colliding(repo, other, ".ndf/project.json", lambda name: _project(name, workflow={"assembled_docs": "release"}), [])
    (other / "words.json").write_text("{壊れた")  # マージ先が壊し、衝突せずに入る
    data = drive(repo, outside)
    assert data["status"] == "stopped"
    assert "読むためのまとめの文書を組み立てられない" in data["reason"]
    assert outside.seen == []
