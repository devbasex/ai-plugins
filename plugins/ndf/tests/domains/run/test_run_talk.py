"""AI の呼び出しの共通の口（#6564）: 会話のキー・形を決める判断・形ごとの口・設定・会話の記録と `talks`。

設定を書かなければ AI の起動の引数と結果が今と同じであることを確かめる。続ける会話（`resume`）は test_run_talk_resume.py が確かめる。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters import claude
from ndf.core import settings
from ndf.domains.run import ai, report, talk_form_decide, talks
from ndf.domains.run.ai import Failed, Talked
from ndf.domains.run.outside import ANSWER_SCHEMA, Answer
from ndf.domains.run.spend import Spend

from .test_run import Fake, drive

GOOD = {"summary": "s", "pr_title": "t", "blocked": None, "unmet": [], "unmet_code": False, "approval_material": None}
KEY = "run:o/r:7"


@pytest.fixture(autouse=True)
def _outside_container(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
    monkeypatch.delenv(settings.CONTAINER_ENV, raising=False)


def _put(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, **data}), encoding="utf-8")


# --- 形を決める判断（表） ----------------------------------


@pytest.mark.parametrize(
    ("setting", "key", "expected"),
    [
        ("fresh", None, talk_form_decide.Form("fresh")),  # 会話のキーが無ければ、設定に依らず今の形
        ("resume", None, talk_form_decide.Form("fresh")),
        ("fresh", KEY, talk_form_decide.Form("fresh")),  # 作ってある形はそのまま
        ("resume", KEY, talk_form_decide.Form("resume")),
        ("keep", KEY, talk_form_decide.Form("fresh", "unbuilt")),  # まだ作っていない形は今の形へ戻し、理由を残す
        ("keep", "supervisor:o/r:judge", talk_form_decide.Form("fresh", "unbuilt")),
        ("compare", "supervisor:o/r:judge", talk_form_decide.Form("fresh", None, "fresh")),  # 計画の判断は fresh で呼ぶ（#7567）
        ("ab", KEY, talk_form_decide.Form("fresh", None, "fresh")),  # A/B テストで群が渡されていなければ fresh の群（#6567）
    ],
)
def test_形は会話のキーと設定の値で決まる(setting: str, key: Optional[str], expected: talk_form_decide.Form) -> None:
    assert talk_form_decide.decide(setting, key) == expected


def test_会話のキーは_Issue_ごとと判断のリポジトリごとで_形を決める設定のキーが分かれる() -> None:
    assert talk_form_decide.run_key("o/r", 7) == KEY
    assert talk_form_decide.judge_key("o/r") == "supervisor:o/r:judge"
    assert talk_form_decide.setting_key(KEY) == "run.talk"
    assert talk_form_decide.setting_key("supervisor:o/r:judge") == "queue.judge_talk"


def test_作ってある形ごとに口があり_設定のスキーマの選べる値は形と_ab_である() -> None:
    assert set(ai.CALLERS) == set(talk_form_decide.ARMS)
    assert talk_form_decide.FORMS == (*talk_form_decide.ARMS, talk_form_decide.AB)
    found = settings.definition("run.talk")
    assert (found.schema["enum"], found.schema["default"]) == (list(talk_form_decide.FORMS), "fresh")


# --- 形ごとの口と、回答の形の確かめ ----------------------------------


def _reply(answer: Any, ok: bool = True) -> claude.ClaudeReply:
    return claude.ClaudeReply(ok, answer, json.dumps(answer), 0.0, None if ok else "落ちた", session_id="s-1")


def _swap(monkeypatch: pytest.MonkeyPatch, reply: claude.ClaudeReply, session: Optional[str]) -> list[ai.Launch]:
    """今の形の口を、回答 `reply` と会話の ID `session` を返す偽の口に差し替える。呼んだときの起動の選び方を返す。"""
    seen: list[ai.Launch] = []

    def caller(call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, launch: ai.Launch) -> ai.Reached:
        seen.append(launch)
        return ai.Reached(reply, Spend(0.3), "acc", session)

    monkeypatch.setitem(ai.CALLERS, "fresh", caller)
    return seen


def test_差し替えた口の回答と会話の記録が返る(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _swap(monkeypatch, _reply(GOOD), "s-1")
    got = ai.call_talk("q", repo, 60, ANSWER_SCHEMA, ai.Launch(None, "Read", talk=KEY))
    assert got == ai.Called(GOOD, Spend(0.3), "acc", Talked(KEY, "fresh", "s-1"))
    assert ai.call_ai("q", repo, 60, ANSWER_SCHEMA, ai.Launch(None, "Read")) == (GOOD, Spend(0.3), "acc")  # キーが無ければ記録は無い


@pytest.mark.parametrize(("reply", "said"), [(_reply({"summary": "s"}), "決まった形でない"), (_reply(None, ok=False), "失敗した")])
def test_どの口でも_回答が無いか決まった形でなければ_使用量とアカウントを持って失敗する(
    repo: Path, monkeypatch: pytest.MonkeyPatch, reply: claude.ClaudeReply, said: str
) -> None:
    _swap(monkeypatch, reply, None)
    with pytest.raises(Failed, match=said) as caught:
        ai.call_talk("q", repo, 60, ANSWER_SCHEMA, ai.Launch(None, "Read", talk=KEY))
    assert (caught.value.spent, caught.value.account) == (Spend(0.3), "acc")


# --- 設定を書かなければ今と同じ ----------------------------------


def test_設定を書かなければ_会話のキーがあっても起動の引数と結果が今と同じ(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def launch(call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, how: ai.Launch) -> Any:
        seen.append(claude.claude_args(call))
        return _reply(GOOD), Spend(0.4), None, {}

    monkeypatch.setattr(ai, "_call_usable", launch)
    before = ai.call_ai("q", repo, 60, ANSWER_SCHEMA, ai.Launch(None, "Read"))
    after = ai.call_talk("q", repo, 60, ANSWER_SCHEMA, ai.Launch(None, "Read", talk=KEY))
    assert seen[0] == seen[1]
    assert (after.answer, after.spent, after.account) == before
    assert after.talk == Talked(KEY, "fresh", None)  # 今の形は会話を残さないので、会話の ID を持たない


def test_まだ作っていない形を設定に書くと_使える値を添えて断り_AI_を呼ばない(repo: Path) -> None:
    _put(repo / ".ndf/settings.json", {"run": {"talk": "keep"}})
    outside = Fake(repo)
    data = drive(repo, outside)
    assert data["status"] == "stopped" and "run.talk" in data["reason"] and "選べる値は fresh" in data["reason"]
    assert outside.calls == []


def test_所有PC_に判断の形を書いても_まだ作っていない形なら使える値を添えて断る(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _put(Path(os.environ["XDG_CONFIG_HOME"]) / "ndf" / "settings" / "pc.json", {"queue": {"judge_talk": "keep"}})
    _swap(monkeypatch, _reply(GOOD), None)
    with pytest.raises(settings.SettingsError, match="選べる値は fresh"):
        ai.call_talk("q", repo, 60, ANSWER_SCHEMA, ai.Launch(None, "Read", talk="supervisor:o/r:judge"))


# --- 会話の記録と talks ----------------------------------


class Talking(Fake):
    """工程の定義を覚え、会話の記録 `talk` を添えて回答する。"""

    def __init__(self, main: Path, talk: Optional[Talked]):
        super().__init__(main)
        self.steps: list[dict[str, Any]] = []
        self.talk = talk

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        assert isinstance(step, dict)
        self.steps.append(step)
        return super().ask(prompt, worktree, step, env)._replace(talk=self.talk)


def test_実装の_AI_に会話のキーを渡し_記録に会話のキー_形_会話の_ID_を残す(repo: Path) -> None:
    outside = Talking(repo, Talked(KEY, "fresh", None))
    data = drive(repo, outside)
    assert data["status"] == "done" and outside.steps[0]["talk"] == KEY
    (called,) = data["talk_calls"]
    assert {k: called[k] for k in ("step", "key", "form", "session", "fallback", "usd")} == {
        "step": "build", "key": KEY, "form": "fresh", "session": None, "fallback": None, "usd": 0.5,
    }  # fmt: skip


def test_status_は_1_件を指せば_会話を残す形の会話だけを_talks_に出し_結果のスキーマに通る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.checks import spec_model
    from ndf.domains.run import cli as run_cli

    drive(repo, Talking(repo, Talked(KEY, "resume", "s-9")), 7)  # 後の Issue で作る形の記録を、先に読めること
    drive(repo, Talking(repo, Talked("run:o/r:8", "fresh", None)), 8)
    monkeypatch.chdir(repo)
    shown = {}
    for number in (7, 8):
        assert run_cli.main(["--status", str(number)]) == 0
        out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        spec_model.result_validator("run").validate(out)
        (shown[number],) = out["items"]
    (talk,) = shown[7]["talks"]
    assert (talk["key"], talk["form"], talk["session"], [c["step"] for c in talk["calls"]]) == (KEY, "resume", "s-9", ["build"])
    assert shown[8]["talks"] == []  # 今の形は会話の記録を残さないので出さない
    assert "talks" not in report.progress_rows(repo / ".ndf/run", [7, 8])[0]  # 一覧では出さない


def test_talks_は会話のキーと会話の_ID_ごとにまとめる() -> None:
    calls = [
        {"step": "build", "key": KEY, "form": "resume", "session": "a", "at": "t1", "usd": 1.0},
        {"step": "fix", "key": KEY, "form": "resume", "session": "a", "at": "t2", "usd": 2.0, "fallback": None},
        {"step": "docs", "key": KEY, "form": "resume", "session": "b", "at": "t3", "usd": 3.0},
        {"step": "check", "key": KEY, "form": "fresh", "session": None, "at": "t4", "usd": 4.0},
    ]
    got = talks.rows(calls)
    assert [(t["session"], t["started_at"], [c["step"] for c in t["calls"]]) for t in got] == [
        ("a", "t1", ["build", "fix"]),
        ("b", "t3", ["docs"]),
    ]
