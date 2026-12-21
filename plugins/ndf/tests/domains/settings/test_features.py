"""フィーチャートグル（設定の区分 `features`。#6708）: スキーマに見本のフラグを 1 つ足して、`ndf settings` と `feature()` を確かめる。"""

from __future__ import annotations

import copy
import io
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import git_sandbox
import pytest

from ndf.contracts import result
from ndf.core import settings as core
from ndf.domains.settings import cli

KEY, ENV = "features.issue_digest", "NDF_FEATURE_ISSUE_DIGEST"
FLAG = {
    "type": "boolean",
    "default": False,
    "description": "変更の要約を Issue に書く工程を通るか",
    "x-ndf": {
        "scopes": ["user", "pc", "repo", "local", "launch"],
        "merge": "min",
        "since": "12.5.0",
        "on_since": None,
        "issue": 7001,
        "description_en": "Whether a change digest is written to the issue",
    },
}


def _forget() -> None:
    core._declared.cache_clear()
    core.definitions.cache_clear()


@pytest.fixture
def flag(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """スキーマに足した見本のフラグ。"""
    read, added = core._read_contract, copy.deepcopy(FLAG)

    def with_flag(rel: str) -> Any:
        data = read(rel)
        if rel == "schemas/ndf-settings/scoped-settings.schema":
            data["properties"]["features"]["properties"]["issue_digest"] = added
        return data

    monkeypatch.setattr(core, "_read_contract", with_flag)
    _forget()
    yield added
    _forget()


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """空のリポジトリ。設定の保存先も一時のディレクトリにする。"""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv(ENV, raising=False)
    found = tmp_path / "repo"
    (found / ".ndf").mkdir(parents=True)
    git_sandbox.sh(found, "init", "-q")
    return found


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    code = cli.main(list(argv))
    got = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert result.errors(got, code) == []
    return got


def _receive(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], features: dict[str, Any]) -> dict[str, Any]:
    raw = json.dumps({"version": 1, "features": features}).encode("utf-8")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    return _run(capsys, "receive", "--scope", "user")


def _get(capsys: pytest.CaptureFixture[str], root: Path) -> dict[str, Any]:
    return _run(capsys, "get", KEY, "--root", str(root))["items"][0]


def test_schema_returns_the_flag_with_the_variable_made_from_its_name(flag, capsys):
    row = next(i for i in _run(capsys, "schema")["items"] if i["key"] == KEY)
    assert (row["type"], row["default"], row["merge"], row["settable"]) == ("boolean", False, "min", True)
    assert (row["env"], row["since"], row["on_since"], row["issue"]) == (ENV, "12.5.0", None, 7001)


def test_an_unwritten_flag_takes_the_default(flag, root: Path, capsys):
    got = _get(capsys, root)
    assert (got["value"], got["scope"]) == (False, "default")
    flag["default"] = True
    assert _get(capsys, root)["value"] is True


def test_a_flag_set_in_the_repository_is_on_until_the_received_copy_says_off(flag, root: Path, monkeypatch, capsys):
    assert _run(capsys, "set", KEY, "true", "--scope", "repo", "--root", str(root))["status"] == "ok"
    assert _get(capsys, root)["value"] is True
    assert _receive(monkeypatch, capsys, {"issue_digest": False})["status"] == "ok"
    got = _get(capsys, root)
    assert (got["value"], got["scope"]) == (False, "user")
    assert [(u["scope"], u["value"], u["reason"]) for u in got["unused"]] == [("repo", True, "larger"), ("default", False, "overridden")]
    listed = _run(capsys, "list", "--root", str(root))["items"]
    assert next(i for i in listed if i["key"] == KEY) == got


@pytest.mark.parametrize(
    ("raw", "repo", "value", "scope"),
    [
        ("1", None, True, "launch"),
        ("0", None, False, "launch"),
        ("0", True, False, "launch"),
        ("1", False, False, "repo"),  # 起動ごとの On は、書いた Off を上書きしない
        ("yes", None, False, "default"),  # 形の違う値は使わない
    ],
)
def test_the_launch_value_is_read_from_the_variable(flag, root: Path, monkeypatch, capsys, raw, repo, value, scope):
    if repo is not None:
        _run(capsys, "set", KEY, json.dumps(repo), "--scope", "repo", "--root", str(root))
    monkeypatch.setenv(ENV, raw)
    got = _get(capsys, root)
    assert (got["value"], got["scope"]) == (value, scope)


def test_receive_lists_flags_this_version_does_not_know_and_does_not_use_them(flag, root: Path, monkeypatch, capsys):
    got = _receive(monkeypatch, capsys, {"issue_digest": True, "later": True})
    assert [(i["key"], i["reason"]) for i in got["items"] if i["kind"] == "unknown-setting"] == [("features.later", "unknown_key")]
    assert _get(capsys, root)["value"] is True
    assert _run(capsys, "get", "features.later", "--root", str(root))["cause"]["kind"] == "invalid"


def test_receive_lists_each_unknown_flag_when_this_version_has_none():
    """出荷するスキーマにフラグが無くても、区分の名前でなくフラグの名前で並べる。"""
    assert "features" not in core.definitions()
    assert core.unknown_names({"features": {"later_one": True, "later_two": False}}) == ["features.later_one", "features.later_two"]


def test_feature_returns_the_boolean_and_stops_on_an_unknown_name(flag, root: Path):
    env = {"XDG_CONFIG_HOME": str(root / "config"), ENV: "1"}
    assert core.opened_from(root, env).feature("issue_digest") is True
    for in_hook in (False, True):
        with pytest.raises(core.SettingsError, match="features.removed"):
            core.opened_from(root, env).feature("removed", in_hook=in_hook)


def test_an_unreadable_file_gives_the_default_in_a_hook_and_stops_elsewhere(flag, root: Path):
    (root / ".ndf" / "settings.json").write_text("{", encoding="utf-8")
    env = {"XDG_CONFIG_HOME": str(root / "config"), ENV: "1"}
    assert core.opened_from(root, env).feature("issue_digest", in_hook=True) is False
    with pytest.raises(core.SettingsError, match="settings.json"):
        core.opened_from(root, env).feature("issue_digest")
