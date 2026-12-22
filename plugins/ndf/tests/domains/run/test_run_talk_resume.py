"""続ける会話（#6565）: 同じ会話のキーの 2 回目からの呼び出しが `claude -p --resume` で前の会話を続け、区切りで新しく始め、記録を残す期間だけ残す。

`claude -p` は起動せず、起動先を選んで呼ぶ所（`ai._call_usable`）を差し替える。会話の記録のファイルは、起動先の設定の保存先の下に作り物を置く。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters import claude
from ndf.core import settings
from ndf.domains.relay import observe
from ndf.domains.run import ai, flow, retention, steps, talk_form_decide, talks
from ndf.domains.run.ai import Talked
from ndf.domains.run.outside import ANSWER_SCHEMA, Answer, Outside
from ndf.domains.run.spend import of_reply

from .test_run import Fake, _with_phase, drive

GOOD = {"summary": "s", "pr_title": "t", "blocked": None, "unmet": [], "unmet_code": False, "approval_material": None}
KEY = "run:o/r:7"
BOUNDS = (3600.0, 200_000)


@pytest.fixture(autouse=True)
def _outside_container(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
    monkeypatch.delenv(settings.CONTAINER_ENV, raising=False)


def _setting(repo: Path, form: str) -> None:
    path = repo / ".ndf/settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "run": {"talk": form}}), encoding="utf-8")


def _ago(seconds: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat(timespec="seconds")


def _write_talk(path: Path, context: int) -> None:
    """文脈の量が `context` の応答 1 つを持つ、作り物の会話の記録。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    usage = {"input_tokens": context, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    path.write_text(json.dumps({"type": "assistant", "message": {"usage": usage}}) + "\n", encoding="utf-8")


class Claude:
    """起動先を選んで呼ぶ所の代わり。起動に渡した会話を覚え、決めた回答を順に返す。起動先の設定の保存先は `config`。"""

    def __init__(self, config: Path, replies: Optional[list[claude.ClaudeReply]] = None):
        self.config, self.replies, self.sessions = config, list(replies or []), []

    def __call__(self, call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, launch: ai.Launch) -> Any:
        self.sessions.append(launch.session)
        reply = self.replies.pop(0) if self.replies else _cumulative(1.0, 100)
        sid = launch.session.id if launch.session else None
        return reply._replace(session_id=reply.session_id or sid), of_reply(reply, False), "acc", {"CLAUDE_CONFIG_DIR": str(self.config)}


def _cumulative(usd: float, tokens: int) -> claude.ClaudeReply:
    """会話の始まりからの累計の額とトークンを持つ回答（`claude -p --resume` の結果の形）。"""
    models = {"m": {"inputTokens": tokens, "outputTokens": 0, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0}}
    return claude.ClaudeReply(True, GOOD, json.dumps(GOOD), usd, model_usage=models, session_cost_usd=usd)


def _call(repo: Path, prior: Optional[dict[str, Any]]) -> ai.Called:
    return ai.call_talk("q", repo, 60, ANSWER_SCHEMA, ai.Launch(None, "Read", talk=KEY, prior=prior))


def _prior(called: ai.Called, at: str) -> dict[str, Any]:
    assert called.talk is not None
    return {**called.talk._asdict(), "at": at}


@pytest.fixture
def fake(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Claude:
    _setting(repo, "resume")
    got = Claude(tmp_path / "config")
    monkeypatch.setattr(ai, "_call_usable", got)
    return got


def _transcript(fake: Claude, repo: Path, session: str) -> Path:
    return observe.transcript_path({"CLAUDE_CONFIG_DIR": str(fake.config)}, repo.resolve(), session)


# --- 続けるか新しく始めるかの判断（表） ----------------------------------

RESUMED = {"form": "resume", "session": "a"}


@pytest.mark.parametrize(
    ("form", "prior", "idle", "context", "expected"),
    [
        ("resume", None, 0, None, talk_form_decide.Carry(None)),  # 会話のキーの最初の呼び出し
        ("resume", {"form": "fresh", "session": None}, 0, 10, talk_form_decide.Carry(None)),  # 前は会話を残さない形
        ("resume", RESUMED, 60, 10, talk_form_decide.Carry("a")),
        ("resume", RESUMED, 3601, 10, talk_form_decide.Carry(None, "idle")),  # 前の呼び出しから 1 時間を過ぎた
        ("resume", RESUMED, 60, None, talk_form_decide.Carry(None, "lost")),  # 会話の記録を読めない
        ("resume", RESUMED, 60, 200_001, talk_form_decide.Carry(None, "context")),  # 文脈が上限を超えた
        ("fresh", RESUMED, 60, 10, talk_form_decide.Carry(None, "setting")),  # 設定を fresh に戻した
        ("fresh", None, 0, None, talk_form_decide.Carry(None)),
    ],
)
def test_前の会話を続けるか_新しく始める理由は_前の呼び出しと区切りで決まる(
    form: str, prior: Optional[dict[str, Any]], idle: float, context: Optional[int], expected: talk_form_decide.Carry
) -> None:
    assert talk_form_decide.carry(form, prior, idle, context, BOUNDS) == expected


@pytest.mark.parametrize(("idle", "context"), [(60, 10), (3601, 10), (60, None)])
def test_前の会話が文脈の上限を超えて失敗していれば_区切りによらず理由_context_で新しく始める(idle: float, context: Optional[int]) -> None:
    assert talk_form_decide.carry("resume", RESUMED, idle, context, BOUNDS, overflowed=True) == talk_form_decide.Carry(None, "context")


# --- 続ける会話の口 ----------------------------------


def test_同じ会話のキーの_2_回目は前の会話を_resume_で続け_使用量はこの呼び出しの分になる(repo: Path, fake: Claude) -> None:
    fake.replies = [_cumulative(1.0, 100), _cumulative(1.25, 130)]
    first = _call(repo, None)
    assert first.talk is not None and fake.sessions[0] == claude.Session(first.talk.session, False)
    _write_talk(Path(first.talk.transcript or ""), 1000)
    second = _call(repo, _prior(first, _ago(60)))
    assert fake.sessions[1] == claude.Session(first.talk.session, True)
    assert second.talk is not None and (second.talk.form, second.talk.session, second.talk.reset) == ("resume", first.talk.session, None)
    assert (second.spent.usd, second.spent.tokens.input_tokens) == (0.25, 30)  # 会話の累計から前の呼び出しまでの累計を引く


def test_会話の記録は起動先の設定の保存先のファイルを指し_続ける会話では消さない(repo: Path, fake: Claude) -> None:
    first = _call(repo, None)
    assert first.talk is not None and first.talk.session is not None
    assert first.talk.transcript == str(_transcript(fake, repo, first.talk.session))


@pytest.mark.parametrize(
    ("ago", "context", "written", "reset"),
    [(7200, 1000, True, "idle"), (60, 250_000, True, "context"), (60, 1000, False, "lost")],
)
def test_時間が過ぎた_文脈が上限を超えた_記録を読めないときは新しい会話を始め_理由を残す(
    repo: Path, fake: Claude, ago: float, context: int, written: bool, reset: str
) -> None:
    first = _call(repo, None)
    assert first.talk is not None
    if written:
        _write_talk(Path(first.talk.transcript or ""), context)
    second = _call(repo, _prior(first, _ago(ago)))
    assert second.talk is not None
    assert (second.talk.reset, fake.sessions[1].resume) == (reset, False)
    assert second.talk.session != first.talk.session
    assert second.spent.usd == 1.0  # 新しい会話の累計は、この呼び出しの分


def test_アカウントが替わっても読める会話はそのまま続ける(repo: Path, fake: Claude, tmp_path: Path) -> None:
    first = _call(repo, None)
    assert first.talk is not None
    _write_talk(Path(first.talk.transcript or ""), 1000)
    fake.config = tmp_path / "config"  # 登録済みのアカウントは会話の保存先（projects）を共有する
    second = _call(repo, _prior(first, _ago(60)))
    assert second.talk is not None and (second.talk.session, second.talk.reset) == (first.talk.session, None)


def test_替えたアカウントで前の会話を読めなければ新しい会話でもう一度呼び_理由を_account_にする(repo: Path, fake: Claude) -> None:
    first = _call(repo, None)
    assert first.talk is not None
    _write_talk(Path(first.talk.transcript or ""), 1000)
    missing = claude.ClaudeReply.failed(f"{claude.NO_CONVERSATION}: {first.talk.session}", "claude が終了コード 1 で終えた", 0.0)
    fake.replies = [missing, _cumulative(0.5, 50)]
    second = _call(repo, _prior(first, _ago(60)))
    assert [s.resume for s in fake.sessions[1:]] == [True, False]
    assert second.talk is not None and (second.talk.reset, second.answer) == ("account", GOOD)
    assert second.talk.session != first.talk.session


def _failed_talk(path: Path, context: int) -> None:
    """文脈の量が `context` の応答の後に、文脈の上限を超えて失敗した合成応答（使用量がどれも 0）を足した会話の記録（#6917）。"""
    _write_talk(path, context)
    zero = {"input_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    text = f"{claude.PROMPT_TOO_LONG} · the request is ~1184841 tokens (limit 1000000)"
    row = {
        "type": "assistant",
        "isApiErrorMessage": True,
        "message": {"model": "<synthetic>", "usage": zero, "content": [{"type": "text", "text": text}]},
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def test_前の会話が文脈の上限を超えて失敗した記録を持てば_流し直しは新しい会話で始める(repo: Path, fake: Claude) -> None:
    first = _call(repo, None)
    assert first.talk is not None
    _failed_talk(Path(first.talk.transcript or ""), 1000)
    second = _call(repo, _prior(first, _ago(60)))
    assert second.talk is not None
    assert (second.talk.reset, fake.sessions[1].resume) == ("context", False)
    assert second.talk.session != first.talk.session


def test_失敗した呼び出しの合成応答は文脈の量に数えず_前の応答の量を区切りに当てる(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    _failed_talk(path, 605_138)
    assert observe.context_tokens(path, 4096) == 605_138


def test_続けた会話が文脈の上限を超えて失敗したら_新しい会話でもう一度呼び_理由を_context_にする(repo: Path, fake: Claude) -> None:
    first = _call(repo, None)
    assert first.talk is not None
    _write_talk(Path(first.talk.transcript or ""), 1000)
    too_long = claude.ClaudeReply.failed(f"{claude.PROMPT_TOO_LONG} · the request is ~1185331 tokens", "claude が誤りで終えた", 0.0)
    fake.replies = [too_long, _cumulative(0.5, 50)]
    second = _call(repo, _prior(first, _ago(60)))
    assert [s.resume for s in fake.sessions[1:]] == [True, False]
    assert second.talk is not None and (second.talk.reset, second.answer) == ("context", GOOD)
    assert second.talk.session != first.talk.session


def test_設定を_fresh_に戻すと次の呼び出しから新しい会話になり_前の会話はそこで終わる(repo: Path, fake: Claude) -> None:
    first = _call(repo, None)
    assert first.talk is not None
    _write_talk(Path(first.talk.transcript or ""), 1000)
    _setting(repo, "fresh")
    second = _call(repo, _prior(first, _ago(60)))
    assert fake.sessions[1] is None  # 今の形は会話を指定せずに起動する
    assert second.talk == Talked(KEY, "fresh", None, None, "setting")
    calls = [_prior(first, "2026-12-01T00:00:00+00:00"), {**second.talk._asdict(), "at": "2026-12-01T00:10:00+00:00"}]
    (row,) = talks.rows([{**c, "step": "fix", "usd": 0.0} for c in calls], now=datetime(2026, 12, 2, tzinfo=timezone.utc))
    assert row["ended_at"] == "2026-12-01T00:10:00+00:00"


# --- 会話を続ける工程と、新しい会話のままの工程 ----------------------------------


class Talking(Fake):
    """工程の定義を覚え、続ける会話の記録を添えて回答する。レビューと切り替えに渡した工程の定義も覚える。"""

    def __init__(self, main: Path, transcript: Optional[Path] = None):
        super().__init__(main)
        self.steps: list[dict[str, Any]] = []
        self.others: list[dict[str, Any]] = []
        self.transcript = transcript

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        assert isinstance(step, dict)
        self.steps.append(step)
        talk = Talked(step["talk"], "resume", "s-1", transcript=None if self.transcript is None else str(self.transcript))
        return super().ask(prompt, worktree, step, env)._replace(talk=talk)

    def review(self, prompt: str, cwd: Path, step: object, schema: str) -> Any:
        assert isinstance(step, dict)
        self.others.append(step)
        return super().review(prompt, cwd, step, schema)

    def decide(self, prompt: str, cwd: Path, step: object, schema: str) -> Any:
        assert isinstance(step, dict)
        self.others.append(step)
        return super().decide(prompt, cwd, step, schema)


def test_直す工程には同じ会話のキーの前の呼び出しを渡して続けさせる(repo: Path) -> None:
    outside = Talking(repo)
    outside.failing = 1  # 検査が 1 回落ちて、直す工程が呼ばれる
    data = drive(repo, outside)
    assert len(outside.steps) == len(data["talk_calls"]) == 2  # 実装と、落ちた検査を直す工程
    assert outside.steps[0]["talk_prior"] is None
    assert outside.steps[1]["talk_prior"] == data["talk_calls"][0]


def test_レビューとモードの切り替えには会話のキーを渡さず_新しい会話のまま呼ぶ(repo: Path) -> None:
    _with_phase(repo, "initial")
    outside = Talking(repo)
    folder = repo / ".ndf/run"
    folder.mkdir()
    job = flow.Job.open(7, folder, repo, outside)
    flow.drive(job, flow.load("light"), steps.ACTIONS)
    assert "review" in outside.calls and outside.decided  # レビューと、デプロイの前のモードの切り替えを呼んだ
    assert all("talk" not in s for s in outside.others)
    assert outside.steps and all(s["talk"] == KEY for s in outside.steps)


class Overflowing(Fake):
    """実装は続ける会話の記録を残し、見分けはレビューを選び、レビューは本物の起動の組み立てを通る（起動先だけを `Claude` で差し替える）。"""

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        return super().ask(prompt, worktree, step, env)._replace(talk=Talked(KEY, "resume", "s-1"))

    def review(self, prompt: str, cwd: Path, step: Any, schema: str) -> Any:
        return Outside.review(self, prompt, cwd, step, schema)


def test_レビューが文脈の上限を超えて失敗した後の流し直しは_前の会話を続けず新しい会話で始まる(repo: Path, fake: Claude) -> None:
    """キューの `again`・`start` は、どちらも同じ `ndf run <番号>` の再実行（`World.launch`）なので、同じ道を通る（#6955）。"""
    outside = Overflowing(repo)
    outside.picks = ["review"]
    too_long = f"{claude.PROMPT_TOO_LONG} · the request is ~1351871 tokens (limit 1000000)"
    found = {"findings": []}
    fake.replies = [
        claude.ClaudeReply.failed(too_long, too_long, 0.0),
        claude.ClaudeReply(True, found, json.dumps(found), 0.1),
    ]
    stopped = drive(repo, outside)
    assert (stopped["status"], stopped["step"]) == ("stopped", "review") and claude.PROMPT_TOO_LONG in stopped["reason"]
    assert drive(repo, outside)["status"] == "done"
    assert fake.sessions == [None, None]  # 続ける会話を指定せずに起動する


# --- 残す期間と片付け ----------------------------------


def test_会話の記録は_Issue_の会話のキーが終わってから_14_日残し_その後に片付ける(repo: Path, tmp_path: Path) -> None:
    transcript = tmp_path / "projects" / "s-1.jsonl"
    _write_talk(transcript, 10)
    (transcript.with_suffix("") / "subagents").mkdir(parents=True)
    data = drive(repo, Talking(repo, transcript))
    closed = retention.closed_at(data)
    assert data["status"] == "done" and closed is not None
    ended = datetime.fromisoformat(closed)
    assert retention.drop_talks(repo / ".ndf/run", ended + timedelta(days=13)).paths == []
    assert transcript.is_file()
    assert retention.drop_talks(repo / ".ndf/run", ended + timedelta(days=15)).paths == [transcript]
    assert not transcript.exists() and not transcript.with_suffix("").exists()  # 隣のサブエージェントの記録も消す


def test_talks_は終わった時刻と消す予定の時刻を出し_期間を過ぎた会話の記録を_null_にする() -> None:
    calls = [
        {
            "step": "build",
            "key": KEY,
            "form": "resume",
            "session": "a",
            "at": "2026-12-01T00:00:00+00:00",
            "usd": 1.0,
            "transcript": "/t/a",
        },
        {"step": "fix", "key": KEY, "form": "resume", "session": "b", "at": "2026-12-01T02:00:00+00:00", "usd": 1.0, "transcript": "/t/b"},
    ]
    got = talks.rows(calls, now=datetime(2026, 12, 10, tzinfo=timezone.utc))
    assert [(r["session"], r["ended_at"], r["keep_until"], r["transcript"]) for r in got] == [
        ("a", "2026-12-01T02:00:00+00:00", "2026-12-15T02:00:00+00:00", "/t/a"),  # 同じキーで別の会話を始めた時に終わる
        ("b", None, None, "/t/b"),  # 続いている会話は消す予定が無い
    ]
    later = talks.rows(calls, now=datetime(2026, 12, 16, tzinfo=timezone.utc))
    assert later[0]["transcript"] is None


def test_判断の会話は期間を過ぎたら記録のファイルを消し_計画の呼び出しの記録からも外す(tmp_path: Path) -> None:
    old, live = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    _write_talk(old, 10)
    _write_talk(live, 10)
    judge = "supervisor:o/r:judge"
    calls = [
        {"key": judge, "form": "resume", "session": "a", "at": "2026-12-01T00:00:00+00:00", "usd": 1.0, "transcript": str(old)},
        {"key": judge, "form": "resume", "session": "b", "at": "2026-12-02T00:00:00+00:00", "usd": 1.0, "transcript": str(live)},
    ]
    assert talks.swept(calls, now=datetime(2026, 12, 10, tzinfo=timezone.utc)) == calls
    left = talks.swept(calls, now=datetime(2026, 12, 17, tzinfo=timezone.utc))
    assert [c["session"] for c in left] == ["b"] and not old.exists() and live.exists()
