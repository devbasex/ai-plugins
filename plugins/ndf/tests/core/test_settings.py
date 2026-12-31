"""設定のスコープごとの値から 1 つの値を解く部品（`ndf.core.settings`。#6247）。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from ndf import contracts
from ndf.core import settings as st


class World:
    """所有PC の設定の保存先と、リポジトリ（メインディレクトリと worktree）。"""

    def __init__(self, base: Path):
        self.env = {"XDG_CONFIG_HOME": str(base / "config")}
        self.main, self.top = base / "main", base / "work"

    def put(self, scope: str, data: dict[str, Any], name: str = "settings") -> Path:
        folders = {"repo": self.top / ".ndf", "main": self.main / ".ndf", "local": self.main / ".ndf"}
        names = {"repo": name, "main": name, "local": f"{name}.local"}
        folder = folders.get(scope, Path(self.env["XDG_CONFIG_HOME"]) / "ndf" / "settings")
        path = folder / f"{names.get(scope, scope)}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": 1, **data}), encoding="utf-8")
        return path

    def get(self, key: str, **env: str) -> st.Resolved:
        return st.Settings(self.top, self.main, {**self.env, **env}).resolve(key)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _unused(got: st.Resolved) -> list[tuple[str, Any, str]]:
    return [(u.written.scope, u.written.value, u.reason) for u in got.unused]


def test_the_scope_with_the_higher_priority_decides_the_value(world: World):
    key, expected = "run.steps.build.model", []
    assert (world.get(key).value, world.get(key).scope) == (None, "default")
    for scope in ("user", "pc", "repo", "local"):
        world.put(scope, {"run": {"steps": {"build": {"model": f"model-{scope}"}}}})
        expected.insert(0, (scope, f"model-{scope}", "overridden"))
        got = world.get(key)
        assert (got.value, got.scope) == (f"model-{scope}", scope)
        assert _unused(got) == expected[1:]
    world.put("local", {"notify": {"slack_channel": "C1"}})
    got = world.get("notify.slack_channel", SLACK_CHANNEL_ID="C2")
    assert (got.value, got.scope, got.path) == ("C2", "launch", "SLACK_CHANNEL_ID")


@pytest.mark.parametrize("key", ["relay.context_limit", "relay.context_decide_from"])
@pytest.mark.parametrize("lowered", ["user", "pc"])
def test_issue_6253_a_context_limit_lowered_on_the_pc_wins_over_the_repository(world: World, key: str, lowered: str):
    name = key.split(".")[1]
    world.put("repo", {"relay": {name: 400000}})
    assert world.get(key).value == 400000  # ほかに書いていなければ、リポジトリから既定より上げられる
    world.put(lowered, {"relay": {name: 250000}})
    world.put("local", {"relay": {name: 250000}})
    got = world.get(key)
    default = st.default_of(got.definition)
    assert (got.value, got.scope) == (250000, "local")  # 同じ値なら優先するスコープの値
    assert _unused(got) == [("repo", 400000, "larger"), (lowered, 250000, "overridden"), ("default", default, "overridden")]


@pytest.mark.parametrize(("raw", "value", "scope"), [("200000", 200000, "launch"), ("600000", 250000, "pc")])
def test_issue_6253_the_launch_value_lowers_the_context_limit_but_does_not_raise_it(world: World, raw: str, value: int, scope: str):
    world.put("pc", {"relay": {"context_limit": 250000}})
    got = world.get("relay.context_limit", NDF_CONTEXT_LIMIT=raw)
    assert (got.value, got.scope) == (value, scope)


@pytest.mark.parametrize(("pc", "repo", "scope", "lost"), [(9000, 60, "pc", "repo"), (60, 9000, "repo", "pc")])
def test_issue_6253_the_longer_time_limit_of_a_step_wins(world: World, pc: int, repo: int, scope: str, lost: str):
    world.put("pc", {"run": {"steps": {"build": {"seconds": pc}}}})
    world.put("repo", {"run": {"steps": {"build": {"seconds": repo}}}})
    got = world.get("run.steps.build.seconds")
    assert (got.value, got.scope) == (9000, scope)
    assert _unused(got)[0] == (lost, 60, "smaller")


def test_min_takes_the_strictest_written_value_and_ignores_the_default(world: World):
    key = "relay.context_limit"
    world.put("pc", {"relay": {"context_limit": 700000}})
    assert world.get(key).value == 700000  # 既定の 450000 より緩い値も選べる
    world.put("user", {"relay": {"context_limit": 500000}})
    world.put("repo", {"relay": {"context_limit": 900000}})
    got = world.get(key)
    assert (got.value, got.scope) == (500000, "user")
    assert _unused(got) == [("repo", 900000, "larger"), ("pc", 700000, "larger"), ("default", 450000, "overridden")]


def test_max_takes_the_largest_written_value():
    found = st.definition("worktree.disk.free_floor_gib")
    found = replace(found, rules=replace(found.rules, merge="max"))
    got = st.settle(found, [st.Written("pc", 20, "pc.json"), st.Written("repo", 10, "worktree.json")])
    assert (got.value, got.scope) == (20, "pc")


def test_pc_first_takes_the_pc_value_over_the_repository_even_when_it_is_looser(world: World):
    key = "resources.test_slots.max_runs"
    world.put("main", {"test_slots": {"max_runs": 2}}, "resources")
    assert (world.get(key).value, world.get(key).scope) == (2, "repo")
    world.put("pc", {"resources": {"test_slots": {"max_runs": 6}}})
    got = world.get(key)
    assert (got.value, got.scope) == (6, "pc")
    assert _unused(got)[0] == ("repo", 2, "overridden")


def test_deep_merges_objects_key_by_key_and_drops_the_keys_kept_apart(world: World):
    world.put("main", {"testenv": {"max_running": 1, "profiles": {"a": ["x"], "b": ["y"]}, "expose": {"enabled": False}}}, "worktree")
    world.put("local", {"testenv": {"profiles": {"b": ["z"]}, "expose": {"enabled": True}}}, "worktree")
    got = world.get("worktree.testenv")
    assert got.value == {"max_running": 1, "profiles": {"a": ["x"], "b": ["z"]}}
    assert (got.scope, got.merged) == ("local", ("repo", "local"))
    expose = world.get("worktree.testenv.expose")
    assert expose.value == {"enabled": False} and _unused(expose) == [("local", {"enabled": True}, "scope_not_allowed")]


def test_a_value_in_a_scope_the_key_does_not_allow_is_not_used(world: World):
    world.put("repo", {"queue": {"concurrency": 8}})
    world.put("user", {"project": {"phase": "initial"}, "worktree": {"deps": {"run": ["rm -rf x"]}}})
    got = world.get("queue.concurrency")
    assert (got.value, got.scope) == (5, "default") and _unused(got) == [("repo", 8, "scope_not_allowed")]
    assert world.get("project.phase").scope == world.get("worktree.deps.run").scope == "default"


def test_main_keys_are_read_from_the_main_directory_and_others_from_the_worktree(world: World):
    world.put("main", {"phase": "initial", "branch_strategy": {"kind": "main"}}, "project")
    world.put("repo", {"phase": "production", "branch_strategy": {"kind": "work"}}, "project")
    assert world.get("project.branch_strategy").value == {"kind": "main"}
    assert world.get("project.phase").value == "production"


def test_a_value_left_in_the_retired_container_scope_is_not_used(world: World):
    """コンテナのスコープは廃止した（#6435）。container.json の値は効かず、`retired` がキーの名前を返す。"""
    world.put("container", {"queue": {"concurrency": 2}})
    opened = st.Settings(world.top, world.main, world.env)
    assert opened.resolve("queue.concurrency").scope == "default"
    assert [(u.written.scope, u.written.value, u.reason) for u in opened.retired()] == [("container", "queue.concurrency", "scope_retired")]


