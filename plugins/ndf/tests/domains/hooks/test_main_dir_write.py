"""メインディレクトリへの書き込みの guard（#5059）: 書き込み先がメインディレクトリの許可パスの外なら案内し、止めない。

10 系の `hook_lib/worktree.py` と同じく、Write・Edit・MultiEdit・NotebookEdit・apply_patch・Bash の書き込みに当てる。
worktree の中・許可パス（issues/ docs/ ほか）・worktree の設定の無いリポジトリでは何も出さない。
"""

from __future__ import annotations

import json
import subprocess

import pytest

from ._hooks import bash, call_entry, sample

GIT = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t"]


def _git(cwd, *args):
    subprocess.run([*GIT, "-C", str(cwd), *args], check=True, capture_output=True)


@pytest.fixture
def main_repo(tmp_path):
    """worktree の設定（`.ndf/worktree.json`）を持つメインディレクトリ。追跡ファイル README.md を持つ。"""
    root = (tmp_path / "repo").resolve()
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / ".ndf").mkdir()
    (root / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1}), encoding="utf-8")
    (root / "README.md").write_text("x\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _tool(cwd, tool, **tool_input):
    return sample("claude", "PreToolUse", cwd, tool_name=tool, tool_input=tool_input)


def _context(out):
    """案内の文。止めていないことも確かめる。"""
    assert out is not None
    spec = out["hookSpecificOutput"]
    assert "permissionDecision" not in spec
    return spec["additionalContext"]


def test_write_to_a_tracked_file_in_the_main_directory_is_advised(main_repo):
    got = _context(call_entry("claude", "PreToolUse", _tool(main_repo, "Write", file_path=str(main_repo / "README.md"), content="y")))
    assert "メインディレクトリ" in got and "README.md" in got


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Edit", {"file_path": "README.md", "old_string": "x", "new_string": "y"}),
        ("MultiEdit", {"file_path": "src/a.py", "edits": []}),
        ("NotebookEdit", {"notebook_path": "nb.ipynb", "new_source": ""}),
        ("apply_patch", {"command": "*** Begin Patch\n*** Update File: src/a.py\n*** End Patch\n"}),
    ],
)
def test_each_write_tool_is_advised(main_repo, tool, tool_input):
    assert "メインディレクトリ" in _context(call_entry("claude", "PreToolUse", _tool(main_repo, tool, **tool_input)))


def test_shell_redirect_into_the_main_directory_is_advised(main_repo):
    assert "README.md" in _context(call_entry("claude", "PreToolUse", bash(main_repo, "echo y > README.md")))


def test_unreadable_shell_is_advised_without_judging(main_repo):
    assert "構文を読み切れない" in _context(call_entry("claude", "PreToolUse", bash(main_repo, "echo $(( > README.md")))


@pytest.mark.parametrize(
    "target",
    ["docs/a.md", "issues/a.md", ".ndf/x.json", ".gitignore", ".worktrees/b/README.md", "../outside.txt"],
)
def test_allowed_paths_get_nothing(main_repo, target):
    assert call_entry("claude", "PreToolUse", _tool(main_repo, "Write", file_path=target, content="y")) is None


def test_shell_without_writes_gets_nothing(main_repo):
    assert call_entry("claude", "PreToolUse", bash(main_repo, "cat README.md && git status")) is None


def test_inside_a_worktree_gets_nothing(main_repo):
    tree = main_repo / ".worktrees" / "feature"
    _git(main_repo, "worktree", "add", "-q", "-b", "feature", str(tree))
    assert call_entry("claude", "PreToolUse", _tool(tree, "Write", file_path=str(tree / "README.md"), content="y")) is None
    assert call_entry("claude", "PreToolUse", bash(tree, "echo y > README.md")) is None


def test_allow_paths_from_the_settings_replace_the_default(main_repo):
    (main_repo / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1, "guard": {"allow_paths": ["src/"]}}), encoding="utf-8")
    assert call_entry("claude", "PreToolUse", _tool(main_repo, "Write", file_path="src/a.py", content="y")) is None
    assert "docs/a.md" in _context(call_entry("claude", "PreToolUse", _tool(main_repo, "Write", file_path="docs/a.md", content="y")))


def test_repository_without_worktree_settings_gets_nothing(main_repo):
    (main_repo / ".ndf" / "worktree.json").unlink()
    assert call_entry("claude", "PreToolUse", _tool(main_repo, "Write", file_path="README.md", content="y")) is None


def test_outside_a_repository_gets_nothing(tmp_path):
    assert call_entry("claude", "PreToolUse", _tool(tmp_path, "Write", file_path="a.txt", content="y")) is None
