"""Redmine の API キーは `ndf` が起動の直後に取り出して持ち、子のプロセスへ渡さない（#5418 の受け入れ条件 16・22）。"""

from __future__ import annotations

import os
import runpy
import sys

import pytest

from ndf.adapters import redmine, run_log
from ndf.domains.relay import hub, session_env

KEY = "ZQXJ-redmine-key-7f3a91c2d8e0"


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(redmine, "_held", None)
    monkeypatch.setattr(run_log, "_extra_secrets", [])


def test_entrypoint_takes_the_key_out_of_the_environment_and_masks_it(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(redmine.KEY_ENV, KEY)
    monkeypatch.setattr(sys, "argv", ["ndf", "--version"])
    with pytest.raises(SystemExit):
        runpy.run_module("ndf", run_name="__main__")
    assert redmine.KEY_ENV not in os.environ
    assert redmine.held_key() == KEY
    assert KEY in run_log.secret_values()
    assert KEY not in capsys.readouterr().out
    # 利用者のシェルにキーがあっても、`ndf relay run` が起動する会話の環境にキーは無い
    assert redmine.KEY_ENV not in session_env.child_env(os.environ, tmp_path)


def test_child_env_drops_the_key_even_when_the_parent_has_it(tmp_path):
    assert redmine.KEY_ENV not in session_env.child_env({redmine.KEY_ENV: KEY, "PATH": "/usr/bin"}, tmp_path)


def test_spawn_env_blanks_the_key(tmp_path):
    env = hub.spawn_env({redmine.KEY_ENV: KEY}, tmp_path, "w1", {})
    assert env[redmine.KEY_ENV] == ""
    assert KEY not in env.values()


def test_no_key_reason_points_to_command_claude_inside_a_relay_conversation(monkeypatch):
    monkeypatch.setenv("NDF_RELAY_DIR", "/tmp/relay")
    with pytest.raises(redmine.RedmineError) as err:
        redmine.Client("https://redmine.example.test").ticket(1)
    assert err.value.kind == redmine.Kind.no_key
    assert "command claude" in str(err.value)


def test_no_key_reason_without_relay_has_no_relay_hint(monkeypatch):
    monkeypatch.delenv("NDF_RELAY_DIR", raising=False)
    with pytest.raises(redmine.RedmineError) as err:
        redmine.Client("https://redmine.example.test").ticket(1)
    assert "command claude" not in str(err.value)
