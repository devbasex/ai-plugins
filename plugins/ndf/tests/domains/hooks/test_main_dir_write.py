"""メインディレクトリへの書き込みの guard（#5059）: 書き込み先がメインディレクトリの許可パスの外なら案内し、止めない。

10 系の `hook_lib/worktree.py` と同じく、Write・Edit・MultiEdit・NotebookEdit・apply_patch・Bash の書き込みに当てる。
worktree の中・許可パス（issues/ docs/ ほか）・worktree の設定の無いリポジトリでは何も出さない。
"""

from __future__ import annotations

import json

import pytest

from ._hooks import bash, call_entry, sample, state_dir


@pytest.fixture
def main_repo(tmp_path):
    """worktree の設定（`.ndf/worktree.json`）を持つメインディレクトリ。

    位置の判定は `.git` を読むだけで git を起動しないので、`.git` はディレクトリを置くだけにする（コミットも作らない）。
    """
    root = (tmp_path / "repo").resolve()
    (root / ".git").mkdir(parents=True)
    (root / ".ndf").mkdir()
    (root / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1}), encoding="utf-8")
    (root / "README.md").write_text("x\n", encoding="utf-8")
    return root


def _linked_worktree(main, name):
    """`git worktree add` が作るのと同じ配置の linked worktree（管理領域の `commondir` と、worktree の `.git` のファイル）。"""
    admin = main / ".git" / "worktrees" / name
    admin.mkdir(parents=True)
    (admin / "commondir").write_text("../..\n", encoding="utf-8")
    tree = main / ".worktrees" / name
    tree.mkdir(parents=True)
    (tree / ".git").write_text(f"gitdir: {admin}\n", encoding="utf-8")
    return tree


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


@pytest.mark.parametrize("command", ["cat README.md && git status", "rg -n tee README.md", "grep -r 'cp' README.md"])
def test_shell_without_writes_gets_nothing(main_repo, command):
    assert call_entry("claude", "PreToolUse", bash(main_repo, command)) is None


def test_read_write_redirect_names_the_target(main_repo):
    assert "README.md" in _context(call_entry("claude", "PreToolUse", bash(main_repo, ": <> README.md")))


def test_write_through_a_symlink_to_the_main_directory_is_advised(main_repo, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(main_repo)
    got = _context(call_entry("claude", "PreToolUse", _tool(main_repo, "Write", file_path=str(link / "README.md"), content="y")))
    assert "README.md" in got


def test_same_target_is_advised_once_per_session(main_repo):
    edit = {"file_path": "README.md", "old_string": "x", "new_string": "y"}
    assert "README.md" in _context(call_entry("claude", "PreToolUse", _tool(main_repo, "Edit", **edit)))
    assert call_entry("claude", "PreToolUse", _tool(main_repo, "Edit", **edit)) is None
    assert "src/a.py" in _context(call_entry("claude", "PreToolUse", _tool(main_repo, "Write", file_path="src/a.py", content="y")))


def test_call_another_guard_denied_is_not_marked_as_advised(main_repo):
    out = call_entry("claude", "PreToolUse", bash(main_repo, "sleep 600; echo y > README.md"))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "README.md" in _context(call_entry("claude", "PreToolUse", _tool(main_repo, "Write", file_path="README.md", content="y")))


def test_targets_folded_into_a_count_are_advised_later(main_repo):
    command = "; ".join(f"echo > f{i}" for i in range(6))
    assert "ほか 1 件" in _context(call_entry("claude", "PreToolUse", bash(main_repo, command)))
    assert "f5" in _context(call_entry("claude", "PreToolUse", bash(main_repo, command)))


def test_long_paths_fit_the_injection_limit_and_the_rest_are_advised_later(main_repo):
    names = [f"{'d' * 60}/{'n' * 60}{i}.py" for i in range(5)]
    got = _context(call_entry("claude", "PreToolUse", bash(main_repo, "; ".join(f"echo > {n}" for n in names))))
    assert "全文:" not in got and "ほか" in got
    assert not list(state_dir().rglob("notes/*.md"))
    assert names[4] in _context(call_entry("claude", "PreToolUse", _tool(main_repo, "Write", file_path=names[4], content="y")))


def test_long_first_path_does_not_hide_a_short_one(main_repo):
    long_name = "x" * 361
    got = _context(call_entry("claude", "PreToolUse", bash(main_repo, f"echo > {long_name}; echo > README.md")))
    assert "README.md" in got and long_name not in got


def test_seen_targets_are_stored_as_digests(main_repo):
    name = "顧客\udcff.md"
    assert name in _context(call_entry("claude", "PreToolUse", _tool(main_repo, "Write", file_path=name, content="y")))
    text = "".join(p.read_text(encoding="utf-8") for p in (state_dir() / "hooks" / "sessions").glob("*.json"))
    assert "seen" in text and "顧客" not in text and str(main_repo) not in text


@pytest.mark.parametrize("settings", [{"version": 2}, {"version": 1, "base_branch": "main"}])
def test_settings_the_cli_refuses_get_nothing(main_repo, settings):
    (main_repo / ".ndf" / "worktree.json").write_text(json.dumps(settings), encoding="utf-8")
    assert call_entry("claude", "PreToolUse", _tool(main_repo, "Write", file_path="README.md", content="y")) is None


def test_inside_a_worktree_gets_nothing(main_repo):
    tree = _linked_worktree(main_repo, "feature")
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
