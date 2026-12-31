"""初見の確かめ（#7825）: 人へのリクエストの文だけを AI に読ませ、通じないリクエストを続けて 2 回まで断る。AI の回答は作り物にする。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters import claude
from ndf.core import places
from ndf.domains.ask import first_read, store
from ndf.domains.ask.first_read import Section
from ndf.domains.queue import first_read_call, history, token_use
from ndf.domains.queue.first_read_call import FAILED, LIMITED, REFUSED, UNDERSTOOD, Outcome, Request
from ndf.domains.run import account, ai

from .test_queue_intake import main  # noqa: F401

UNKNOWN, PLAIN = "説明が無く分からない", "ふつうの言葉の組み合わせで分かる"
SECTIONS = (
    Section("question", "質問", "5 つの確認を、公開の後に回してよいか"),
    Section("premise", "前提", "予約のアプリを、来月公開する準備をしている"),
    Section("recommendation/reason", "推す回答と理由", "回す: カナリア手順の入れ替えを待たずに済む"),
)
KEY = first_read.kept_question_key("a" * 32)


def _answer(*unclear: str, words: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """`unclear` の項目だけ回答できず、`words`（言葉 → 読み方）を挙げた回答。"""
    names = ("topic", "problem", "to_decide", "effects")
    rows = {n: {"answer": f"{n} の回答", "understood": n not in unclear, "missing": f"{n} を足す" if n in unclear else ""} for n in names}
    return {**rows, "unexplained": [{"word": w, "reading": r} for w, r in (words or {}).items()]}


class Reader:
    """起動しようとした初見の AI の代わり。`answer` を返し（None なら決まった形で返らない）、受け取ったものを残す。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.answer: Optional[dict[str, Any]] = _answer()
        self.calls: list[tuple[list[str], str, list[Path]]] = []

        def call(argv: list[str], prompt: str, _timeout: float, cwd: Path, _options: claude.LaunchOptions) -> claude.ClaudeReply:
            self.calls.append((list(argv), prompt, list(cwd.iterdir())))
            usage = {"input_tokens": 900, "output_tokens": 100}
            body = {"type": "result", "structured_output": self.answer, "result": "回答の末尾", "usage": usage, "total_cost_usd": 0.001}
            return claude.parse_reply(json.dumps(body))

        monkeypatch.setattr(claude, "call_claude", call)
        monkeypatch.setattr(account, "pick_account", lambda *_: None)


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> Reader:
    return Reader(monkeypatch)


def _folder(main: Path) -> Path:  # noqa: F811
    return places.prepare("ndf-ask", main)


def _check(main: Path, key: str = KEY, sections: tuple[Section, ...] = SECTIONS) -> Outcome:  # noqa: F811
    return first_read_call.check_first_read(Request(_folder(main), main, key, sections))


# --- 断る条件 --------------------------------------------------------------------


def test_すべて回答でき説明の無い言葉も無ければ通じた(main: Path, reader: Reader) -> None:  # noqa: F811
    assert _check(main) == Outcome(UNDERSTOOD, 0)


@pytest.mark.parametrize(
    ("asked", "field"), [("topic", "premise"), ("problem", "problem"), ("to_decide", "to_decide"), ("effects", "effects")]
)
def test_回答できない項目が_1_つでもあれば断り_直す所を返す(main: Path, reader: Reader, asked: str, field: str) -> None:  # noqa: F811
    reader.answer = _answer(asked)
    got = _check(main)
    assert (got.result, got.refused) == (REFUSED, 1)
    (item,) = got.items
    assert (item["kind"], item["name"], item["found"], item["rewrite"]) == ("unclear", field, f"{asked} の回答", f"{asked} を足す")


def test_文にある説明の無い言葉があれば断り_言葉のある所を返す(main: Path, reader: Reader) -> None:  # noqa: F811
    reader.answer = _answer(words={"カナリア手順": UNKNOWN})
    got = _check(main)
    assert got.result == REFUSED
    assert [(i["kind"], i["name"], i["found"]) for i in got.items] == [("unexplained", "recommendation/reason", "カナリア手順")]


def test_文に無い言葉と_番号と_読めば分かる言葉では断らない(main: Path, reader: Reader) -> None:  # noqa: F811
    reader.answer = _answer(words={"先行枠": UNKNOWN, "5": UNKNOWN, "予約のアプリ": PLAIN})
    assert _check(main).result == UNDERSTOOD


# --- 失敗と断った回数 ------------------------------------------------------------


def test_呼び出しの失敗では回数が増えず_確かめていないと返る(main: Path, reader: Reader) -> None:  # noqa: F811
    reader.answer = _answer("topic")
    _check(main)
    reader.answer = None
    got = _check(main)
    assert (got.result, got.refused, got.items) == (FAILED, 1, ()) and got.reason
    reader.answer = _answer("topic")
    assert _check(main).refused == 2


