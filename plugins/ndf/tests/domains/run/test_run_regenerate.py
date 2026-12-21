"""マージ先との衝突が生成物だけなら、AI を呼ばずに生成のコマンドで作り直す（#6067）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Optional

import pytest
from ndf.domains.run.outside import Answer, Behind

from .conftest import git
from .test_run import Fake, drive

INDEX = "cat words/*.txt > index.md"


class Generated(Fake):
    """AI は語を 1 つ足し、索引を作り直す。最初のマージの前に、マージ先にも別の語が入って索引が衝突する。"""

    def __init__(self, main: Path, other: Path, base_files: Optional[dict[str, str]] = None):
        super().__init__(main)
        self.other, self.base_files = other, base_files or {}
        self.merge_errors = [Behind("衝突")]

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        answer = super().ask(prompt, worktree, step, env)
        (worktree / "words/mine.txt").write_text("mine\n")
        subprocess.run(INDEX, shell=True, cwd=worktree, check=True)
        return answer

    def command(self, command: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Optional[str]:
        if command == "lint":
            return super().command(command, worktree, seconds, env)
        self.calls.append(command)
        return None if subprocess.run(command, shell=True, cwd=worktree).returncode == 0 else "生成の誤り"

    def merge(self, *args: object, **kwargs: object) -> None:
        if self.merge_errors:
            (self.other / "words/other.txt").write_text("other\n")
            subprocess.run(INDEX, shell=True, cwd=self.other, check=True)
            for name, text in self.base_files.items():
                (self.other / name).write_text(text)
            git(self.other, "add", "-A")
            git(self.other, "commit", "-m", "別の変更")
            git(self.other, "push")
        super().merge(*args, **kwargs)  # type: ignore[arg-type]


@pytest.fixture
def other(repo: Path, tmp_path: Path) -> Path:
    """索引を生成物とする設定を持つリポジトリの、別の clone。"""
    place = tmp_path / "other"
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(place))
    _declare(place, INDEX)
    (place / "words").mkdir()
    (place / "words/first.txt").write_text("first\n")
    (place / "index.md").write_text("first\n")
    git(place, "add", "-A")
    git(place, "commit", "-m", "索引")
    git(place, "push")
    git(repo, "pull")
    return place


def _declare(place: Path, command: str) -> None:
    path = place / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "workflow": {"regenerate": [{"paths": ["index.md"], "command": command}]}}))


def _pushed(tmp_path: Path, name: str) -> str:
    return git(tmp_path / "origin.git", "show", f"main:{name}")


def _merge_branch(outside: Generated, tmp_path: Path) -> None:
    """マージした先頭を origin の main へ進める（GitHub のマージの代わり）。"""
    git(tmp_path / "origin.git", "update-ref", "refs/heads/main", outside.heads[-1])


def test_生成物だけの衝突は_AI_を呼ばずに作り直してマージする(repo: Path, other: Path, tmp_path: Path) -> None:
    outside = Generated(repo, other)
    data = drive(repo, outside)
    assert (data["status"], data["conflicts"]) == ("done", 0)
    assert outside.calls == ["ask", "check", "pr", "merge", INDEX, "check", "merge", "close"]  # 作り直した後も、push の前に検査を通す
    assert "resolve" not in [t["step"] for t in data["times"]]
    _merge_branch(outside, tmp_path)
    assert _pushed(tmp_path, "index.md") == "first\nmine\nother\n"  # 両方の語が入り、マーカーは残らない


def test_ほかのファイルも衝突したら_AI_に解かせ_生成のコマンドを知らせる(repo: Path, other: Path) -> None:
    outside = Generated(repo, other, {"a.txt": "other\n"})
    data = drive(repo, outside)
    assert (data["status"], data["conflicts"]) == ("done", 1)
    assert outside.calls == ["ask", "check", "pr", "merge", "ask", "check", "merge", "close"]
    assert f"- {INDEX}" in outside.prompts[1]
    assert [row["files"] for row in data["conflicted"]] == [["a.txt", "index.md"]]  # 衝突しやすい文書を選ぶ材料に残す（#6837）


def test_マージ先が生成物を消していても作り直す(repo: Path, other: Path, tmp_path: Path) -> None:
    class Dropped(Generated):
        def merge(self, *args: object, **kwargs: object) -> None:
            if self.merge_errors:
                git(self.other, "rm", "index.md")
                git(self.other, "commit", "-m", "索引を消す")
                git(self.other, "push")
            Fake.merge(self, *args, **kwargs)  # type: ignore[arg-type]

    outside = Dropped(repo, other)
    assert drive(repo, outside)["conflicts"] == 0
    _merge_branch(outside, tmp_path)
    assert _pushed(tmp_path, "index.md") == "first\nmine\n"


def test_生成のコマンドが落ちたら_マーカーを戻して_AI_に渡す(repo: Path, other: Path) -> None:
    _declare(other, "false")
    git(other, "commit", "-am", "壊れた生成")
    git(other, "push")
    seen: list[str] = []

    class Broken(Generated):
        def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
            seen.append((worktree / "index.md").read_text())
            return super().ask(prompt, worktree, step, env)

    outside = Broken(repo, other)
    data = drive(repo, outside)
    assert (data["status"], data["conflicts"]) == ("done", 1)
    assert "生成の誤り" in outside.prompts[1]
    assert "<<<<<<<" in seen[1]
