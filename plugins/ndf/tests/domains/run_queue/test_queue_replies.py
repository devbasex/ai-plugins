"""人の回答の知らせ: 届いた回答・受けなかった回答・反映できなかった回答を、窓口の会話へ 1 件につき 1 回だけ知らせる（#7633）。"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.ask import files, intake, play, setting_choice, store
from ndf.domains.hooks import organizer
from ndf.domains.queue import answers, decisions, events, observe, plan, replies, shape, verifications, wait
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue.setting_patrol_drafts import REPAIR_SOURCE
from ndf.domains.relay import queue_window
from ndf.domains.run import on_github

from .test_queue_approval_answers import _wait_for
from .test_queue_decisions import DECIDE, World, _answer, main  # noqa: F401 フィクスチャ
from .test_queue_operations import _request
from .test_queue_plan import WAITING, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_wait import _limit

WINDOW = "window-now"


class Planned(World):
    """判断の回答を渡せる、条件待ちの Issue 123 を持つ偽の外の口。`fault` があれば回答を Issue に反映できない。"""

    def __init__(self, answers: Any = ()) -> None:
        super().__init__()
        self.answers = list(answers)
        self.fault: Optional[str] = None

    def apply_decision(self, main: str, question: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
        if self.fault is not None:
            raise RuntimeError(self.fault)
        return super().apply_decision(main, question)

    def apply_verification(self, main: str, question: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
        return verifications.change_issue(question, self.issues)


def _put(repo: Path, session: Optional[str] = None, **fields: Any) -> str:
    """質問を残し、ID を返す。`fields` を省けば、Issue 123 の決めること。"""
    question = decisions.decision_question(str(repo), 123, "https://github.com/o/r/issues/123", DECIDE)
    if fields:
        del question["decide"]
    return str(store.keep_question(places.prepare("ndf-ask", repo), {**question, **fields}, repo, session)["id"])


def _reply(repo: Path, ident: str, option: str, note: Optional[str] = None, by: str = "オーナー") -> store.Settled:
    return store.settle(places.resolve("ndf-ask", repo), ident, store.ANSWERED, {"option": option, "note": note, "by": by})


def _state(repo: Path, **entry: Any) -> dict[str, Any]:
    return {**shape.initial(), "repos": {str(repo): {**shape.new_entry(), "authors": "all", replies.SINCE: "t", **entry}}}


def _tell(state: dict[str, Any], repo: Path, window: Any = None, resting: bool = False) -> list[dict[str, Any]]:
    """周 1 回分の知らせを足し、計画に残る知らせを返す。"""
    entry = state["repos"][str(repo)]
    faults = entry.get(replies.FAULTS, {})
    replies.begin_cycle(state, str(repo), entry)
    entry[replies.FAULTS] = faults
    replies.note_replies(state, str(repo), entry, window, resting)
    return _told(state)


def _told(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in events.events_of(state) if e["kind"] == events.HUMAN_ANSWERED]


@pytest.mark.parametrize(
    ("option", "role", "follow"),
    [
        (decisions.APPROVE, replies.WORKER, "作業を始める"),
        (decisions.CHANGE, replies.WORKER, "直す所を直す"),
        (decisions.DROP, replies.ORGANIZER, "始まる作業は無い"),
    ],
)
def test_承認にも変更要求にも作らないにも_待ちが戻り_回答の中身と次に対応する役が載る(
    main: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    option: str,
    role: str,
    follow: str,
) -> None:
    folder, world = places.prepare("ndf-queue", main), Planned([answer()])
    ident = _put(main)
    note = "表の 3 行目の語を直す\n2 行目もそろえる"
    _reply(main, ident, option, note)
    state = plan.turn(folder, world, [str(main)])
    _limit(monkeypatch, 0.2)
    seen = wait.wait_events(folder, 0, lambda: True)
    (event,) = _told(state)
    assert (seen.why, event["name"], event["reply"]["role"]) == (wait.EVENT, "#123", role)
    question = files.question_at(places.resolve("ndf-ask", main), ident)
    assert question is not None
    wanted = [ident, "#123", option, note, "オーナー", question["answer"]["at"], question["delivered_at"], role, follow]
    assert [w for w in wanted if w not in event["reason"]] == []
    got = wait.wait_result("supervisor", seen)
    assert queue_cli.result.emit(got) == 0  # 結果のスキーマに通る
    assert files.REPORT in got["summary"]


@pytest.mark.parametrize("source", [setting_choice.SOURCE, REPAIR_SOURCE])
def test_設定の質問への回答は_次の設定の調べが受けると知らせる(main: Path, source: str) -> None:  # noqa: F811
    state = _state(main)
    _reply(main, _put(main, source=source), decisions.APPROVE)
    (event,) = _tell(state, main)
    assert event["reply"]["role"] == replies.WORKER and "設定の調べ" in event["reason"]


def test_流し直しでも計画の再開でも同じ回答は_1_回だけ知らせる(main: Path) -> None:  # noqa: F811
    state = _state(main)
    _reply(main, _put(main), decisions.APPROVE)
    before = json.loads(json.dumps(state))
    assert len(_tell(state, main)) == 1
    assert len(_tell(before, main)) == 1  # 事象が残る前に落ちた周は、受け取り済みの回答をもう一度知らせる
    assert len(_tell(state, main)) == 1
    state["events"] = []  # 古い事象を捨てた後
    assert _tell(state, main) == []


def test_続けて届いた回答は_1_回の待ちの結果に_1_件ずつ載る(main: Path) -> None:  # noqa: F811
    state = _state(main)
    _reply(main, _put(main), decisions.CHANGE, "1 つ目")
    _reply(main, _put(main), decisions.CHANGE, "2 つ目")
    _tell(state, main)
    seen = wait.Seen(state, events.events_of(state), 0, events.last_number(state), wait.EVENT)
    said = [i["reason"] for i in wait.wait_result("supervisor", seen)["items"]]
    assert len(said) == 2 and "1 つ目" in said[0] and "2 つ目" in said[1]


@pytest.mark.parametrize("option", ["期待どおり", "期待と違う", "できない"])
def test_検証リクエストの回答も知らせる(main: Path, option: str) -> None:  # noqa: F811
    folder, world = places.prepare("ndf-queue", main), Planned([answer()])
    ident = _request(main)
    _reply(main, ident, option, "色が違う")
    (event,) = _told(plan.turn(folder, world, [str(main)]))
    assert (event["reply"]["id"], event["reply"]["option"], event["name"]) == (ident, option, "#123")


def test_遊んで確かめる質問と棚卸しの質問の回答も知らせる(main: Path) -> None:  # noqa: F811
    state = _state(main)
    _reply(main, _put(main, source=play.SOURCE), decisions.APPROVE)
    _reply(main, _put(main, source="ndf-stocktake"), decisions.APPROVE)
    assert ["ndf run" in e["reason"] for e in _tell(state, main)] == [True, False]


def test_会話が自分で受け取る回答は計画から重ねず_前に窓口だった会話が出した質問は今の窓口へ知らせる(main: Path) -> None:  # noqa: F811
    state, window = _state(main), {"session": WINDOW, "after": 0, "former": ["old"]}
    mine, old = _put(main, WINDOW), _put(main, "old")
    _reply(main, mine, decisions.APPROVE)
    _reply(main, old, decisions.APPROVE)
    assert [e["reply"]["id"] for e in _tell(state, main, window)] == [old]
    folder = places.resolve("ndf-ask", main)
    assert [q["id"] for q in files.receive_answers(folder.parent, WINDOW)] == [mine]
    assert files.receive_answers(folder.parent, "old") == []  # 計画が知らせた回答を、前の会話へ重ねない
    assert len(_tell(state, main, window)) == 1


def _answered_ago(monkeypatch: pytest.MonkeyPatch, repo: Path, session: str, seconds: float) -> str:
    """会話 `session` が出した質問への、`seconds` 秒前の回答を残す。"""
    ident = _put(repo, session)
    at = (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()
    with monkeypatch.context() as patched:
        patched.setattr(files, "now", lambda: at)
        _reply(repo, ident, decisions.APPROVE)
    return ident


def test_窓口になったことの無い会話が決めた時間のあいだ受け取らない回答は_今の窓口へ_1_回だけ知らせる(
    main: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state, window, limit = _state(main), {"session": WINDOW, "after": 0}, limits.seconds(replies.UNRECEIVED)
    _answered_ago(monkeypatch, main, "alive", limit / 2)
    ended = _answered_ago(monkeypatch, main, "ended", limit + 1)
    assert _tell(state, main) == []  # 知らせる窓口がまだ無い
    for _ in range(2):
        assert [e["reply"]["id"] for e in _tell(state, main, window)] == [ended]
    assert files.receive_answers(places.resolve("ndf-ask", main).parent, "ended") == []  # 後で再開した会話へ重ねない


def test_会話が自分で受け取った回答は_決めた時間が過ぎても窓口へ重ねない(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    ident = _answered_ago(monkeypatch, main, "other", limits.seconds(replies.UNRECEIVED) + 1)
    assert [q["id"] for q in files.receive_answers(places.resolve("ndf-ask", main).parent, "other")] == [ident]
    assert _tell(_state(main), main, {"session": WINDOW, "after": 0}) == []


def test_オーガナイザーが回答した質問は知らせない(main: Path) -> None:  # noqa: F811
    state = _state(main)
    _reply(main, _put(main), decisions.APPROVE, by=intake.ORGANIZER)
    assert _tell(state, main) == []


def test_終わった質問への回答は_受けなかった理由を添えて_1_回だけ知らせる(main: Path) -> None:  # noqa: F811
    state, folder = _state(main), places.prepare("ndf-ask", main)
    gone, done = _put(main), _put(main)
    store.settle(folder, gone, store.RETRACTED, {"reason": "設計が変わった"})
    _reply(main, done, decisions.APPROVE)
    for _ in range(2):  # 同じ回答をもう一度送っても重ねない
        assert not _reply(main, gone, decisions.APPROVE).applied
        assert not _reply(main, done, decisions.DROP).applied
    told = _tell(state, main)
    refused = {e["reply"]["id"]: e["reply"]["refused"] for e in told if e["reply"]["refused"]}
    assert "取り下げ済み" in refused[gone] and "設計が変わった" in refused[gone] and "回答済み" in refused[done]
    assert len(told) == 3 and len(_tell(state, main)) == 3


@pytest.mark.parametrize("session", [None, WINDOW])
def test_回答を_Issue_に反映できなければ理由を添えて知らせ_計画は止まらない(
    main: Path,  # noqa: F811
    session: Optional[str],
) -> None:
    folder, world = places.prepare("ndf-queue", main), Planned([answer(queue=[5])])
    _reply(main, _put(main, session), decisions.APPROVE)
    world.fault = "HTTP 502"
    state = plan.turn(folder, world, [str(main)])
    (event,) = _told(state)
    assert "RuntimeError: HTTP 502" in event["reason"] and "やり直す" in event["reason"]
    assert ("launch", 5) in world.calls  # ほかの作業は知らせを待たずに流れる


def test_すぐに始まらない回答は何を待つかを書く(main: Path) -> None:  # noqa: F811
    _reply(main, _put(main), decisions.APPROVE)
    (event,) = _tell(_state(main, queue=[7, 123]), main)
    assert "キューの 2 番目" in event["reason"]
    _reply(main, _put(main), decisions.APPROVE)
    event = _tell(_state(main, queue=[123]), main, resting=True)[-1]
    assert "再開を待つ" in event["reason"]


def _answer_message(repo: Path, **fields: Any) -> dict[str, Any]:
    row = {"kind": answers.ANSWER, "repo": str(repo), "target": 1, "head": "abc1234", "approved": True, "reason": None}
    return {**row, "at": "2026-12-30T00:00:00+00:00", **fields}


def _asking(repo: Path) -> dict[str, Any]:
    row = {"issue": 1, "step": None, "question": "承認するか", "approval": {"head": "abc1234def"}, "held": None}
    return _state(repo, approvals=[row])


@pytest.mark.parametrize(
    ("fields", "wanted"),
    [
        ({}, ["承認する", "ワーカー", "すぐに ndf run の続きを起動"]),
        ({"approved": False, "reason": "文言を直す"}, ["却下", "文言を直す", "ワーカー"]),
        ({"head": "9999999"}, ["反映できなかった", "今の先頭", "オーガナイザー"]),  # リクエストが変わっていた
        ({"refused_why": "本人の回答の証拠が無い"}, ["反映できなかった（本人の回答の証拠が無い）"]),
    ],
)
def test_ndf_run_の承認への回答は_受けても受けなくても知らせる(main: Path, fields: Any, wanted: list[str]) -> None:  # noqa: F811
    state = _asking(main)
    plan._absorb(state, _answer_message(main, **fields))
    (event,) = _tell(state, main)
    assert [w for w in ["2026-12-30T00:00:00+00:00", *wanted] if w not in event["reason"]] == []
    assert len(_tell(state, main)) == 1


@pytest.mark.parametrize(("approved", "follow"), [(True, "すぐに版上げの続きを起動"), (False, "版上げを止めた")])
def test_リリースの承認への回答も知らせる(main: Path, approved: bool, follow: str) -> None:  # noqa: F811
    run = shape.release_row("minor", shape.WAITING, approval={"head": "abc1234def", "pr": "u", "version": "1.1.0"})
    state = _state(main, release_run=run)
    plan._absorb(state, _answer_message(main, target=answers.RELEASE, approved=approved, reason=None if approved else "後で"))
    (event,) = _tell(state, main)
    assert follow in event["reason"]


class OnGitHub(Planned):
    """GitHub の上の承認かマージが済んだ外の口。`ended` は、外で終わった PR。"""

    ended: Optional[on_github.Ended] = None

    def settled_on_github(self, repo: str, note: Any) -> bool:
        return True

    def pull_ended(self, repo: str, url: str) -> Optional[on_github.Ended]:
        return self.ended


@pytest.mark.parametrize(
    ("ended", "said"),
    [
        (None, "レビューで承認された"),
        (on_github.Ended(True, "外でマージされた"), "外でマージされた"),
        (on_github.Ended(False, "マージされずに閉じられた"), "マージされずに閉じられた"),
    ],
)
@pytest.mark.parametrize("target", ["issue", "release"])
def test_GitHub_の上で承認が済むと_1_件だけ知らせる(main: Path, target: str, ended: Any, said: str) -> None:  # noqa: F811
    note = on_github.wait_note(on_github.REVIEW, "o/r", 9, "a" * 40)
    approval = {"head": "a" * 40, "pr": note["url"], "version": "1.1.0", on_github.KEY: note}
    if target == "issue":
        state = _asking(main)
        state["repos"][str(main)]["approvals"][0]["approval"] = approval
    else:
        state = _state(main, release_run=shape.release_row("minor", shape.WAITING, approval=approval))
    entry, world = state["repos"][str(main)], OnGitHub()
    world.ended = ended
    for _ in range(2):
        replies.begin_cycle(state, str(main), entry)
        observe._resume_settled(world, str(main), entry)  # type: ignore[arg-type]
        replies.note_replies(state, str(main), entry, None, False)
        (event,) = _told(state)
    name, follow = ("#1", "すぐに ndf run の続きを起動") if target == "issue" else ("版上げ", "すぐに版上げの続きを起動")
    assert name in event["name"] and said in event["reason"] and follow in event["reason"]


def test_人の要望が計画の質問に回答していれば知らせ_窓口の会話が自分で伝えた回答は重ねない(main: Path) -> None:  # noqa: F811
    state, window = _asking(main), {"session": WINDOW, "after": 0}
    wish = {"kind": "request", "repo": str(main), "text": "#1 を承認する", "at": "t"}
    plan._absorb(state, {**wish, "text": "#9 を流す"})
    plan._absorb(state, {**wish, "session": WINDOW})
    plan._absorb(state, {**wish, "said_by": "organizer"})
    assert _tell(state, main, window) == []
    plan._absorb(state, wish)
    (event,) = _tell(state, main, window)
    assert "#1 を承認する" in event["reason"] and event["reply"]["role"] == replies.REFEREE


def test_休んでいる計画に届いた承認で_作業は待たずに始まり_知らせも届く(
    main: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(answers, "SHORTEST_HEAD", 3)
    folder, world = places.prepare("ndf-queue", main), Planned([answer(queue=[1])])
    plan.turn(folder, world, [str(main)])
    world.states[1] = WAITING
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(folder, world)))
    resting.start()
    _wait_for(folder, lambda data: data["repos"][str(main)]["approvals"])
    plan.send_message(folder, _answer_message(main, head="abc"))
    resting.join(60)
    assert len(_told(done[0])) == 1 and ("answer", 1, True, None) in world.calls


def test_コマンドが断った人の回答は計画へ渡し_AI_が打った回答は渡さない(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(queue_cli, "_planned_entry", lambda _folder, _main: _asking(main)["repos"][str(main)])
    monkeypatch.setattr(queue_cli.plan, "send_message", lambda _folder, message, tries: sent.append(message))
    args = SimpleNamespace(approve=None, reject=1, head="9999999", reason="直す", guardian=False, by=None)
    for ai in (False, True):
        monkeypatch.setattr(queue_cli.window_kind, "ai_session", lambda _env, ai=ai: ai)
        assert queue_cli._send_answer(main, main, args) != 0  # type: ignore[arg-type]
    assert [("違う" in m[answers.REFUSED], m["reason"]) for m in sent] == [(True, "直す")]


# --- 窓口 --------------------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["claim", "leave", "gone"])
def test_窓口が替わる間に届いた回答は_次の窓口が最初の待ちで受け取る(
    main: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    folder, state = places.prepare("ndf-queue", main), _state(main)
    events.add_event(state, events.DONE, str(main), "#1")
    queue_window.claim(folder, "old", main, 1)
    if how == "leave":
        queue_window.leave_window(folder, "old")
    if how == "gone":
        queue_window.close_window(folder, 1, 1)
    _reply(main, _put(main), decisions.APPROVE)
    _tell(state, main)
    events.add_event(state, events.DONE, str(main), "#2")
    monkeypatch.setattr(wait.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    queue_window.claim(folder, WINDOW, main, wait.first_unread(folder))
    assert wait.first_wait(folder)["argv"][-2:] == ["--after", "1"]  # 案内する最初の待ちが、渡していない回答を飛ばさない
    window = queue_window.read_window(folder)
    assert window is not None and (window["after"], window["former"]) == (1, ["old"])
    _limit(monkeypatch, 0.2)
    seen = wait.wait_events(folder, window["after"], lambda: True)
    assert [e["kind"] for e in seen.found] == [events.HUMAN_ANSWERED, events.DONE]
    queue_window.move_after(folder, WINDOW, seen.last)
    queue_window.claim(folder, "next", main, wait.first_unread(folder))  # 渡した回答は、次の窓口へ重ねない
    assert queue_window.read_window(folder)["after"] == seen.last  # type: ignore[index]


def test_番号を省いた待ちは_窓口へまだ渡していない回答から返す(
    main: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder, state = places.prepare("ndf-queue", main), _state(main)
    queue_window.claim(folder, WINDOW, main, 0)
    _reply(main, _put(main), decisions.APPROVE)  # 応答の途中で、待ちを張っていない間に届いた
    _tell(state, main)
    monkeypatch.setattr(wait.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(queue_cli.runner, "starting", lambda _folder: True)
    monkeypatch.setattr(queue_cli.queue_window, "session_of", lambda _env: WINDOW)
    _limit(monkeypatch, 0.2)
    assert queue_cli._wait_and_report(folder, None) == 0
    assert '"woke_by": "event"' in capsys.readouterr().out


# --- 会話への案内 ---------------------------------------------------------------------------------


def test_hook_の案内と_Skill_が_すぐに利用者へ報告させる() -> None:
    row = {"kind": "issue", "name": "#1", "result": events.HUMAN_ANSWERED, "reason": "x"}
    rows = [{"name": name, **command} for name, command in organizer.catalog()["commands"].items()]
    skill = (organizer.CATALOG.parent / "SKILL.md").read_text(encoding="utf-8")
    for text in (organizer.hint_lines({"items": [row]}, rows), skill, files.REPORT):
        assert [w for w in ("だれ", "いつ受け取り", "何をするか", "利用者へ報告", "何を待っているか") if w not in text] == []
