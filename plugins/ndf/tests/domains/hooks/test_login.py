"""ログインの期限が近い・切れたアカウントを会話の AI へ伝えること（#7049）。

hook はエントリポイントを通し、裏の処理は偽の登録簿で同じプロセスの中で流す。
"""

from __future__ import annotations

import json
import socket
import sys
from pathlib import Path

import pytest

from ndf.contracts import limits
from ndf.domains.hooks import outbox
from ndf.domains.hooks.guards import login
from ndf.domains.relay import account_files, login_expiry, login_notice
from ndf.domains.relay import account_registry as reg

from ._hooks import advise_text, call_entry, records, sample, state_dir

START_CHECK = login.start_login_check  # 共通の fixture が差し替える前の本物
HEAD = "【ログインの期限】"
NOW = 1_800_000_000.0
HOUR, DAY = 3600.0, 86400.0
CHECK = limits.seconds("relay.login-check")


class World:
    """偽の登録簿と時計。"""

    def __init__(self, store: Path, cwd: Path, started: list[dict[str, str]]):
        self.store, self.cwd, self.started, self.now = store, cwd, started, NOW

    def register(self, name: str, end: float | None, needs_relogin: bool = False) -> None:
        d = self.store / name
        d.mkdir(parents=True, exist_ok=True)
        row = {"name": name, "email": f"{name}@example.com", "needs_relogin": needs_relogin, "generation": "g1"}
        (d / reg.ACCOUNT_FILE).write_text(json.dumps(row), encoding="utf-8")
        oauth = {"accessToken": f"fake-access-{name}", "refreshToken": f"fake-refresh-{name}", "expiresAt": int((self.now + HOUR) * 1000)}
        if end is not None:
            oauth["refreshTokenExpiresAt"] = int(end * 1000)
        (d / reg.CRED_FILE).write_text(json.dumps({"claudeAiOauth": oauth}), encoding="utf-8")

    def hook(self, event: str = "UserPromptSubmit", runtime: str = "claude") -> str:
        out = call_entry(runtime, event, sample(runtime, event, self.cwd))
        assert not records()[-1]["error"]
        assert not [g for g in records()[-1]["guards"] if g["name"] == "login" and g.get("error")]
        return "\n".join(line for line in (advise_text(out) or "").splitlines() if line.startswith(HEAD))

    def background(self) -> None:
        while self.started:
            login_notice.keep_notices(state_dir(), self.started.pop(), self.now)

    def talk(self) -> str:
        """調べ直しを済ませてから入力を 1 回送り、会話へ入った知らせを返す。"""
        first = self.hook()
        self.background()
        return first or self.hook()


@pytest.fixture
def world(tmp_path, monkeypatch, login_checks) -> World:
    monkeypatch.setattr(account_files, "keeps_in_keychain", lambda: False)
    monkeypatch.setenv("NDF_ACCOUNTS_DIR", str(tmp_path / "accounts"))
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    w = World(tmp_path / "accounts", tmp_path, login_checks)
    monkeypatch.setattr(login, "clock", lambda: w.now)
    return w


def test_the_talk_learns_the_accounts_the_expiry_and_the_skill(world):
    world.register("soon", NOW + 2 * DAY)
    world.register("ended", NOW - DAY)
    world.register("broken", NOW + 20 * DAY, needs_relogin=True)
    world.register("fine", NOW + 20 * DAY)
    said = world.talk()
    assert f"soon（{login_expiry.when_text(NOW + 2 * DAY)} に切れる）" in said
    assert f"ended（{reg.RELOGIN_STATE}。{login_expiry.when_text(NOW - DAY)} に切れた）" in said
    assert f"broken（{reg.RELOGIN_STATE}" in said and "fine" not in said and "account-relogin" in said


def test_the_skill_the_notice_names_exists(world):
    assert (login.tables.PLUGIN_ROOT / "skills" / login.SKILL / "SKILL.md").is_file()


@pytest.mark.parametrize("left, told", [(3 * DAY + 1, False), (3 * DAY, True), (1, True), (0, True)])
def test_the_notice_starts_three_days_before(world, left, told):
    world.register("work1", NOW + left)
    assert bool(world.talk()) is told


