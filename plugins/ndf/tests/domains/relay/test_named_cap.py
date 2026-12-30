"""上限の値を設定の relay.max_named から読み、消した環境変数を使わず、所有PC へ書く（#3989 の決定 4・#6247・#6435）。"""

from __future__ import annotations

import json

import pytest
from settings_records import records

from ndf.core import settings
from ndf.domains.relay import named_cap
from ndf.domains.relay.named_cap import Cap, NamedCapError
from ndf.domains.settings import write


@pytest.fixture
def env(tmp_path):
    return {"XDG_CONFIG_HOME": str(tmp_path / "config")}


def _host_file(env):
    return settings.scope_dir(env) / "pc.json"


def test_the_setting_comes_before_the_limits_and_the_removed_env_is_not_used(env):
    assert named_cap.read(env) == Cap(6, "default")
    assert named_cap.read({**env, "NDF_RELAY_MAX_NAMED": "2"}) == Cap(6, "default")
    named_cap.write_cap(env, 4)
    assert json.loads(_host_file(env).read_text())["relay"] == {"max_named": 4}
    assert named_cap.read(env) == Cap(4, "pc")
    # 同じプロセスの次の読みが書いた値を返す（持ち越さない）
    named_cap.write_cap(env, 1)
    assert named_cap.read(env).value == 1
    named_cap.write_cap(env, None)
    assert named_cap.read(env) == Cap(6, "default")


def test_the_removed_env_is_reported_by_ndf_settings(env):
    got = settings.Settings(None, None, {**env, "NDF_RELAY_MAX_NAMED": "2"}).resolve(named_cap.KEY)
    assert [(u.written.path, u.reason) for u in got.unused if u.reason == settings.REMOVED] == [("NDF_RELAY_MAX_NAMED", "removed")]


@pytest.mark.parametrize("raw", [0, -1, True, 1.5, "1"])
def test_write_refuses_anything_but_a_positive_integer(env, raw):
    with pytest.raises(NamedCapError):
        named_cap.write_cap(env, raw)
    assert not _host_file(env).exists()


@pytest.mark.parametrize("body", ["not json", '{"version": 2}', '{"version": 1, "relay": {"max_named": 0}}', "[]"])
def test_a_broken_setting_is_refused(env, body):
    _host_file(env).parent.mkdir(parents=True)
    _host_file(env).write_text(body, encoding="utf-8")
    with pytest.raises(NamedCapError, match="上限の設定を読めない"):
        named_cap.read(env)


@pytest.mark.parametrize(
    ("old", "written", "after"),
    [
        ({"version": 1, "max_named": 3}, None, 3),
        ({"version": 1, "max_named": 3}, 5, 5),  # 移す先に値があれば移す先を残す
        ({"version": 1, "max_named": 0}, None, 6),  # 形の違う値は移さない
        ("broken", None, 6),
    ],
)
def test_the_old_machine_setting_moves_once_and_is_removed(env, tmp_path, old, written, after):
    if written is not None:
        named_cap.write_cap(env, written)
    path = named_cap.old_path(tmp_path / "state")
    path.parent.mkdir(parents=True)
    path.write_text(old if isinstance(old, str) else json.dumps(old), encoding="utf-8")
    named_cap.adopt_old_cap(env, tmp_path / "state")
    assert named_cap.read(env).value == after and not path.exists()
    named_cap.adopt_old_cap(env, tmp_path / "state")  # 2 回目は移すものが無い
    assert named_cap.read(env).value == after


def test_the_cap_is_recorded_under_the_user_and_a_moved_one_under_ndf(env, tmp_path, monkeypatch):
    monkeypatch.setenv("LOGNAME", "bob")
    named_cap.write_cap(env, 4)
    named_cap.write_cap(env, None)
    path = named_cap.old_path(tmp_path / "state")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, "max_named": 3}), encoding="utf-8")
    named_cap.adopt_old_cap(env, tmp_path / "state")
    assert json.loads(_host_file(env).read_text(encoding="utf-8"))["relay"] == {"max_named": 3}
    assert [(r["action"], r["scope"], r["key"], r.get("before"), r.get("after"), r["by"]) for r in records()] == [
        ("set", "pc", named_cap.KEY, None, 4, "bob"),
        ("unset", "pc", named_cap.KEY, 4, None, "bob"),
        ("set", "pc", named_cap.KEY, None, 3, write.ADOPTED_BY),
    ]


@pytest.mark.parametrize("inside", ["0", "1"])
def test_the_cap_goes_to_the_pc_scope_inside_and_outside_a_container(env, monkeypatch, inside):
    """コンテナのスコープは廃止した（#6435）。コンテナの中でも、所有PC（のコピー）に書く。"""
    monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
    here = {**env, settings.CONTAINER_ENV: inside}
    named_cap.write_cap(here, 3)
    assert named_cap.read(here) == Cap(3, "pc")
    assert not (settings.scope_dir(here) / "container.json").exists()


@pytest.mark.parametrize(("pc", "after"), [(None, 2), (5, 5)])
def test_the_cap_left_in_the_retired_container_scope_moves_to_the_pc_scope(env, tmp_path, pc, after):
    """前のバージョンがコンテナのスコープに書いた上限は、所有PC へ移して消す。所有PC に値があれば所有PC を残す（#6435）。"""
    if pc is not None:
        named_cap.write_cap(env, pc)
    left = settings.scope_dir(env) / "container.json"
    left.parent.mkdir(parents=True, exist_ok=True)
    left.write_text(json.dumps({"version": 1, "relay": {"max_named": 2}, "run": {"repairs": 1}}), encoding="utf-8")
    named_cap.adopt_old_cap(env, tmp_path / "state")
    assert named_cap.read(env) == Cap(after, "pc")
    assert json.loads(left.read_text(encoding="utf-8")) == {"version": 1, "run": {"repairs": 1}}
