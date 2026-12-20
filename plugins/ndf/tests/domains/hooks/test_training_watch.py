"""会話で使っているアカウントの学習の設定を 1 日に 1 回確かめること（#6584）。

hook はエントリポイントを通し、裏の処理は偽のアカウント（httpx の `MockTransport`）で同じプロセスの中で流す。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest

from ndf.adapters import training
from ndf.contracts import limits
from ndf.domains.hooks import outbox, training_check, training_watch
from ndf.domains.hooks.guards import training as guard
from ndf.domains.relay import signals

from ._hooks import advise_text, call_entry, records, sample, state_dir

START_CHECK = training_watch.start_check  # 共通の fixture が差し替える前の本物
TOKEN, ACCOUNT = "fake-token-u6584", "acct-fake-u6584"
NOW = 1_800_000_000.0
DAY = limits.seconds("training.check-valid")
RETRY = limits.seconds("training.recheck")


class World:
    """会話の環境・時計・偽のアカウント。`values` は学習の設定、`status` は読みの応答、`accepts` は書き込みを受けるか。"""

    def __init__(self, runtime: str, env: dict[str, str], cwd: Path, started: list[str]):
        self.runtime, self.env, self.cwd, self.started = runtime, env, cwd, started
        self.now, self.on, self.status, self.accepts = NOW, False, 200, True
        self.methods: list[str] = []

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.methods.append(request.method)
        if request.method == "PATCH":
            self.on = self.on and not self.accepts
            return httpx.Response(200 if self.accepts else 403, json={})
        body = {"grove_enabled": self.on} if self.runtime == "claude" else {"settings": {"training_allowed": self.on}}
        return httpx.Response(self.status, json=body)

    def hook(self, event: str = "UserPromptSubmit") -> str | None:
        """hook を 1 回打ち、会話へ入った文を返す。"""
        out = call_entry(self.runtime, event, sample(self.runtime, event, self.cwd))
        assert not records()[-1]["error"]
        return advise_text(out)

    def background(self) -> None:
        """hook が起動した裏の処理を流す。"""
        while self.started:
            runtime = self.started.pop()
            with httpx.Client(transport=httpx.MockTransport(self._answer)) as client:
                read = lambda rt, env, now: training.settle(rt, env, client, now)  # noqa: E731
                training_check.check_and_keep(state_dir(), runtime, self.env, self.now, read)

    def talk(self, event: str = "UserPromptSubmit") -> str | None:
        said = self.hook(event)
        self.background()
        return said


@pytest.fixture(params=["claude", "codex"])
def world(request, tmp_path, monkeypatch, training_checks) -> World:
    conf = tmp_path / "conf"
    conf.mkdir()
    for name in (*training.CLAUDE_FOREIGN_AUTH, training.CLAUDE_TOKEN_ENV, "NDF_RELAY_PIN"):
        monkeypatch.delenv(name, raising=False)
    if request.param == "claude":
        (conf / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": ACCOUNT}}), encoding="utf-8")
        _claude_token(conf, TOKEN)
        name = "CLAUDE_CONFIG_DIR"
    else:
        auth = {"auth_mode": "chatgpt", "tokens": {"access_token": TOKEN, "account_id": ACCOUNT}}
        (conf / "auth.json").write_text(json.dumps(auth), encoding="utf-8")
        name = "CODEX_HOME"
    monkeypatch.setenv(name, str(conf))
    w = World(request.param, dict(os.environ), tmp_path, training_checks)  # 裏の処理は hook の環境をそのまま受ける
    monkeypatch.setattr(guard, "time", type("Clock", (), {"time": staticmethod(lambda: w.now)}))
    return w


def _claude_token(conf: Path, token: str) -> None:
    (conf / training.CLAUDE_CREDENTIALS).write_text(json.dumps({"claudeAiOauth": {"accessToken": token}}), encoding="utf-8")


def _written() -> str:
    """状態の保存先へ書いた名前と中身のすべて。"""
    files = [p for p in state_dir().rglob("*") if p.is_file()]
    return "\n".join(f"{p}\n{p.read_text(encoding='utf-8', errors='replace')}" for p in files)


def test_an_on_setting_is_turned_off_and_told_once(world):
    world.on = True

    assert world.hook("SessionStart") is None and world.started == [world.runtime] and world.methods == []  # hook は通信しない
    world.background()

    assert world.on is False and world.methods == ["GET", "PATCH", "GET"]
    assert training.refusal(world.runtime, NOW, world.env) is None
    said = world.hook()
    assert "Off へ書き換えた" in said and ("grove_enabled" if world.runtime == "claude" else "training_allowed") in said
    assert world.hook() is None and world.started == []
    assert TOKEN not in _written() + said and ACCOUNT not in _written() + said


def test_nothing_is_sent_within_the_day_and_a_long_conversation_checks_again_after_it(world):
    world.talk("SessionStart")
    assert world.methods == ["GET"]
    world.now = NOW + DAY - 60
    world.talk()
    assert world.methods == ["GET"]
    world.on, world.now = True, NOW + DAY + 1  # 同じ会話のまま翌日。設定は On に変わった
    world.talk()
    assert world.on is False and world.methods == ["GET", "GET", "PATCH", "GET"]


def test_a_record_kept_by_a_launch_is_used_until_its_own_expiry(world):
    training.save([training.Reading(world.runtime, False, "起動の口が確かめた")], NOW - 3600, world.env)

    world.talk("SessionStart")

    assert world.methods == []
    world.now = NOW + DAY - 3600 + 1  # 次の時刻は記録の期限に合わせる（hook を打った時刻から数えない）
    world.talk()
    assert world.methods == ["GET"]


def test_conversations_started_together_check_once(world):
    world.on = True
    for _ in range(3):
        world.hook("SessionStart")
    assert world.started == [world.runtime]
    world.started.append(world.runtime)  # 裏の処理が重なっても、先の記録があれば確かめ直さない

    world.background()

    assert world.methods == ["GET", "PATCH", "GET"]


def test_a_hook_that_loses_the_lock_neither_waits_nor_starts(world):
    path = training_watch.watch_path(state_dir(), world.runtime, world.env)
    path.parent.mkdir(parents=True)
    with signals.held(training_watch.watch_lock(path), 0) as got:
        assert got and world.hook() is None
    assert world.started == []


def test_a_failed_check_is_retried_after_the_interval_and_leaves_no_record(world):
    world.status = 503

    assert world.talk("SessionStart") is None and world.methods == ["GET"]

    assert not training.cache_path().exists()  # 起動の口がその場で確かめ直せるよう、確かめられない記録を残さない
    world.now = NOW + RETRY - 1
    assert world.talk() is None and world.methods == ["GET"]
    world.now, world.status = NOW + RETRY + 1, 200
    assert world.talk() is None and world.methods == ["GET", "GET"]
    assert training.refusal(world.runtime, world.now, world.env) is None


def test_a_setting_that_stays_on_is_told_once_with_the_place_to_turn_it_off(world):
    world.on, world.accepts = True, False
    world.talk("SessionStart")

    said = world.talk()

    assert "Off にできなかった" in said and training.off_by_hand(world.runtime) in said
    for i in range(1, 4):  # 確かめ直しても同じ知らせを重ねない
        world.now = NOW + (RETRY + 1) * i
        assert world.talk() is None
    world.accepts, world.now = True, world.now + RETRY + 1
    world.talk()
    assert "Off へ書き換えた" in world.talk()


def test_the_watch_follows_the_account_but_not_the_token(tmp_path):
    conf = tmp_path / "conf"
    conf.mkdir()
    env = {"CLAUDE_CONFIG_DIR": str(conf)}

    def path(**more: str) -> Path:
        return training_watch.watch_path(tmp_path, "claude", {**env, **more})

    (conf / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": "a"}}), encoding="utf-8")
    _claude_token(conf, "t1")
    first = path()
    _claude_token(conf, "t2")
    assert path() == first
    assert path(CLAUDE_CODE_USE_BEDROCK="1") != first and path(NDF_RELAY_PIN="key:k:g") != first
    (conf / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": "b"}}), encoding="utf-8")
    assert path() != first


def test_the_check_is_started_detached_with_the_conversation_environment(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(outbox.subprocess, "Popen", lambda argv, **kw: seen.update(argv=argv, **kw))

    START_CHECK("claude", {"CLAUDE_CONFIG_DIR": "conf"})

    assert training_check.__name__ in seen["argv"][-2] and seen["argv"][-1] == "claude"
    assert seen["start_new_session"] is True and seen["cwd"] is None and seen["env"]["CLAUDE_CONFIG_DIR"] == "conf"