def test_outside_a_repository_only_the_host_scopes_are_read(world: World):
    world.put("pc", {"relay": {"context_limit": 250000}})
    world.put("repo", {"relay": {"context_limit": 400000}})
    assert st.Settings(None, None, world.env).resolve("relay.context_limit").value == 250000


@pytest.mark.parametrize(
    ("key", "data"),
    [
        ("relay.context_limit", {"relay": {"context_limit": 0}}),
        ("relay.context_limit", {"relay": {"context_limit": True}}),
        ("relay.context_limit", {"relay": 5}),
        ("relay.context_limit", {"version": 2}),
        ("run.steps.build.model", {"run": {"steps": {"build": {"model": "--danger"}}}}),
        ("run.steps.build.effort", {"run": {"steps": {"build": {"effort": "huge"}}}}),
    ],
)
def test_a_wrong_shape_or_version_stops_with_the_file_name(world: World, key: str, data: dict[str, Any]):
    path = world.put("pc", data)
    with pytest.raises(st.SettingsError, match=path.name):
        world.get(key)


def test_a_broken_file_stops_and_a_wrong_environment_value_is_ignored(world: World):
    got = world.get("relay.context_limit", NDF_CONTEXT_LIMIT="many")
    assert got.value == 450000 and ("launch", "many", "invalid") in _unused(got)
    world.put("pc", {}).write_text("{", encoding="utf-8")
    with pytest.raises(st.SettingsError, match="pc.json"):
        world.get("relay.context_limit")


