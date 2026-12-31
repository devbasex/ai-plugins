"""公開の設定から外したキーが残っていても、hook は守りを続け、あることを計測の記録にだけ残す（#7719）。"""

from __future__ import annotations

from typing import Any

import pytest
from gone_rows import DAYS, put_rows, write_settings

from ndf.core import settings
from ndf.domains.ask import kids

from ._hooks import advise_text, bash, call_entry, deny_reason, make_repo, records, sample

GONE = {"queue": {"sample_days": 30}}
MERGE_FULL = {"queue": {"merge_full": 14}}  # 実際に外したキー（#7758）


@pytest.fixture
def host(tmp_path, monkeypatch):
    """所有PC の設定のファイルを書く口。外したキーは、改名表に差し込んだ作り物。"""
    put_rows(monkeypatch)
    folder = tmp_path / "config" / "ndf" / "settings"
    return lambda data, name="pc": write_settings(folder / f"{name}.json", data)


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repo")


def _ask(cwd) -> Any:
    questions = [{"question": "出してよい？", "header": "公開", "options": [{"label": "はい"}, {"label": "いいえ"}]}]
    payload = sample("claude", "PreToolUse", cwd, tool_name="AskUserQuestion", tool_input={"questions": questions})
    return deny_reason(call_entry("claude", "PreToolUse", payload))


def _start(cwd) -> str:
    return advise_text(call_entry("claude", "SessionStart", sample("claude", "SessionStart", cwd, source="startup"))) or ""


def _say(cwd) -> dict[str, Any]:
    return call_entry("claude", "UserPromptSubmit", sample("claude", "UserPromptSubmit", cwd)) or {}


def _put_stage(host, monkeypatch, where: str, stage: str, extra: dict[str, Any]) -> None:
    host({**extra, **({"kids": {"stage": stage}} if where == "pc" else {})})
    if where == "user":
        host({"kids": {"stage": stage}}, "user")
    if where == "env":
        monkeypatch.setenv("NDF_KIDS_STAGE", stage)


@pytest.mark.parametrize("where", ["pc", "user", "env"])
def test_キッズモードの守りは_外したキーと並んでも変わらない(host, repo, monkeypatch, where):
    seen = []
    for extra in ({}, GONE, MERGE_FULL):
        _put_stage(host, monkeypatch, where, "g3", extra)
        seen.append((_ask(repo), _start(repo).split("\n\n", 1)[0]))
    assert seen[0] == seen[1] == seen[2]
    assert seen[1][0] and seen[1][1].startswith("【ndf-kids】")  # 質問を止め、子ども向けの指示を入れている


@pytest.mark.parametrize("where", ["pc", "user", "env"])
def test_誤った段は_外したキーと並んでも断る(host, repo, monkeypatch, where):
    for extra in (GONE, MERGE_FULL):
        _put_stage(host, monkeypatch, where, "g99", extra)
        assert _say(repo)["decision"] == "block"


def test_ビギナーの段の操作の守りも変わらない(host, repo):
    seen = []
    for extra in ({}, GONE):
        host({**extra, "features": {"beginner_mode": True}, "beginner": {"stage": "grade2"}}, "user")
        seen.append(deny_reason(call_entry("claude", "PreToolUse", bash(repo, "gh repo edit --visibility public"))))
    assert seen[0] is not None and seen[1] is not None


def test_通知の宛て先も変わらない(host, repo):
    host({**GONE, "notify": {"slack_channel": "C1"}})
    assert settings.notify_env(repo, settings.os.environ)["SLACK_CHANNEL_ID"] == "C1"


def test_外したキーの名前とファイルを記録に残し_値は残さない(host, repo):
    _say(repo)
    assert "settings_gone" not in records()[-1]["notes"]
    path = host(GONE)
    write_settings(repo / ".ndf" / "settings.json", GONE)
    _say(repo)
    assert records()[-1]["notes"]["settings_gone"].splitlines() == [f"{DAYS}: {path}", f"{DAYS}: .ndf/settings.json"]


def test_検出に失敗しても_守りの結果は変わらず_失敗を記録する(host, repo, monkeypatch):
    host({**GONE, "kids": {"stage": "g3"}})
    before = _ask(repo)

    def boom(*_args: Any) -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(settings, "gone_from", boom)
    assert before and _ask(repo) == before
    assert records()[-1]["notes"]["settings_gone_failed"] == "RuntimeError"
    assert kids.is_child_session(settings.opened_from(repo, settings.os.environ))
