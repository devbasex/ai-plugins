"""上限の値を設定の relay.max_named から読み、消した環境変数を使わず、この環境のスコープへ書く（#3989 の決定 4・#6247）。"""

from __future__ import annotations

import json

import pytest

from ndf.core import settings
from ndf.domains.relay import named_cap
from ndf.domains.relay.named_cap import Cap, NamedCapError


@pytest.fixture
def env(tmp_path):
    return {"XDG_CONFIG_HOME": str(tmp_path / "config")}


def _host_file(env):
    return settings.scope_dir(env) / f"{settings.host_scope(env)}.json"


def test_the_setting_comes_before_the_limits_and_the_removed_env_is_not_used(env):
    assert named_cap.read(env) == Cap(6, "default")
    assert named_cap.read({**env, "NDF_RELAY_MAX_NAMED": "2"}) == Cap(6, "default")
    named_cap.write_cap(env, 4)
    assert json.loads(_host_file(env).read_text())["relay"] == {"max_named": 4}
    assert named_cap.read(env) == Cap(4, settings.host_scope(env))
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
