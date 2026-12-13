"""Redmine の API キーは `ndf` が起動の直後に読んで記録で伏せ、子のプロセスへはそのまま受け継がせる（#5591）。"""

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


def test_entrypoint_reads_the_key_masks_it_and_leaves_it_in_the_environment(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(redmine.KEY_ENV, KEY)
    monkeypatch.setattr(sys, "argv", ["ndf", "--version"])
    with pytest.raises(SystemExit):
        runpy.run_module("ndf", run_name="__main__")
    assert os.environ[redmine.KEY_ENV] == KEY
    assert redmine.held_key() == KEY
    assert KEY in run_log.secret_values()
    assert KEY not in capsys.readouterr().out
    # 利用者のシェルにキーがあれば、`ndf relay run` が起動する会話もそのキーを受け継ぐ
    assert session_env.child_env(os.environ, tmp_path)[redmine.KEY_ENV] == KEY


def test_child_env_keeps_the_key_of_the_parent(tmp_path):
    assert session_env.child_env({redmine.KEY_ENV: KEY, "PATH": "/usr/bin"}, tmp_path)[redmine.KEY_ENV] == KEY


def test_spawn_env_passes_the_key_to_the_lane(tmp_path):
    assert hub.spawn_env({redmine.KEY_ENV: KEY}, tmp_path, "w1", {})[redmine.KEY_ENV] == KEY


def test_spawn_env_without_the_key_does_not_add_it(tmp_path):
    assert redmine.KEY_ENV not in hub.spawn_env({"PATH": "/usr/bin"}, tmp_path, "w1", {})


def test_no_key_reason_names_the_variable(monkeypatch):
    monkeypatch.setenv("NDF_RELAY_DIR", "/tmp/relay")
    with pytest.raises(redmine.RedmineError) as err:
        redmine.Client("https://redmine.example.test").ticket(1)
    assert err.value.kind == redmine.Kind.no_key
    assert redmine.KEY_ENV in str(err.value) and "command claude" not in str(err.value)
