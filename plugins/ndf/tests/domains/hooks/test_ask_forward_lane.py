"""質問の guard `ask-forward` の、レーンの会話とレーンでない会話の扱い（#4304）。

レーンでは区分の無い質問（I3）と、読み手役の記録の無い質問（I5）を拒否し、拒否が上限を越えたら `denied.json` を書く。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf.domains.hooks import tables
from ndf.domains.hooks.guards import ask
from ndf.domains.hooks.guards import reading_check as rc
from ndf.domains.records import reading
from ndf.domains.records import reading_decide as rd
from ndf.domains.relay import signals

from ._hooks import LAUNCH, call_entry, deny_reason, make_repo, records, sample

QUESTIONS = [{"question": "どちらで進めるか", "header": "進め方", "options": [], "multiSelect": False}]


@pytest.mark.parametrize("under_relay", [True, False], ids=["relay", "outside"])
def test_a_question_without_a_source_passes_outside_a_lane(tmp_path, monkeypatch, under_relay):
    # 退行テスト: レーンでない会話の区分（metadata.source）の無い質問は通し、中継の下なら質問を書く
    relay = tmp_path / "relay"
    relay.mkdir()
    if under_relay:
        signals.set_launch(relay, LAUNCH)
        monkeypatch.setenv("NDF_RELAY_DIR", str(relay))
        monkeypatch.setenv("NDF_RELAY_LAUNCH", LAUNCH)
    payload = sample("claude", "PreToolUse", tmp_path, tool_name="AskUserQuestion", tool_input={"questions": QUESTIONS})

    assert call_entry("claude", "PreToolUse", payload) is None

    assert records()[-1]["notes"]["forwarded"] == (["relay"] if under_relay else [])
    assert signals.question_present(relay) == under_relay


# --- レーンの質問の拒否（#4304 の Task 17。受け入れ条件 1・I5 と、受け入れ条件 3・I3 の拒否の部分） ---

HEAD, MOVED = "a" * 40, "b" * 40
PR = {"number": 7, "branch": "design/x", "head": HEAD}
GATE, ASK = "ndf-gate:1", "ndf-ask:redline:C7"
# 区分の無い質問の拒否の理由の先頭（区分を付けて出し直す案内）
LEAD = "承認ゲート・レッドライン・費用・取り消せない操作などの区分に当たるなら"


def _limit(key: str) -> int:
    return int(tables.policy_value("relay.lanes-ask", key))


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Path:
    """リモート origin が owner/repo のリポジトリ。読み手役の記録は一時の保存先。締め切りまでの残りは減らない。"""
    monkeypatch.setattr(rc, "monotonic", lambda: 0.0)
    monkeypatch.setenv("NDF_MVV_STATE_DIR", str(tmp_path / "state"))
    return make_repo(tmp_path / "r")


@pytest.fixture
def plan_lane(relay_child, monkeypatch) -> Path:
    """計画のレーンの子の会話（中継の下で `NDF_RELAY_PLAN` を持つ）。返すのは中継の作業ディレクトリ。"""
    monkeypatch.setenv("NDF_RELAY_PLAN", "p")
    return relay_child


@pytest.fixture
def organizer_lane(relay_child, tmp_path, monkeypatch) -> Path:
    """外のオーガナイザーのレーンの子の会話（中継の下）。返すのはオーガナイザーの保存先。"""
    organizer = tmp_path / "org"
    monkeypatch.setenv("NDF_ORGANIZER_DIR", str(organizer))
    monkeypatch.setenv("NDF_ORGANIZER_LANE", "l1")
    return organizer


def _questions(text: str) -> list[dict[str, Any]]:
    return [{**QUESTIONS[0], "question": text}]


def _ask(cwd: Path, source: Optional[str] = None, questions: Any = QUESTIONS) -> Any:
    tool_input = {"questions": questions} | ({"metadata": {"source": source}} if source is not None else {})
    return call_entry("claude", "PreToolUse", sample("claude", "PreToolUse", cwd, tool_name="AskUserQuestion", tool_input=tool_input))


def _record(questions: Any = QUESTIONS, prs: tuple = ()) -> None:
    """読み手役の記録に 1 行足す（書き手 `reading.add` の行の形）。"""
    row = {"version": 1, "at": "2026-11-24T00:00:00+00:00", "repo": "owner/repo", "question_key": rd.question_key(questions)}
    reads = [{"name": "question", "reader": "承認する人", "round": 2, "result": "remained"}]
    path = reading.checks_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**row, "prs": list(prs), "reads": reads}, ensure_ascii=False) + "\n")


def _tracking(monkeypatch, sha: Optional[str]) -> None:
    """手元のリモート追跡ブランチの head（None なら無い）。"""
    monkeypatch.setattr(rc, "_refs", lambda root, names, seconds: {"refs/remotes/origin/design/x": sha} if sha is not None else {})


def _denied(relay: Path) -> Optional[dict[str, Any]]:
    path = relay / signals.DENIED_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


@pytest.mark.parametrize("lane", ["plan", "organizer"])
def test_a_question_without_a_source_is_denied_in_a_lane(repo, relay_child, tmp_path, monkeypatch, lane):
    # 受け入れ条件 3・I3: レーンの区分の無い質問は拒否し、シグナルファイルにもオーガナイザーの保存先にも書かない
    organizer = tmp_path / "org"
    if lane == "plan":
        monkeypatch.setenv("NDF_RELAY_PLAN", "p")
    else:
        monkeypatch.setenv("NDF_ORGANIZER_DIR", str(organizer))
        monkeypatch.setenv("NDF_ORGANIZER_LANE", "l1")

    reason = deny_reason(_ask(repo))

    assert reason is not None and reason.startswith(LEAD)
    assert 'ndf relay denials-reset "$NDF_RELAY_NAME"' in reason
    if lane == "plan":
        assert "ndf lanes decided" in reason
    else:
        assert "ndf lanes decided" not in reason
    assert not signals.question_present(relay_child) and not list(organizer.rglob("*.json"))


def test_every_lane_reason_fits_the_injection_limit():
    limit = tables.policy_value("hook.budget.pre-tool-use", "inject_chars")
    assert all(len(ask.no_source_denial(kind)) <= limit for kind in ("plan", "organizer"))


def test_a_question_without_a_source_is_denied_in_an_unattended_lane(repo, organizer_lane, monkeypatch):
    # I3: 人のいない実行（Factory の下のレーン）でも区分の無い質問は拒否する
    monkeypatch.setenv("NDF_FACTORY_RUN", "1")
    assert deny_reason(_ask(repo)) is not None


@pytest.mark.parametrize("moved", [False, True], ids=["no_record", "head_moved"])
def test_a_question_without_a_reading_is_denied_every_time_in_a_lane(repo, plan_lane, monkeypatch, moved):
    # 受け入れ条件 1・I5: hook.deny-repeat の上限より多く出しても毎回拒否し、シグナルファイルを書かない
    if moved:
        _record(prs=(PR,))
        _tracking(monkeypatch, MOVED)
    expected = rc.denial(rc.GATE, ["head_moved" if moved else "no_record"])
    for _ in range(int(tables.policy_value("hook.deny-repeat", "attempts")) + 2):
        reason = deny_reason(_ask(repo, GATE))
        assert reason is not None and expected in reason
        assert not signals.question_present(plan_lane)


@pytest.mark.parametrize("reading_word", ["ok", "unreadable", "no_head"])
def test_a_checked_question_becomes_a_signal_with_its_source_and_reading(repo, plan_lane, tmp_path, monkeypatch, reading_word):
    # 受け入れ条件 1: ok・unreadable・no_head の質問は通り、区分と検査の結果を持つ質問シグナルファイルになる
    cwd = repo
    if reading_word == "ok":
        _record()
    elif reading_word == "unreadable":
        cwd = tmp_path / "plain"
        cwd.mkdir()
    else:
        _record(prs=(PR,))
        _tracking(monkeypatch, None)

    assert _ask(cwd, GATE) is None

    got = signals.read_question(plan_lane)
    assert (got["source"], got["reading"]) == (GATE, reading_word)


def test_the_reading_denials_write_denied_after_the_limit(repo, plan_lane):
    # 読み手役の記録で拒否した質問は、文が違っても数える。denials 回目までは denied.json が無く、次で書かれる
    for n in range(_limit("denials")):
        assert deny_reason(_ask(repo, ASK, _questions(f"質問 {n}"))) is not None
        assert _denied(plan_lane) is None
    assert deny_reason(_ask(repo, ASK, _questions("もう一度"))) is not None
    got = _denied(plan_lane)
    assert got["launch"] == LAUNCH and got["reason"] == rc.denial(rc.ASK, ["no_record"])
    assert got["questions"] == _questions("もう一度") and not signals.question_present(plan_lane)


def test_the_same_question_without_a_source_writes_denied_after_the_limit(repo, plan_lane):
    for _ in range(_limit("denials")):
        assert deny_reason(_ask(repo)) is not None
        assert _denied(plan_lane) is None
    assert deny_reason(_ask(repo)) is not None
    assert _denied(plan_lane)["reason"].startswith(LEAD)


def test_questions_without_a_source_of_changing_texts_are_counted_in_total(repo, plan_lane):
    # 文を毎回変えた区分の無い質問は、denials_total で書かれる
    for n in range(_limit("denials_total")):
        assert deny_reason(_ask(repo, None, _questions(f"質問 {n}"))) is not None
    assert _denied(plan_lane) is None
    assert deny_reason(_ask(repo, None, _questions("もう一度"))) is not None
    assert _denied(plan_lane) is not None


def test_a_question_that_passes_resets_the_denials(repo, plan_lane):
    for n in range(_limit("denials")):
        assert deny_reason(_ask(repo, ASK, _questions(f"質問 {n}"))) is not None
    _record()
    assert _ask(repo, ASK) is None
    for n in range(_limit("denials")):
        assert deny_reason(_ask(repo, ASK, _questions(f"別の質問 {n}"))) is not None
    assert _denied(plan_lane) is None


def test_resetting_the_total_lets_separate_questions_go_on(repo, plan_lane):
    # 別々の質問が 1 回ずつ拒否され、間に通算を戻せば上限に達しない（ndf relay denials-reset と同じ呼び出し）
    for n in range(_limit("denials_total") * 2):
        assert deny_reason(_ask(repo, None, _questions(f"質問 {n}"))) is not None
        assert signals.reset_denials(plan_lane, 0.1, total_only=True)
    assert _denied(plan_lane) is None


def test_reset_total_only_keeps_the_counts_of_each_reason(plan_lane):
    assert signals.bump_denial(plan_lane, LAUNCH, "s1", "no_record", 0.1) == (1, 0)
    assert signals.bump_denial(plan_lane, LAUNCH, "s1", "no_source:x", 0.1) == (1, 1)
    assert signals.reset_denials(plan_lane, 0.1, total_only=True)
    assert signals.bump_denial(plan_lane, LAUNCH, "s1", "no_source:x", 0.1) == (2, 1)
    assert signals.reset_denials(plan_lane, 0.1)
    assert signals.bump_denial(plan_lane, LAUNCH, "s1", "no_record", 0.1) == (1, 0)


def test_a_lane_question_is_denied_even_when_the_denials_cannot_be_counted(repo, tmp_path, monkeypatch):
    # 中継の下でない外のオーガナイザーのレーンは数えられないが、拒否はする
    organizer = tmp_path / "org"
    monkeypatch.setenv("NDF_ORGANIZER_DIR", str(organizer))
    monkeypatch.setenv("NDF_ORGANIZER_LANE", "l1")
    assert deny_reason(_ask(repo)) is not None
    assert deny_reason(_ask(repo, GATE)) is not None
    assert not list(organizer.rglob("*.json"))


def test_a_lane_question_is_denied_when_the_denials_cannot_be_written(repo, plan_lane, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("書けない")

    monkeypatch.setattr(signals, "bump_denial", broken)
    assert deny_reason(_ask(repo)) is not None
    assert not signals.question_present(plan_lane)