def test_続けて_2_回断った後の_3_回目は_AI_を呼ばずに確かめていないと返る(main: Path, reader: Reader) -> None:  # noqa: F811
    reader.answer = _answer("topic")
    assert [_check(main).refused for _ in range(2)] == [1, 2]
    got = _check(main)
    assert (got.result, got.items) == (LIMITED, ()) and got.reason
    assert len(reader.calls) == 2


def test_題と前提を書き直しても回数は続き_別のリクエストの回数は混ざらない(main: Path, reader: Reader) -> None:  # noqa: F811
    reader.answer = _answer("topic")
    first, other = (first_read.open_key(main, "会話", "design", place) for place in ("https://example.com/1", "https://example.com/2"))
    _check(main, first)
    rewritten = (Section("question", "質問", "書き直した題"), Section("premise", "前提", "書き直した前提"))
    assert _check(main, first, rewritten).refused == 2
    assert _check(main, other).refused == 1


def test_通じた結果が返ると_0_回に戻る(main: Path, reader: Reader) -> None:  # noqa: F811
    reader.answer = _answer("topic")
    _check(main)
    reader.answer = _answer()
    _check(main)
    assert first_read.refused_count(_folder(main), KEY, datetime.now(timezone.utc)) == 0


def test_最後に断ってから_1_時間を過ぎると_0_回に戻る(tmp_path: Path) -> None:
    first = datetime(2026, 12, 31, tzinfo=timezone.utc)
    last = first + timedelta(minutes=50)
    first_read.add_refusal(tmp_path, KEY, first)
    first_read.add_refusal(tmp_path, KEY, last)
    assert first_read.refused_count(tmp_path, KEY, last + timedelta(hours=1)) == 2
    assert first_read.refused_count(tmp_path, KEY, last + timedelta(hours=1, seconds=1)) == 0
    assert list(tmp_path.iterdir()) == []


def test_断った回数の記録にリクエストの文は残らず_質問としても数えない(main: Path, reader: Reader) -> None:  # noqa: F811
    reader.answer = _answer("topic")
    _check(main)
    (kept,) = _folder(main).glob("*.json")
    assert set(json.loads(kept.read_text(encoding="utf-8"))) == {"refused", "at"}
    assert store.questions(_folder(main), True) == []


# --- AI に渡すもの ---------------------------------------------------------------


def test_渡した文だけが渡り_道具も設定も会話も渡らない(main: Path, reader: Reader) -> None:  # noqa: F811
    _check(main, first_read.open_key(main, "会話の目印", "区分の目印", "対象の目印"))
    ((argv, prompt, seen),) = reader.calls
    assert prompt == first_read.reading_prompt(SECTIONS, False) and all(s.text in prompt for s in SECTIONS)
    assert not [mark for mark in ("目印", str(main)) if mark in prompt or mark in " ".join(argv)]
    values = {name: argv[argv.index(name) + 1] for name in ("--tools", "--setting-sources", "--model")}
    assert values == {"--tools": "", "--setting-sources": "", "--model": "haiku"}
    assert {"--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"} <= set(argv)
    assert not {"--allowed-tools", "--mcp-config", "--add-dir", "--settings", "--resume"} & set(argv) and seen == []


def test_シークレットの値は伏せてから渡す(main: Path, reader: Reader, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    secret = "見本の値" * 5
    monkeypatch.setenv("SAMPLE_API_TOKEN", secret)
    _check(main, sections=(Section("premise", "前提", f"値は {secret} である"),))
    assert secret not in reader.calls[0][1]


def test_検証リクエストでは_何を確かめるのかを聞く() -> None:
    assert "何を確かめて" in first_read.reading_prompt(SECTIONS, True)
    assert "何を確かめて" not in first_read.reading_prompt(SECTIONS, False)


# --- 使用量 ----------------------------------------------------------------------


def test_使った量は_断っても失敗しても_token_use_で読める(main: Path, reader: Reader) -> None:  # noqa: F811
    for answer in (_answer(), _answer("topic"), None):
        reader.answer = answer
        _check(main)
    now = datetime.now(timezone.utc)
    since = now - timedelta(minutes=1)
    rows = {s.id: s for s in token_use.by_source(token_use.uses(main, since), now)}
    got = rows[history.ASK_FIRST_READ]
    assert (got.name, got.calls, got.tokens, got.unread, got.main) == ("初見の確かめ", 3, 3000, 0, False)
    (last,) = [r for r in history.read(places.resolve("ndf-queue", main), since) if not r["ok"]]
    assert last["error"] == ai.Failed.__name__  # AI の回答の文を履歴に残さない


def test_使っていない間は_token_use_の並びに加わらない() -> None:
    assert history.ASK_FIRST_READ not in {s.id for s in token_use.by_source([], datetime.now(timezone.utc))}
