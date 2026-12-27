"""確かめ用の偽の世界（#7402）の、偽の GitHub と偽の claude。NDF は起動せず、Git は一時のリポジトリで本物を使う。"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import verify_world as world  # noqa: E402

PULLS = 'query($owner: String!) { repository(owner: $owner) { a0: pullRequests(headRefName: "run/1", first: 5) { nodes { number state headRefOid } } } }'


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """作り終えた偽の世界。導入済みの NDF は見ない。"""
    monkeypatch.setattr(world, "installed_ndf", lambda: tmp_path / "ndf")
    made = tmp_path / "world"
    made.mkdir()
    for name in world.FOLDERS:
        (made / name).mkdir()
    world.build_world(made, world.build_env(made, 0), seconds=0)
    return made


def _branch_with_file(root: Path, branch: str, name: str) -> None:
    """origin に、`name` を足したブランチを push する。"""
    env = world.build_env(root, 0)
    (root / "sandbox" / name).write_text("hello\n", encoding="utf-8")
    for args in (("switch", "-c", branch), ("add", name), ("commit", "-m", "add"), ("push", "origin", branch)):
        world.subprocess.run(["git", *args], cwd=root / "sandbox", env=env, check=True, capture_output=True)


def test_PR_を出してマージすると_origin_の_main_に変更が入り_Issue_が閉じる(root: Path) -> None:
    hub = world.Hub(root)
    _branch_with_file(root, "run/1", "greeting.txt")
    assert hub.answer("POST", "/graphql", {"query": PULLS}) == (200, {"data": {"repository": {"a0": {"nodes": []}}}})

    hub.answer("POST", f"{world.API}/pulls", {"head": "run/1", "base": "main", "title": "題", "body": "Closes #1"})
    head = hub.git("rev-parse", "run/1")
    found = hub.answer("POST", "/graphql", {"query": PULLS})[1]["data"]["repository"]["a0"]["nodes"]
    assert found == [{"number": 2, "state": "OPEN", "headRefOid": head}]

    assert hub.answer("PUT", f"{world.API}/pulls/2/merge", {"sha": head})[1]["merged"]
    assert "greeting.txt" in hub.git("ls-tree", "--name-only", "main").splitlines()
    assert hub.answer("GET", f"{world.API}/issues?state=open", {}) == (200, [])


def test_知らない要求は_黙って通さず_404_で断る(root: Path) -> None:
    assert world.Hub(root).answer("GET", "/repos/someone/else/issues/1", {})[0] == 404


def test_世界の環境変数に_今の環境のトークンや設定を引き継がない(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GH_TOKEN", "real")
    monkeypatch.setenv("NDF_SHARED_CONFIG_DIR", "/real")
    env = world.build_env(root, 1)
    assert env["GH_TOKEN"] != "real" and "NDF_SHARED_CONFIG_DIR" not in env
    assert all(env[name].startswith(str(root)) for name in ("HOME", "XDG_STATE_HOME", "CLAUDE_CONFIG_DIR", "TMUX_TMPDIR"))


SCHEMA: dict[str, Any] = {
    "$id": "answer",
    "type": "object",
    "required": ["title", "blocked", "rows", "kind"],
    "properties": {
        "title": {"type": "string", "minLength": 1},
        "blocked": {"type": ["string", "null"]},
        "rows": {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 3}},
        "kind": {"enum": ["fix", "docs"]},
        "extra": {"type": "string"},
    },
}


def _ask(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], seconds: float = 0.01) -> dict[str, Any]:
    monkeypatch.setattr("sys.stdin", io.StringIO("頼むこと"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(root / "claude/ndf/accounts/work1"))
    monkeypatch.chdir(root / "sandbox")
    args = ["-p", "--session-id", "s1", "--tools", "Read,Write", "--json-schema", json.dumps(SCHEMA)]
    assert world.fake_claude(root, seconds, args) == 0
    return json.loads(capsys.readouterr().out)["structured_output"]


def test_偽の_claude_は_projects_がリンク切れでも_本物と同じく記録を書けないまま回答する(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    projects = root / "claude/ndf/accounts/work1/projects"
    assert projects.is_symlink() and not projects.exists()
    assert _ask(root, monkeypatch, capsys) == {"title": "確かめ", "blocked": None, "rows": [3], "kind": "fix"}
    assert not projects.exists() and (root / "sandbox/greeting.txt").exists()


def test_偽の_claude_は_projects_が共有を指せば_会話の記録を伸ばす(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    projects = root / "claude/ndf/accounts/work1/projects"
    projects.unlink()
    projects.symlink_to(root / "claude/projects")
    (root / "claude/projects").mkdir()
    _ask(root, monkeypatch, capsys)
    [talk] = (root / "claude/projects").rglob("*.jsonl")
    assert os.path.getsize(talk) > 0
