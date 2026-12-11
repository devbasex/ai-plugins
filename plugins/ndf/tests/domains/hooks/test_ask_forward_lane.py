"""質問の guard `ask-forward` の、レーンの会話とレーンでない会話の扱い（#4304）。

レーンでは区分の無い質問（I3）だけを拒否し、拒否が上限を越えたら `denied.json` を書く。区分つきの質問は、読み手役の記録の
有無によらず通す（#5132）。
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf.domains.hooks import tables
from ndf.domains.hooks.guards import ask
from ndf.domains.records import reading
from ndf.domains.records import reading_decide as rd
from ndf.domains.relay import signals, signals_denial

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


# --- レーンの質問の拒否（#4304 の Task 17。受け入れ条件 3・I3 の拒否の部分）と、区分つきの質問を通す振る舞い（#5132） ---

GATE, ASK = "ndf-gate:1", "ndf-ask:redline:C7"
# 区分の無い質問の拒否の理由の先頭（区分を付けて出し直す案内）
LEAD = "承認ゲート・レッドライン・費用・取り消せない操作などの区分に当たるなら"


def _limit(key: str) -> int:
    return int(tables.policy_value("relay.lanes-ask", key))


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Path:
    """リモート origin が owner/repo のリポジトリ。"""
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


def _denied(relay: Path) -> Optional[dict[str, Any]]:
    path = relay / signals_denial.DENIED_FILE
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


@pytest.mark.parametrize("source", [GATE, ASK], ids=["gate", "ask"])
def test_a_question_with_a_source_is_never_denied_in_a_lane(repo, plan_lane, tmp_path, monkeypatch, source):
    # 受け入れ条件 4・6: 計画のレーンで、記録の無い区分つきの質問は何回出しても拒否も数えもせず、中継とオーガナイザーの両方へ
    # `source` つき・`reading` なしで書く。`denied.json` は書かれない
    organizer = tmp_path / "org"
    monkeypatch.setenv("NDF_ORGANIZER_DIR", str(organizer))
    monkeypatch.setenv("NDF_ORGANIZER_LANE", "l1")
    for _ in range(_limit("denials_total") + int(tables.policy_value("hook.deny-repeat", "attempts")) + 1):
        assert _ask(repo, source) is None
        assert records()[-1]["notes"]["forwarded"] == ["relay", "organizer"]
    for got in (signals.read_question(plan_lane), json.loads((organizer / "questions" / "l1.json").read_text(encoding="utf-8"))):
        assert got["source"] == source and "reading" not in got
    assert _denied(plan_lane) is None


@pytest.mark.parametrize("source", [GATE, ASK], ids=["gate", "ask"])
def test_a_question_with_a_source_goes_only_to_the_organizer_in_an_organizer_lane(repo, tmp_path, monkeypatch, source):
    # 受け入れ条件 5: 中継の下でない外のオーガナイザーのレーンで、記録の無い区分つきの質問は拒否されず、オーガナイザーだけへ書かれる
    organizer = tmp_path / "org"
    monkeypatch.setenv("NDF_ORGANIZER_DIR", str(organizer))
    monkeypatch.setenv("NDF_ORGANIZER_LANE", "l1")
    assert _ask(repo, source) is None
    got = json.loads((organizer / "questions" / "l1.json").read_text(encoding="utf-8"))
    assert got["source"] == source and "reading" not in got
    assert records()[-1]["notes"]["forwarded"] == ["organizer"]


@pytest.mark.parametrize("source", [GATE, ASK], ids=["gate", "ask"])
def test_a_question_with_a_source_passes_outside_a_lane(repo, source):
    # 受け入れ条件 1・2: レーンの外で、読み手役の記録が無い区分つきの質問は止めずに通す
    assert _ask(repo, source) is None


OLD_HEAD, MOVED_HEAD = "a" * 40, "b" * 40


def _record_then_move_head(tmp_path: Path, monkeypatch) -> list[str]:
    """読み手役の記録（PR の head は OLD_HEAD）を 1 行書き、外した guard が拒否した入力であることを確かめてから、記録を読む関数の
    呼び出しを数え始める。返すのは、呼ばれた関数の名前の並び。

    外した guard `reading-check` は、記録を `rd.light_rows` で読み、`rd.used_row` で行を選び、手元のリモート追跡ブランチの head を
    git（`_refs`）で読んで `rd.missing` に渡していた。git を起動しないため、その境界を「動いた head（MOVED_HEAD）を返す」値に
    差し替えて同じ判定を通し、`head_moved` で拒否される入力だと確かめる。その後、記録を読む・照らす関数を、呼ばれた名前を残す
    偽物に差し替える。hook のディスパッチは guard の例外を捕まえて通すことがあるので、偽物は例外を上げない。呼び手は hook の
    実行の後に並びが空であることを確かめる（記録の検査を hook へ戻すと落ちる）。"""
    monkeypatch.setenv("NDF_MVV_STATE_DIR", str(tmp_path / "state"))
    row = {
        "version": 1,
        "at": "2026-12-02T00:00:00+00:00",
        "repo": "owner/repo",
        "question_key": rd.question_key(QUESTIONS),
        "prs": [{"number": 7, "branch": "design/x", "head": OLD_HEAD}],
        "reads": [{"name": "question", "reader": "承認する人", "round": 1, "result": "passed"}],
    }
    path = reading.checks_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    key = rd.question_key(QUESTIONS)
    used = rd.used_row(key, "owner/repo", rd.light_rows(path.read_text(encoding="utf-8"), 1))
    assert used is not None and rd.missing(key, "owner/repo", [used], {7: MOVED_HEAD}) == [rd.HEAD_MOVED]

    called: list[str] = []

    def spy(name: str, real: Any) -> Any:
        def recorded(*args: Any, **kwargs: Any) -> Any:
            called.append(name)
            return real(*args, **kwargs)

        return recorded

    for name in ("light_rows", "used_row", "missing"):
        monkeypatch.setattr(rd, name, spy(name, getattr(rd, name)))
    monkeypatch.setattr(reading, "rows", spy("rows", reading.rows))
    return called


def test_a_gate_question_passes_after_the_head_moved_since_the_reading_record(repo, tmp_path, monkeypatch):
    # 受け入れ条件 3: 読み手役の記録の後に承認する PR の head が動いた状態でも、承認ゲートの質問は記録を読まずに通す
    called = _record_then_move_head(tmp_path, monkeypatch)
    assert _ask(repo, GATE) is None
    assert called == []


def test_a_gate_question_is_written_in_a_lane_after_the_head_moved_since_the_reading_record(repo, plan_lane, tmp_path, monkeypatch):
    # 受け入れ条件 3・4: 計画のレーンでも、記録の後に head が動いた承認ゲートの質問を、記録を読まずに拒否せず中継へ書く
    called = _record_then_move_head(tmp_path, monkeypatch)
    assert _ask(repo, GATE) is None
    assert signals.read_question(plan_lane)["source"] == GATE and _denied(plan_lane) is None
    assert called == []


def test_the_reason_of_a_denial_does_not_ask_for_a_reading_record(repo, plan_lane):
    # 受け入れ条件 8: 拒否の理由に、読み手役の確認の記録を作るよう求める文が出ない
    reason = deny_reason(_ask(repo))
    assert reason is not None and "ndf records reading" not in reason and "読み手役" not in reason


@pytest.mark.parametrize(
    ("source", "kind"),
    [(GATE, ask.GATE), (ASK, ask.ASK), ("ndf-gate:", ask.GATE), ("ndf-ask:", ask.ASK), ("ndf-gat", None), ("", None), (None, None)],
)
def test_kind_of_sorts_a_source_by_its_prefix(source, kind):
    assert ask.kind_of(source) == kind and (kind is None or kind in (ask.GATE, ask.ASK))


def test_the_prefixes_of_the_kinds_are_held_by_ask_forward():
    assert (ask.GATE, ask.ASK) == ("ndf-gate:", "ndf-ask:")
    held = next(g for g in tables.guards() if g["name"] == "ask-forward")["params"]
    assert (held["gate_prefix"], held["ask_prefix"]) == (ask.GATE, ask.ASK)


def test_the_guard_table_has_no_reading_check_and_every_module_is_importable():
    # 受け入れ条件 7
    guards = tables.guards()
    assert "reading-check" not in [g["name"] for g in guards]
    for guard in guards:
        importlib.import_module(guard["module"])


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
        assert deny_reason(_ask(repo, None, _questions(f"質問 {n}"))) is not None
    assert _ask(repo, ASK) is None
    for n in range(_limit("denials")):
        assert deny_reason(_ask(repo, None, _questions(f"別の質問 {n}"))) is not None
    assert _denied(plan_lane) is None


def test_resetting_the_total_lets_separate_questions_go_on(repo, plan_lane):
    # 別々の質問が 1 回ずつ拒否され、間に通算を戻せば上限に達しない（ndf relay denials-reset と同じ呼び出し）
    for n in range(_limit("denials_total") * 2):
        assert deny_reason(_ask(repo, None, _questions(f"質問 {n}"))) is not None
        assert signals_denial.reset_denials(plan_lane, 0.1, total_only=True)
    assert _denied(plan_lane) is None


def test_reset_total_only_keeps_the_counts_of_each_reason(plan_lane):
    assert signals_denial.bump_denial(plan_lane, LAUNCH, "s1", "no_record", 0.1) == (1, 0)
    assert signals_denial.bump_denial(plan_lane, LAUNCH, "s1", "no_source:x", 0.1) == (1, 1)
    assert signals_denial.reset_denials(plan_lane, 0.1, total_only=True)
    assert signals_denial.bump_denial(plan_lane, LAUNCH, "s1", "no_source:x", 0.1) == (2, 1)
    assert signals_denial.reset_denials(plan_lane, 0.1)
    assert signals_denial.bump_denial(plan_lane, LAUNCH, "s1", "no_record", 0.1) == (1, 0)


def test_a_lane_question_is_denied_even_when_the_denials_cannot_be_counted(repo, tmp_path, monkeypatch):
    # 中継の下でない外のオーガナイザーのレーンは数えられないが、拒否はする
    organizer = tmp_path / "org"
    monkeypatch.setenv("NDF_ORGANIZER_DIR", str(organizer))
    monkeypatch.setenv("NDF_ORGANIZER_LANE", "l1")
    assert deny_reason(_ask(repo)) is not None
    assert not list(organizer.rglob("*.json"))


def test_a_lane_question_is_denied_when_the_denials_cannot_be_written(repo, plan_lane, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("書けない")

    monkeypatch.setattr(signals_denial, "bump_denial", broken)
    assert deny_reason(_ask(repo)) is not None
    assert not signals.question_present(plan_lane)