def test_keys_this_version_does_not_know_are_listed(world: World):
    world.put("pc", {"copied": {"from": "x"}, "relay": {"context_limit": 1, "later": 2}, "new": {"a": 1}})
    settings = st.Settings(None, None, world.env)
    assert [(u.written.scope, u.written.value) for u in settings.unknown()] == [("pc", "relay.later"), ("pc", "new")]
    assert settings.copied() == {"pc": {"from": "x"}}
    with pytest.raises(st.SettingsError):
        settings.resolve("relay.later")


def test_every_definition_uses_the_declared_words_and_has_a_readable_default():
    for key, found in st.definitions().items():
        rules = found.rules
        assert set(rules.scopes) < set(st.SCOPES) and rules.merge in ("override", "deep", "min", "max", "pc_first"), key
        assert rules.applies in ("now", "step", "launch") and rules.class_ in ("normal", "guard", "command"), key
        if found.is_feature:
            assert (rules.merge, found.schema["type"], rules.env) == ("min", "boolean", None) and rules.since and rules.issue, key
            assert st.default_of(found) is (rules.on_since is not None), key
        default = st.default_of(found)
        assert default is None or st.shape_error(default, found.schema) is None, key


def test_command_and_guard_keys_stay_in_the_repository():
    for key, found in st.definitions().items():
        if found.rules.class_ != "normal":
            assert not set(found.rules.scopes) & set(st.HOST_SCOPES), key
        if found.rules.class_ == "command":
            assert not found.settable, key


def test_the_steps_match_the_workflow_definitions_and_every_mode_has_the_same_values():
    timed, with_ai, values = set(), set(), {}
    for path in (contracts.contracts_dir() / "workflow" / "run").glob("*.json"):
        mode = json.loads(path.read_text(encoding="utf-8"))
        if "steps" not in mode:
            continue
        steps = {**{s["id"]: s for s in mode["steps"]}, **mode["repair"]}
        for name, step in steps.items():
            if "seconds" in step:
                timed.add(name)
                values.setdefault(name, set()).add(step["seconds"])
            if "prompt" in step:
                with_ai.add(name)
        for name in ("repairs", "conflicts", "concurrency"):
            values.setdefault(name, set()).add(mode[name])
    keys = [k.split(".") for k in st.definitions() if k.startswith("run.steps.")]
    assert {k[2] for k in keys if k[3] == "seconds"} == timed
    assert {k[2] for k in keys if k[3] == "model"} == {k[2] for k in keys if k[3] == "effort"} == with_ai
    assert all(len(found) == 1 for found in values.values())


# NOTE: 現状固定（#6266 のリファクタリングの前に、今の出力を期待値にした）。
@pytest.mark.parametrize(
    ("value", "schema", "expected"),
    [
        (True, {"type": "integer"}, "型が integer でない"),
        (1, {"type": "boolean"}, "型が boolean でない"),
        (1.5, {"type": "integer"}, "型が integer でない"),
        (True, {}, None),
        ("x", {"type": "string", "enum": ["a", "b"]}, "選べる値は a・b"),
        (3, {"enum": [1, 2]}, "選べる値は 1・2"),
        (0, {"type": "integer", "minimum": 1}, "1 以上でない"),
        (1, {"exclusiveMinimum": 1}, "1 より大きくない"),
        (9, {"maximum": 5}, "5 以下でない"),
        (5, {"exclusiveMaximum": 5}, "5 より小さくない"),
        (3, {"minimum": 1, "maximum": 5}, None),
        ("ab", {"type": "string", "pattern": "^a$"}, "形が ^a$ に合わない"),
        ("a", {"pattern": "^a$"}, None),
        ([1, "x", -1], {"type": "array", "items": {"type": "integer", "minimum": 0}}, "型が integer でない"),
        ([1, 2], {"items": {"type": "integer"}}, None),
        (None, {"type": "null"}, None),
        ({}, {"type": "object"}, None),
        (5, {"pattern": "^a$"}, None),
    ],
)
def test_shape_error_names_the_first_mismatch(value: Any, schema: dict[str, Any], expected: Any):
    assert st.shape_error(value, schema) == expected