@pytest.mark.parametrize("event", ["SessionStart", "UserPromptSubmit"])
def test_both_the_start_and_a_later_prompt_tell_what_was_found(world, event):
    world.register("work1", NOW + DAY)
    world.hook("SessionStart")  # 会話の開始が裏の処理を起動する
    world.background()
    assert "work1" in world.hook(event)


def test_a_long_talk_checks_again_every_interval(world):
    assert world.talk() == ""
    world.register("work1", NOW + DAY)
    world.now += CHECK - 1
    assert world.talk() == ""
    world.now += 1
    assert "work1" in world.talk()


def test_each_account_is_told_once_a_day(world):
    world.register("work1", NOW + 2.5 * DAY)
    assert "work1" in world.talk()
    assert world.hook("SessionStart") == ""
    world.register("work2", NOW + 2.5 * DAY)
    world.now += DAY - 1
    said = world.talk()
    assert "work2" in said and "work1" not in said
    world.now += CHECK
    said = world.talk()
    assert "work1" in said and "work2" not in said


def test_registering_again_stops_the_notice(world):
    world.register("work1", NOW - DAY)
    assert world.talk()
    world.now += DAY
    world.register("work1", world.now + 28 * DAY)
    assert world.talk() == ""


def test_an_old_finding_is_dropped_instead_of_told(world):
    """前の会話で見つけたが伝える前に登録し直したアカウントを、次の会話の始めに伝えない。"""
    world.register("work1", NOW + DAY)
    world.hook()
    world.background()
    world.register("work1", NOW + 28 * DAY)
    world.now += CHECK
    assert world.hook("SessionStart") == ""


@pytest.mark.parametrize("name, value", [("NDF_AI_CHILD", "1"), ("NDF_FACTORY_RUN", "1"), ("CLAUDE_CODE_ENTRYPOINT", "sdk-cli")])
def test_an_unattended_run_is_not_told_and_leaves_the_notice_for_a_person(world, monkeypatch, name, value):
    world.register("work1", NOW + DAY)
    world.hook()
    world.background()
    with monkeypatch.context() as m:
        m.setenv(name, value)
        assert world.hook() == "" and world.hook("SessionStart") == ""
        world.now += CHECK
        assert world.hook() == "" and world.started == []
    assert "work1" in world.talk()


def test_a_codex_talk_is_not_told(world):
    world.register("work1", NOW + DAY)
    assert world.hook(runtime="codex") == "" and world.started == []


def test_nothing_is_told_without_accounts_or_a_readable_expiry(world):
    assert world.talk() == ""
    world.now += CHECK
    world.register("no-expiry", None)
    world.register("no-file", NOW + DAY)
    (world.store / "no-file" / reg.CRED_FILE).unlink()
    world.register("not-json", NOW + DAY)
    (world.store / "not-json" / reg.CRED_FILE).write_text("{", encoding="utf-8")
    assert world.talk() == ""


def test_a_failure_does_not_stop_the_talk(world, monkeypatch):
    def broken(*args):
        raise OSError("起動できない")

    monkeypatch.setattr(login, "start_login_check", broken)
    out = call_entry("claude", "UserPromptSubmit", sample("claude", "UserPromptSubmit", world.cwd))
    assert HEAD not in (advise_text(out) or "") and (out or {}).get("decision") != "block"
    path = login.record_path(state_dir())
    path.write_text("{", encoding="utf-8")  # 壊れた記録は、まだ調べていないものとして作り直す
    monkeypatch.setattr(login, "start_login_check", lambda state, env: world.started.append(dict(env)))
    world.register("work1", NOW + DAY)
    assert "work1" in world.talk()


def test_it_makes_no_connection_and_keeps_no_token(world, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("通信した")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    world.register("soon", NOW + DAY)
    world.register("ended", NOW - DAY)
    said = world.talk()
    kept = login.record_path(state_dir()).read_text(encoding="utf-8")
    assert "soon" in said and "soon" in kept
    assert "fake-access" not in said + kept and "fake-refresh" not in said + kept


def test_the_hook_starts_the_background_module_with_the_state_folder(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(outbox.subprocess, "Popen", lambda argv, **kw: calls.append((argv, kw)))
    START_CHECK(tmp_path, {"A": "1"})
    ((argv, kw),) = calls
    assert argv[0] == sys.executable and argv[-1] == str(tmp_path) and login_notice.__name__ in argv[-2]
    assert kw["start_new_session"] and kw["env"]["A"] == "1"
