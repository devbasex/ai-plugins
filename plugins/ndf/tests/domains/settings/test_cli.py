"""サブコマンド `ndf settings migrate`: 差分を示す実行と承認した差分を書く実行（#3613・#4882）。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import git_sandbox
import pytest
from strategy_fixture import section
from ndf import contracts
from ndf.contracts import exit_codes, result
from ndf.core import settings as core
from ndf.domains.settings import cli, migration


# 無くした項目（#4882 の changelog）を持つリリースの設定
RELEASE = {"version": 1, "changelog": "CHANGELOG.md", "undistributed": ["docs/"]}


def _repo(tmp_path: Path, indent: int = 2) -> Path:
    (tmp_path / ".ndf").mkdir(parents=True)
    (tmp_path / ".ndf" / "release.json").write_text(json.dumps(RELEASE, indent=indent, ensure_ascii=False) + "\n", encoding="utf-8")
    return tmp_path


def _bytes(root: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted((root / ".ndf").glob("*.json"))}


def _read(root: Path, name: str) -> dict[str, Any]:
    return json.loads((root / ".ndf" / name).read_text(encoding="utf-8"))


def test_plan_shows_the_diff_without_writing(tmp_path: Path):
    root = _repo(tmp_path)
    before = _bytes(root)
    got = migration.plan(root)
    assert result.errors(got) == []
    assert got["status"] == "gate" and [i["file"] for i in got["items"]] == ["release"]
    digest = got["metrics"]["digest"]
    assert len(digest) == 64 and got["routes"]["approved"]["argv"][-2:] == ["--apply", digest]
    assert _bytes(root) == before
    assert migration.plan(root)["metrics"]["digest"] == digest


def test_apply_with_the_shown_digest_writes_the_change_once(tmp_path: Path):
    root = _repo(tmp_path)
    got = migration.apply(root, migration.plan(root)["metrics"]["digest"])
    assert got["status"] == "ok" and result.errors(got) == []
    release = _read(root, "release.json")
    assert release == {"version": 1, "undistributed": ["docs/"]}
    assert contracts.schema_errors(release, contracts.schema_path("ndf-settings/release")) == []
    assert (root / ".ndf" / "release.json").read_text(encoding="utf-8").endswith("}\n")
    again = migration.plan(root)
    assert again["status"] == "ok" and again["items"] == []


def test_apply_refuses_when_the_settings_changed_after_the_diff(tmp_path: Path):
    root = _repo(tmp_path)
    digest = migration.plan(root)["metrics"]["digest"]
    data = _read(root, "release.json")
    data["changelog"] = "docs/CHANGELOG.md"
    (root / ".ndf" / "release.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    before = _bytes(root)
    got = migration.apply(root, digest)
    assert got["status"] == "stopped" and got["cause"]["kind"] == "refused"
    assert _bytes(root) == before


def test_apply_refuses_an_empty_diff_and_schema_errors(tmp_path: Path):
    (tmp_path / ".ndf").mkdir()
    assert migration.plan(tmp_path)["status"] == "ok"
    assert migration.apply(tmp_path, "0" * 64)["cause"]["kind"] == "refused"
    root = _repo(tmp_path / "r")
    data = _read(root, "release.json")
    data["undistributed"] = 7
    (root / ".ndf" / "release.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    before = _bytes(root)
    got = migration.apply(root, migration.plan(root)["metrics"]["digest"])
    assert got["cause"]["kind"] == "refused" and "スキーマ" in got["summary"]
    assert _bytes(root) == before


def test_plan_reports_reindent_and_unreadable_settings(tmp_path: Path):
    items = {i["file"]: i for i in migration.plan(_repo(tmp_path / "a", indent=4))["items"]}
    assert items["release"]["reindent"] is True
    root = _repo(tmp_path / "b")
    assert {i["file"]: i for i in migration.plan(root)["items"]}["release"]["reindent"] is False
    (root / ".ndf" / "release.json").write_text("{broken", encoding="utf-8")
    got = migration.plan(root)
    assert got["status"] == "stopped" and got["cause"]["kind"] == "invalid" and got["items"] == []


def test_main_checks_the_arguments(tmp_path: Path, capsys):
    root = _repo(tmp_path)
    assert cli.main(["migrate", "--root", str(root)]) == exit_codes.first_code(result.GATE)
    assert cli.main(["migrate", "--root", str(tmp_path / "none")]) == 0
    assert cli.main(["migrate", "--root", str(root), "--apply", "a" * 63]) == 2
    assert cli.main(["migrate", "--root", str(root), "--apply", "A" * 64]) == 2
    with pytest.raises(SystemExit):
        cli.main(["migrate"])


def _changelog_repo(tmp_path: Path, released: dict[str, str]) -> Path:
    """無くした 3 つの項目（#4882）を持つ設定を置いたリポジトリ。`released` は指示書の設定の読み方。"""
    project = {"version": 1, "branch_strategy": section("plugin")}
    project["branch_strategy"]["release"]["changelog_heading"] = "## [{version}] - {date}"
    files = {
        "release": {"version": 1, "changelog": "docs/CL.md", "undistributed": ["docs/"]},
        "project": project,
        "instructions": {"version": 1, "files": ["AGENTS.md"], "released": released},
    }
    (tmp_path / ".ndf").mkdir(parents=True)
    for name, data in files.items():
        (tmp_path / ".ndf" / f"{name}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return tmp_path


def test_issue_4882_migrate_removes_the_changelog_settings(tmp_path: Path):
    """受け入れ条件 14: 消す差分を示し、適用した後の設定はスキーマに合う。"""
    root = _changelog_repo(tmp_path, {"source": "changelog", "path": "CHANGELOG.md", "pattern": "^## (?P<version>.+)$"})
    shown = migration.plan(root)
    assert shown["status"] == "gate" and result.errors(shown) == []
    assert {i["file"]: [(op["op"], op["path"]) for op in i["patch"] if op["op"] != "test"] for i in shown["items"]} == {
        "release": [("remove", "/changelog")],
        "project": [("remove", "/branch_strategy/release/changelog_heading")],
        "instructions": [("remove", "/released")],
    }
    got = migration.apply(root, shown["metrics"]["digest"])
    assert got["status"] == "ok" and result.errors(got) == []
    assert _read(root, "release.json") == {"version": 1, "undistributed": ["docs/"]}
    assert _read(root, "project.json") == {"version": 1, "branch_strategy": section("plugin")}
    assert _read(root, "instructions.json") == {"version": 1, "files": ["AGENTS.md"]}
    for name in ("release", "project", "instructions"):
        assert contracts.schema_errors(_read(root, f"{name}.json"), contracts.schema_path(f"ndf-settings/{name}")) == []
    assert migration.plan(root)["items"] == []


def test_issue_4882_migrate_keeps_released_read_from_tags(tmp_path: Path):
    released = {"source": "tags", "pattern": "^v(?P<version>.+)$"}
    root = _changelog_repo(tmp_path, released)
    shown = migration.plan(root)
    assert [i["file"] for i in shown["items"]] == ["project", "release"]
    assert migration.apply(root, shown["metrics"]["digest"])["status"] == "ok"
    assert _read(root, "instructions.json")["released"] == released


def _out(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    code = cli.main(list(argv))
    got = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert result.errors(got, code) == []
    return got


def test_list_and_get_return_the_value_the_scope_and_the_unused_values(tmp_path: Path, monkeypatch, capsys):
    root, folder = tmp_path / "repo", tmp_path / "config" / "ndf" / "settings"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q")
    for path, data in (
        (
            folder / "user.json",
            {
                "relay": {"context_limit": 300000},
                "project": {"phase": "initial"},
                "later": 1,
                "release": {"queue": {"trusted_authors": ["bot"]}},
            },
        ),
        (folder / "pc.json", {"copied": {"from": "pc"}, "relay": {"context_limit": 250000}}),
        (root / ".ndf" / "settings.json", {"relay": {"context_limit": 400000}}),
        (root / ".ndf" / "worktree.json", {"disk": {"free_floor_gib": 10}}),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": 1, **data}), encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("NDF_CONTEXT_LIMIT", raising=False)

    got = _out(capsys, "get", "relay.context_limit", "--root", str(root))["items"][0]
    assert (got["value"], got["scope"], got["path"], got["pending"]) == (250000, "pc", str(folder / "pc.json"), False)
    assert [(u["scope"], u["value"], u["reason"]) for u in got["unused"]] == [
        ("repo", 400000, "larger"),
        ("user", 300000, "larger"),
        ("default", 450000, "overridden"),
    ]

    listed = _out(capsys, "list", "--root", str(root))
    rows = {i["key"]: i for i in listed["items"]}
    assert rows["relay.context_limit"] == got
    assert (rows["worktree.disk.free_floor_gib"]["value"], rows["worktree.disk.free_floor_gib"]["scope"]) == (10, "repo")
    assert rows["project.phase"]["unused"][0]["reason"] == "scope_not_allowed"
    assert rows["later"]["reason"] == "unknown_key"
    assert rows["release.queue.trusted_authors"]["reason"] == "unknown_key"  # やめた設定（#6134）
    assert listed["metrics"]["copied"] == {"pc": {"from": "pc"}} and set(listed["metrics"]["revisions"]) == {"user", "pc", "repo"}

    only = _out(capsys, "list", "--scope", "pc", "--root", str(root))["items"]
    assert [(i["key"], i["value"]) for i in only] == [("relay.context_limit", 250000)]
    assert _out(capsys, "get", "no.such.key", "--root", str(root))["cause"]["kind"] == "invalid"


def test_outside_a_repository_the_repository_settings_are_not_read(tmp_path: Path, capsys):
    _repo(tmp_path)
    listed = _out(capsys, "list", "--root", str(tmp_path))
    assert "repo" not in listed["metrics"]["revisions"]


def test_schema_returns_every_key_with_what_a_screen_needs(capsys):
    rows = {i["key"]: i for i in _out(capsys, "schema")["items"]}
    limit = rows["relay.context_limit"]
    assert (limit["type"], limit["minimum"], limit["default"], limit["unit"], limit["env"]) == (
        "integer",
        1,
        450000,
        "token",
        "NDF_CONTEXT_LIMIT",
    )
    assert limit["description"] and limit["description_en"]
    assert not rows["release.steps"]["settable"] and not rows["project.branch_strategy"]["settable"]
    assert rows["review.fixer_sessions"]["settable"] and rows["review.fixer_sessions"]["scopes"] == ["repo"]


def test_issue_7563_schema_narrows_to_one_key_or_one_section(capsys):
    every = _out(capsys, "schema")["items"]
    assert [i["key"] for i in every] == list(core.definitions())
    assert _out(capsys, "schema", "queue.concurrency")["items"] == [i for i in every if i["key"] == "queue.concurrency"]
    assert _out(capsys, "schema", "queue")["items"] == [i for i in every if i["key"].startswith("queue.")]


def test_issue_7649_schema_はブランチ戦略の下のキーの困りごとと値の意味と書くコマンドを返す(capsys):
    (via,) = _out(capsys, "schema", "project.branch_strategy.approval.via")["items"]
    assert via["enum"] == list(via["choices"]) and via["trouble"]
    assert (via["writer"], via["settable"], via["class"]) == ("ndf project branch-strategy", False, "guard")
    environments = {i["key"] for i in _out(capsys, "schema", "project.branch_strategy.deploy_environments")["items"]}
    assert "project.branch_strategy.deploy_environments[].approval" in environments
    assert "project.branch_strategy.release_strategy" not in core.definitions()  # 説明だけの注釈は、別のキーに分けない


@pytest.mark.parametrize("argv", [("get",), ("set", "1", "--scope", "repo"), ("unset", "--scope", "repo"), ("schema",)])
@pytest.mark.parametrize(
    ("wrong", "near"),
    [("queue.concurency", "queue.concurrency"), ("quene.concurrency", "queue.concurrency"), ("queue.zzz", "queue."), ("zzz", "")],
)
def test_issue_7563_an_unknown_key_guides_to_near_keys_and_a_narrowed_schema(tmp_path: Path, monkeypatch, capsys, argv, wrong, near):
    git_sandbox.sh(tmp_path, "init", "-q")
    monkeypatch.chdir(tmp_path)
    stopped = _out(capsys, argv[0], wrong, *argv[1:])
    assert stopped["cause"]["kind"] == "invalid"
    names = [key for key in core.definitions() if key in stopped["summary"]]
    assert names and any(key.startswith(near) for key in names)
    commands = re.findall(r"`ndf settings (schema \S+)`", stopped["summary"])
    assert len(commands) == 2
    for command in commands:
        narrowed = _out(capsys, *command.split())
        assert narrowed["status"] == "ok" and 0 < len(narrowed["items"]) < len(core.definitions())
