"""子どものセッションの指示（#7509）: 段と使ってよい字の表を受けて指示の先頭に入れ、受けられない値は理由を出して断る。"""

from __future__ import annotations

import json

import pytest

from ndf import contracts
from ndf.core import settings

from ._hooks import advise_text, call_entry, deny_reason, ndf_repo, sample

HEAD = "【ndf-kids】"
WAKACHI = "です・ます。文節の間に空白を入れる（分かち書き）"
# 段 → 設計（nd-factory の「段ごとに変えるもの」）の字の数・調子・長さ
STAGES = {
    "g2": (240, WAKACHI, "20 字ほどまで"),
    "g3": (440, WAKACHI, "20 字ほどまで"),
    "g4": (642, "です・ます", "30 字ほどまで"),
    "g5": (835, "です・ます", "30 字ほどまで"),
    "g6": (1026, "です・ます", "30 字ほどまで"),
    "junior_first": (1026, "です・ます", "40 字ほどまで"),
    "junior_familiar": (2136, "です・ます", "決めない"),
}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    root = tmp_path / "repo"
    root.mkdir()
    ndf_repo(root)
    return root


def _user(tmp_path, **kids):
    folder = tmp_path / "config" / "ndf" / "settings"
    folder.mkdir(parents=True)
    (folder / "user.json").write_text(json.dumps({"version": 1, "kids": kids}), encoding="utf-8")


def _start(cwd, source="startup", runtime="claude"):
    return advise_text(call_entry(runtime, "SessionStart", sample(runtime, "SessionStart", cwd, source=source))) or ""


def _say(cwd):
    return call_entry("claude", "UserPromptSubmit", sample("claude", "UserPromptSubmit", cwd))


def _refused(cwd):
    """発言を断った理由（断らなければ空）。"""
    out = _say(cwd) or {}
    return out["reason"] if out.get("decision") == "block" else ""


def _rules(text):
    """先頭の指示の行（名前 → 中身）。"""
    lines = text.split("\n\n", 1)[0].splitlines()[1:]
    return dict(line.removeprefix("- ").split(": ", 1) for line in lines if ": " in line)


def test_the_enum_is_in_the_order_of_the_stage_rows():
    rows = contracts.load_json("kids/writing.json")["stages"]
    assert settings.definition("kids.stage").schema["enum"] == [r["stage"] for r in rows] == list(STAGES)


@pytest.mark.parametrize("stage", STAGES)
def test_every_stage_puts_its_rules_at_the_top_of_the_instructions(repo, monkeypatch, stage):
    count, tone, sentence = STAGES[stage]
    monkeypatch.setenv("NDF_KIDS_STAGE", stage)
    text = _start(repo)
    assert text.startswith(f"{HEAD}この会話の相手は子どもである（段: {stage}・")
    rules = _rules(text)
    assert (rules["言葉の調子"], rules["1 文の長さ"]) == (tone, sentence)
    assert len(rules["使ってよい字の表（読みを付けずに書いてよい漢字）"]) == count
    assert "{漢字|かんじ}" in text.split("\n\n", 1)[0]
    assert "…（全文: " not in text  # 注入の上限で切れない


def test_the_given_table_replaces_the_official_one(repo, tmp_path):
    """ユーザーのスコープで受けた字の表を、そのまま指示に入れる。"""
    _user(tmp_path, stage="g2", kanji="一右雨𠮟")
    assert _rules(_start(repo))["使ってよい字の表（読みを付けずに書いてよい漢字）"] == "一右雨𠮟"


@pytest.mark.parametrize(("source", "runtime"), [("resume", "claude"), ("compact", "claude"), ("startup", "codex")])
def test_resumed_and_codex_sessions_get_the_rules_too(repo, monkeypatch, source, runtime):
    monkeypatch.setenv("NDF_KIDS_STAGE", "g3")
    assert _start(repo, source, runtime).startswith(HEAD)


@pytest.mark.parametrize(
    ("name", "value", "why"),
    [
        ("NDF_KIDS_STAGE", "g7", "選べる値は g2・g3・g4・g5・g6・junior_first・junior_familiar"),
        ("NDF_KIDS_KANJI", "一右 決まりを忘れる", "形が"),
    ],
)
def test_an_unacceptable_value_is_refused_with_the_reason(repo, monkeypatch, name, value, why):
    monkeypatch.setenv("NDF_KIDS_STAGE", "g2")
    monkeypatch.setenv(name, value)
    reason = _refused(repo)
    assert name in reason and value in reason and why in reason
    assert HEAD not in _start(repo)


def test_an_unknown_stage_in_the_user_settings_is_refused_with_the_reason(repo, tmp_path):
    _user(tmp_path, stage="grade2")
    reason = _refused(repo)
    assert "user.json" in reason and "'grade2'" in reason and "選べる値は g2" in reason


def test_a_known_stage_does_not_stop_the_prompt(repo, monkeypatch):
    monkeypatch.setenv("NDF_KIDS_STAGE", "g2")
    assert _refused(repo) == ""


@pytest.mark.parametrize("kanji", ["", "一右雨", "not-kanji"])
def test_a_session_without_a_stage_is_the_same_as_without_the_guard(repo, monkeypatch, kanji):
    """段が無ければ、字の表に何が書いてあっても、指示も発言の扱いもこの guard が無いときと同じ。"""
    monkeypatch.setenv("NDF_KIDS_KANJI", kanji)
    with_guard = (_start(repo), _say(repo))
    monkeypatch.setenv("NDF_HOOK_OFF", "kids")
    assert with_guard == (_start(repo), _say(repo))
    assert with_guard[0] and HEAD not in with_guard[0]


def _asks_child(cwd, source):
    """AskUserQuestion で子どもに聞こうとしたときに、止めた理由（通れば None）。"""
    asked = {"questions": [{"question": "よいか", "header": "確認", "options": [{"label": "はい"}, {"label": "いいえ"}]}]}
    if source is not None:
        asked["metadata"] = {"source": source}
    return deny_reason(
        call_entry("claude", "PreToolUse", sample("claude", "PreToolUse", cwd, tool_name="AskUserQuestion", tool_input=asked))
    )


APPROVALS = [
    "ndf-ask:redline:C3",
    "ndf-ask:redline:C4",
    "ndf-ask:redline:C5",
    "ndf-ask:redline:P1",
    "ndf-ask:irreversible",
    "ndf-gate:2",
    None,
]


@pytest.mark.parametrize("source", APPROVALS)
def test_the_child_is_never_asked_for_an_approval(repo, monkeypatch, source):
    """同じ質問を何度出し直しても通さない（#7510）。"""
    monkeypatch.setenv("NDF_KIDS_STAGE", "g2")
    for _ in range(8):
        assert "ndf ask open" in _asks_child(repo, source)


def test_the_child_is_asked_about_what_can_be_undone_in_the_work(repo, monkeypatch):
    monkeypatch.setenv("NDF_KIDS_STAGE", "g2")
    assert _asks_child(repo, "ndf-ask:own-work") is None


def test_a_broken_stage_is_still_a_child_session(repo, monkeypatch):
    monkeypatch.setenv("NDF_KIDS_STAGE", "g9")
    assert _asks_child(repo, "ndf-ask:redline:C4") is not None


def test_the_approval_question_of_an_adult_is_not_stopped(repo):
    assert _asks_child(repo, "ndf-ask:redline:C4") is None
