"""`ndf ask` の質問を扱う hook: 質問の誘導・人の操作を待つコマンドの誘導・回答待ちの終わり・止まっている間の回答の受け渡し（#6001・#6387）。"""

from __future__ import annotations

import pytest

from ndf.domains.ask import store
from ndf.domains.hooks.guards import ask_redirect, human_action

from ._hooks import advise_text, bash, call_entry, deny_reason, records, sample, state_dir, stop

OPTIONS = [{"label": "足す", "description": "x"}, {"label": "足さない", "description": "y"}]
QUESTIONS = [{"question": "有料の環境を足すか", "header": "判断", "options": OPTIONS, "multiSelect": False}]
WAITING = "質問を画面に出しました。どちらにするかの回答をお待ちしています。"


@pytest.fixture(autouse=True)
def screen(monkeypatch):
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")


def _call(cwd, source="ndf-ask:cost", questions=QUESTIONS):
    given = {"questions": questions} if source is None else {"questions": questions, "metadata": {"source": source}}
    return call_entry("claude", "PreToolUse", sample("claude", "PreToolUse", cwd, tool_name="AskUserQuestion", tool_input=given))


def _opened(cwd, session="s1", text="有料の環境を足すか"):
    folder = state_dir() / "ask"
    folder.mkdir(parents=True, exist_ok=True)
    return folder, store.keep_question(folder, {"question": text}, cwd, session)["id"]


def _answer(folder, ident, note=None):
    store.settle(folder, ident, store.ANSWERED, {"option": "足さない", "note": note, "by": None})


def _resume(cwd, source="resume", session="s1"):
    return advise_text(call_entry("claude", "SessionStart", sample("claude", "SessionStart", cwd, source=source, session_id=session)))


def test_区分つきの質問を止め_ndf_ask_で出し直すよう返す(tmp_path):
    assert deny_reason(_call(tmp_path)) == ask_redirect.REASON.format(source="ndf-ask:cost")


@pytest.mark.parametrize("source", [None, "other-plugin", "other:ndf-ask:cost"])
def test_区分の無い質問とほかのプラグインの質問も止め_ndf_ask_で出し直すよう返す(tmp_path, source):
    assert deny_reason(_call(tmp_path, source)) == ask_redirect.UNSORTED_REASON


def test_承認ゲートの質問は通る(tmp_path):
    assert _call(tmp_path, "ndf-gate:2") is None


@pytest.mark.parametrize("source", ["ndf-ask:cost", None])
def test_受け手が無ければ質問は通る(tmp_path, monkeypatch, source):
    monkeypatch.delenv("NDF_ASK_SCREEN")
    assert _call(tmp_path, source) is None


def test_複数を選ぶ質問は通る(tmp_path):
    assert _call(tmp_path, questions=[{**QUESTIONS[0], "multiSelect": True}]) is None


def test_ndf_ask_で出せず同じ質問を呼び続ければ_上限の後は通る(tmp_path):
    denied = [deny_reason(_call(tmp_path)) is not None for _ in range(3)]
    assert denied == [True, True, False]


@pytest.mark.parametrize(
    ("command", "hit"),
    [
        ("gh auth refresh -h github.com -s project", "gh auth refresh"),
        ("gh auth login --web", "gh auth login"),
        ("timeout 600 gh auth refresh", "gh auth refresh"),
        ("bash -c 'gh auth refresh -s read:org'", "gh auth refresh"),
    ],
)
def test_人の操作を待つコマンドを前景で打つと止め_裏で流すよう返す(tmp_path, command, hit):
    assert deny_reason(call_entry("claude", "PreToolUse", bash(tmp_path, command))) == human_action.REASON.format(command=hit)


@pytest.mark.parametrize(
    ("command", "background"),
    [("gh auth refresh -s project", True), ("gh auth status", False), ("gh auth token", False), ("echo gh auth refresh", False)],
)
def test_裏で流す呼び出しと人の操作を待たないコマンドは通る(tmp_path, command, background):
    given = {"run_in_background": True} if background else {}
    assert deny_reason(call_entry("claude", "PreToolUse", bash(tmp_path, command, **given))) is None


def test_受け手が無ければ人の操作を待つコマンドも前景で打てる(tmp_path, monkeypatch):
    monkeypatch.delenv("NDF_ASK_SCREEN")
    assert deny_reason(call_entry("claude", "PreToolUse", bash(tmp_path, "gh auth refresh"))) is None


def test_回答待ちの終わりは通し_受け取った後の本文の待ちは変更を要求する(tmp_path):
    folder, ident = _opened(tmp_path)
    for _ in range(2):
        assert call_entry("claude", "Stop", stop(tmp_path, WAITING, session_id="s1")) is None
        assert records()[-1]["notes"]["judge"] == "skip:ask_open"
        _answer(folder, ident)  # 2 回目は、回答が来て待ちがまだ受け取っていない
    assert call_entry("claude", "Stop", stop(tmp_path, WAITING, session_id="s2"))["decision"] == "block"
    store.wait_answer(folder, ident)
    assert call_entry("claude", "Stop", stop(tmp_path, WAITING, session_id="s1"))["decision"] == "block"


def test_取り下げた質問は回答待ちに数えない(tmp_path):
    folder, ident = _opened(tmp_path)
    store.settle(folder, ident, store.RETRACTED, {"reason": "自分で決めた"})
    assert call_entry("claude", "Stop", stop(tmp_path, WAITING, session_id="s1"))["decision"] == "block"


def test_止まっている間の回答が_再開した会話に_1_回だけ渡る(tmp_path):
    folder, ident = _opened(tmp_path)
    _, waiting = _opened(tmp_path, text="まだ回答の無い質問")
    other_folder, other = _opened(tmp_path, session="s2")
    _answer(folder, ident, "今月だけ")
    _answer(other_folder, other)
    assert _resume(tmp_path, source="compact") is None  # 会話は動いていて、待ちが回答を受け取る
    got = _resume(tmp_path)
    assert ident in got and "足さない / 今月だけ" in got and waiting not in got and other not in got
    assert _resume(tmp_path) is None
    assert store.wait_answer(folder, ident).delivered is False


def test_待ちが先に受け取った回答は_再開しても渡さない(tmp_path):
    folder, ident = _opened(tmp_path)
    _answer(folder, ident)
    assert store.wait_answer(folder, ident).delivered is True
    assert _resume(tmp_path) is None
