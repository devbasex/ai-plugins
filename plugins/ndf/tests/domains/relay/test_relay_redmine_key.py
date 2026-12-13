"""NDF は Redmine の API キーを扱わず、子のプロセスへ親の環境をそのまま渡す（#5574・#5591）。

ラッパーの会話・レーン・人のいない実行でも、redmine-cli が親と同じ資格情報を読めることを縛る。
"""

from __future__ import annotations

import os
import runpy
import sys

import pytest

from ndf.adapters import redmine
from ndf.domains.relay import hub, session_env

KEY = "ZQXJ-redmine-key-7f3a91c2d8e0"
SERVER = "https://redmine.example.test"
CREDENTIALS = {"REDMINE_API_KEY": KEY, "REDMINE_SERVER": SERVER}


def test_entrypoint_leaves_the_credentials_in_the_environment(monkeypatch, capsys):
    for name, value in CREDENTIALS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, "argv", ["ndf", "--version"])
    with pytest.raises(SystemExit):
        runpy.run_module("ndf", run_name="__main__")
    assert os.environ["REDMINE_API_KEY"] == KEY
    assert KEY not in capsys.readouterr().out


def test_child_env_passes_the_credentials_through(tmp_path):
    env = session_env.child_env({**CREDENTIALS, "PATH": "/usr/bin"}, tmp_path)
    assert {k: env.get(k) for k in CREDENTIALS} == CREDENTIALS


def test_spawn_env_passes_the_credentials_through(tmp_path):
    env = hub.spawn_env({**CREDENTIALS, "PATH": "/usr/bin"}, tmp_path, "w1", {})
    assert {k: env.get(k) for k in CREDENTIALS} == CREDENTIALS


def test_without_the_cli_the_client_stops_with_an_install_hint(monkeypatch):
    monkeypatch.setattr(redmine.shutil, "which", lambda name: None)
    with pytest.raises(redmine.RedmineError) as err:
        redmine.Client().ticket(1)
    assert err.value.kind == redmine.Kind.no_cli
    assert redmine.CLI_HOME in str(err.value) and "redmine auth login" in str(err.value)
    assert not redmine.available()
