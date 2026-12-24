"""人との窓口のアダプター（#6487）: 4 つの口を `cli` と `screen` が同じ名前で持ち、工程・計画・`ndf ask` は口を通してだけ人に触れる。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from ndf.adapters import notify as slack
from ndf.core import tracker
from ndf.domains.ask import window

SRC = Path(window.__file__).resolve().parents[2]
PORTS = ("ask", "receive", "notify", "link")
# 承認の材料（ndf run の記録の approval と同じ形）。PR はサブリポジトリにある
SUB_APPROVAL = {
    "what": "本番へのマージ",
    "pulls": ["https://github.com/o/sub/pull/70"],
    "head": "a" * 40,
    "diff": "https://github.com/o/sub/pull/70/files",
}


@pytest.mark.parametrize(("env", "name", "in_conversation"), [({}, window.CLI, True), ({"NDF_ASK_SCREEN": "1"}, window.SCREEN, False)])
def test_窓口はフロントの有無で選ばれ_どちらも同じ名前の_4_つの口を持つ(env: dict, name: str, in_conversation: bool) -> None:
    chosen = window.of(env)
    assert (chosen.name, chosen.asks_in_conversation) == (name, in_conversation)
    assert all(callable(getattr(chosen, port)) for port in PORTS)


def test_フロントでは承認ゲートを_AskUserQuestion_で問わず_承認待ちの行を_1_行だけ返す() -> None:
    asked = window.of({"NDF_ASK_SCREEN": "1"}).ask(window.Gate(12, SUB_APPROVAL, "ndf run 12"))
    assert "ask_user_question" not in asked.metrics
    line = asked.metrics["approval_line"]
    assert isinstance(line, str) and "\n" not in line
    assert "ndf supervisor --approve 12 --head " + "a" * 40 in line
    assert [link["kind"] for link in asked.metrics["links"]] == ["pr", "issue", "diff", "ci"]


def test_端末では承認ゲートを_AskUserQuestion_の入力で返し_リンクは本文の行にする() -> None:
    asked = window.of({}).ask(window.Gate(12, SUB_APPROVAL, "ndf run 12"))
    question = asked.metrics["ask_user_question"]
    assert question["metadata"] == {"source": "ndf-gate:2"}
    assert [o["label"] for o in question["questions"][0]["options"]] == [window.APPROVE, window.REJECT]
    assert "approval_line" not in asked.metrics
    assert "PR #70: https://github.com/o/sub/pull/70" in asked.metrics["link_lines"]


def test_承認のリンクはサブリポジトリの_Issue_と_PR_をそのリポジトリで指す() -> None:
    links = {row["kind"]: row["url"] for row in window.approval_links(SUB_APPROVAL, 7)}
    assert links == {
        "pr": "https://github.com/o/sub/pull/70",
        "issue": "https://github.com/o/sub/issues/7",
        "diff": "https://github.com/o/sub/pull/70/files",
        "ci": "https://github.com/o/sub/pull/70/checks",
    }
    release = {"what": "本番へのリリース", "pr": "https://github.com/o/r/pull/9", "pulls": ["含む PR は見つからなかった"]}
    assert [row["kind"] for row in window.approval_links(release)] == ["pr", "diff", "ci"]
    assert window.approval_links({"what": "本番へのマージ", "pulls": []}) == []


def test_リンクの種類は決まった_5_つのどれか() -> None:
    with pytest.raises(ValueError):
        window.make_link("wiki", "https://example.invalid/", "x")


def test_知らせの口が設定されていなければ送らずに偽を返す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".git").mkdir()
    for name in ("SLACK_BOT_TOKEN", "SLACK_CHANNEL_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert window.of({}, tmp_path).notify("question", "#7: どちらの形にするか") is False


@pytest.mark.parametrize("env", [{}, {"NDF_ASK_SCREEN": "1"}])
def test_知らせの口が設定されていれば_ndf_notify_と同じ_Slack_の口で_1_回送る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: dict
) -> None:
    (tmp_path / ".git").mkdir()
    for name in ("SLACK_BOT_TOKEN", "SLACK_CHANNEL_ID", "SLACK_USER_MENTION"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("SLACK_BOT_TOKEN=t\nSLACK_CHANNEL_ID=C1\n")
    sent: list[Any] = []
    monkeypatch.setattr(slack, "slack_call", lambda method, payload, settings, timeout: sent.append((method, payload)))
    assert window.of(env, tmp_path).notify("failure", "同じ失敗") is True
    assert sent == [("chat.postMessage", {"channel": "C1", "text": f"同じ失敗の繰り返し: 同じ失敗\n{tmp_path}"})]


def _uses(pattern: str) -> set[str]:
    """`pattern` を呼ぶ行（定義の行を除く）を持つ、ソースのファイル（`ndf` からの相対パス）。"""
    called = re.compile(pattern)
    return {
        str(path.relative_to(SRC))
        for path in SRC.rglob("*.py")
        if any(called.search(line) and not line.lstrip().startswith("def ") for line in path.read_text(encoding="utf-8").splitlines())
    }


@pytest.mark.parametrize(
    "pattern",
    [
        r'env_name\("ask-screen"\)',  # 窓口の判定
        r"\bstandard_question\(",  # AskUserQuestion の入力を組む
        r"\bkeep_question\(|\bpublish_question\(|\bwait_answer\(",  # 質問を置く・回答を待つ
        r"\bslack_call\(",  # 人へ知らせる（ndf notify の送り手のほか）
    ],
)
def test_工程と計画と_ndf_ask_は口を通してだけ人に触れる(pattern: str) -> None:
    # store・permit は質問を残す側。permit は hook から読むので、重い部品を読む window を通れない（#6703）
    keepers = {"domains/ask/store.py", "domains/ask/permit.py"}
    allowed = {"domains/ask/window.py", "domains/ask/window_kind.py", "adapters/notify.py"}
    allowed |= keepers if "publish_question" in pattern else set()
    assert _uses(pattern) - allowed == set()


def test_Redmine_のチケットの承認はチケットの番号で質問し_GitHub_の_Issue_でなくチケットへリンクする() -> None:
    ticket = tracker.TicketLink("#R12", "https://redmine.example.test/issues/12")
    asked = window.of({}).ask(window.Gate(12, SUB_APPROVAL, "ndf run 12", ticket=ticket))
    assert "#R12" in asked.metrics["ask_user_question"]["questions"][0]["question"]
    assert any("#R12" in line and str(ticket.url) in line for line in asked.metrics["link_lines"])
    assert "PR #70: https://github.com/o/sub/pull/70" in asked.metrics["link_lines"]
