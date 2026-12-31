"""4 つのエントリポイント（`ndf ask open`・`forward`・`revise` と `ndf supervisor --draft-ask`）が、人へ出すか直しを残す前に初見の確かめを
掛け、結果を残す（#7827）。AI の回答は作り物にする。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import pytest
from ask_forms import ASKED, OUTPUT, issue_answer, serve_github
from first_read_forms import UNKNOWN, Reader, reading
from ndf.core import places
from ndf.domains.ask import cli, files, first_read, intake, store, window
from ndf.domains.queue import ask_draft

from .test_queue_ask_draft import ANSWER, FIRST, World, _body, _questions
from .test_queue_decisions import _cycle
from .test_queue_intake import main  # noqa: F401

GIVEN: dict[str, Any] = {
    "source": "ndf-ask:cost",
    **ASKED,
    "question": "有料の環境を足すか",
    "findings": ["手元では 3 倍の時間がかかる"],
    "evidence": [OUTPUT],
    "materials": [{"kind": "inline", "place": "memo.md", "title": "費用の表"}],
    "options": [{"label": "足す", "changes": "月 10 ドル増える"}, {"label": "足さない", "changes": "確かめが 3 倍かかる"}],
    "recommendation": {"option": "足さない", "reason": "急がないため"},
}
REQUEST: dict[str, Any] = {
    "kind": "verification",
    **{name: ASKED[name] for name in ("premise", "problem", "to_decide")},
    "title": "ログインできること",
    "target": {"ref": "#12", "title": "ログイン", "version": "0.1.0"},
    "why_you": "本人のログインが必要",
    "cost": "5 分。止まるものは無い",
    "preparation": "無し",
    "steps": [{"open": "画面", "do": "押す", "expect": "開く"}],
    "rollback": "不要",
}
# 質問の文のほかに置き、初見の AI に渡ってはならない語
HIDDEN = ("会話の目印", "抜粋の目印", "資料の中身の目印", "直す理由の目印")


@pytest.fixture(autouse=True)
def first_read_answers() -> None:
    """確かめを差し替えない（`tests/conftest.py` の同じ名前の fixture を置き換える）。"""


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> Reader:
    return Reader(monkeypatch)


class Entry:
    """エントリポイント 1 つ。`run` は 1 回打った結果、`kept` は人へ出すか直した質問（まだなら None）、`record` は `first_read` を残すファイル。"""

    def __init__(self, main: Path, capsys: pytest.CaptureFixture[str], name: str) -> None:  # noqa: F811
        self.main, self.capsys, self.name = main, capsys, name
        self.folder = places.prepare("ndf-ask", main)
        self.given, self.ident = GIVEN, ""
        self.world = World(_body(FIRST, text="抜粋の目印"))
        if name == "draft":
            _cycle(self.world, main)
            self.ident = _questions(main)[0]["id"]
        elif name in ("forward", "revise"):
            held = {"state": files.HELD, "issue": None, "gate": False} if name == "forward" else None
            evidence = [{**OUTPUT, "excerpt": "抜粋の目印", "clipped": False, "redacted": False}]
            asked = {**{k: v for k, v in GIVEN.items() if k != "materials"}, "evidence": evidence}
            self.ident = window.put_question(asked, main, main, "会話の目印", intake=held)["id"]

    def run(self) -> dict[str, Any]:
        if self.name == "draft":
            return ask_draft.draft(self.main, self.ident, "ja", lambda _repo: self.world.issues)  # type: ignore[arg-type,return-value]
        given = {"changes_if": "毎日使うなら足す"} if self.name == "revise" else self.given
        Path("given.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
        why = ["--reason", "直す理由の目印"] if self.name == "revise" else []
        argv = [self.name, *([self.ident] if self.ident else []), *why, "--file", "given.json", "--language", "ja"]
        return self.ask(*argv)

    def ask(self, *argv: str) -> dict[str, Any]:
        self.capsys.readouterr()
        cli.main(list(argv))
        return dict(json.loads(self.capsys.readouterr().out.strip().splitlines()[-1]))

    def kept(self) -> Optional[dict[str, Any]]:
        if self.name == "open":
            return next(iter(store.questions(self.folder, True)), None)
        now = store.present_question(self.folder, self.ident)
        out = now[files.REVISION] > 0 if self.name == "revise" else intake.shown(now)
        return now if out else None

    def record(self) -> dict[str, Any]:
        kept = self.kept()
        assert kept is not None
        row = {"open": files.QUESTION, "revise": files.REVISED}.get(self.name, files.FORWARDED)
        path = (
            files.revision_file(self.folder, kept["id"], 1) if row == files.REVISED else files.question_file(self.folder, row, kept["id"])
        )
        return dict(json.loads(path.read_text(encoding="utf-8"))["first_read"])

    def saved(self) -> dict[Path, bytes]:
        """質問ごとのフォルダに残したファイル（断った回数を除く）。"""
        return {p: p.read_bytes() for p in self.folder.glob("*/*") if p.is_file()}


@pytest.fixture(params=["open", "forward", "revise", "draft"])
def entry(
    main: Path,  # noqa: F811
    reader: Reader,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> Entry:
    serve_github(monkeypatch, {"/repos/o/r/issues/123": issue_answer(123, title="保存の場所を移す")})
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "会話の目印")
    (main / "a.py").write_text("抜粋の目印\n", encoding="utf-8")
    (main / "memo.md").write_text("資料の中身の目印\n", encoding="utf-8")
    reader.drafts = [ANSWER]
    return Entry(main, capsys, request.param)


only = pytest.mark.parametrize


def _screen_text(question: dict[str, Any]) -> str:
    """今のフロントが読む質問の中身。"""
    return json.dumps(question["request"] if "request" in question else question["findings"], ensure_ascii=False)


# --- どのエントリポイントでも同じこと --------------------------------------------------------


def test_検査を通ると_1_回だけ読ませ_通じれば出て_結果が残る(entry: Entry, reader: Reader) -> None:
    got = entry.run()
    assert got["status"] == "ok" and len(reader.calls) == 1
    kept = entry.record()
    assert (kept["result"], kept["reason"]) == ("understood", None) and datetime.fromisoformat(kept["at"]).tzinfo is not None
    now = entry.kept()
    assert now is not None and now["first_read"] == kept
    assert first_read.NOT_READ not in json.dumps([got, entry.ask("show", now["id"])], ensure_ascii=False)


@only("entry", ["open", "forward", "revise"], indirect=True)
@only("answer", [reading("problem"), reading(words={"手元": UNKNOWN})])
def test_通じなければ_出ずに直す所が返り_続けて_2_回断った後は確かめずに出る(entry: Entry, reader: Reader, answer: dict[str, Any]) -> None:
    reader.answer = answer
    before, shown = entry.saved(), entry.kept()
    for time in (1, 2):
        got = entry.run()
        assert got["status"] == "stopped" and got["items"] and all(row["rewrite"] for row in got["items"])
        assert got["metrics"]["first_read"] == {"result": "refused", "refused": time, "limit": 2}
        assert entry.saved() == before and entry.kept() == shown
    got = entry.run()
    assert got["status"] == "ok" and got["metrics"]["first_read"]["result"] == "limit" and len(reader.calls) == 2
    assert entry.record()["result"] == "limit" and "2 回断られた後" in entry.record()["reason"]
    assert first_read.NOT_READ in got["summary"] and first_read.NOT_READ in _screen_text(got["items"][0])
    assert list(entry.folder.glob("first-read-*.json")) == []  # 次に出すものは、また確かめる


def test_呼び出しに失敗すると_確かめていないことを結果と質問と記録に書いて出る(entry: Entry, reader: Reader) -> None:
    reader.answer = None
    got = entry.run()
    now = entry.kept()
    assert got["status"] == "ok" and now is not None and first_read.NOT_READ in got["summary"]
    kept = entry.record()
    assert kept["result"] == "failed" and kept["reason"] and "回答の末尾" not in kept["reason"]
    shown = entry.ask("show", now["id"])
    (item,) = shown["items"]
    assert first_read.NOT_READ in _screen_text(item)
    assert [row["key"] for row in item["brief"] if first_read.NOT_READ in row["text"]] == ["facts"]


def test_質問の文だけが渡り_会話も資料の中身も渡らず_道具も使えない(entry: Entry, reader: Reader) -> None:
    entry.run()
    ((argv, prompt, seen),) = reader.calls
    said = ANSWER if entry.name == "draft" else GIVEN
    assert all(said[name] in prompt for name in ("premise", "problem", "to_decide")) and said["recommendation"]["reason"] in prompt
    assert [mark for mark in (*HIDDEN, str(entry.main)) if mark in prompt or mark in " ".join(argv)] == []
    assert argv[argv.index("--tools") + 1] == "" and "--resume" not in argv and seen == []


# --- エントリポイントごとのこと --------------------------------------------------------------


@only("entry", ["open", "forward", "revise"], indirect=True)
def test_ほかの検査で断られた文は_読ませない(entry: Entry, reader: Reader) -> None:
    entry.given = {**GIVEN, "problem": "前回の件のとおり、始められない"}
    if entry.name == "revise":
        Path("bad.json").write_text(json.dumps({"problem": "前回の件のとおり、始められない"}, ensure_ascii=False), encoding="utf-8")
        got = entry.ask("revise", entry.ident, "--reason", "直すため", "--file", "bad.json", "--language", "ja")
    else:
        got = entry.run()
    assert got["status"] == "stopped" and reader.calls == [] and "first_read" not in got["metrics"]


@only("entry", ["open"], indirect=True)
def test_検証リクエストは_手順も読ませ_確かめていないことを準備に書く(entry: Entry, reader: Reader) -> None:
    entry.given, reader.answer = REQUEST, None
    got = entry.run()
    assert got["status"] == "ok" and "何を確かめて" in reader.calls[0][1] and "本人のログインが必要" in reader.calls[0][1]
    assert first_read.NOT_READ in got["items"][0]["request"]["preparation"]
    now = entry.kept()
    assert now is not None and now["first_read"]["result"] == "failed" and "first_read" not in now["request"]


@only("entry", ["open"], indirect=True)
def test_フロントの無い会話でも_残さない質問の全文に_確かめていないことを書く(
    entry: Entry, reader: Reader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NDF_ASK_SCREEN")
    reader.answer = reading("topic")
    assert entry.run()["status"] == "stopped"
    reader.answer = None
    got = entry.run()
    assert got["status"] == "ok" and first_read.NOT_READ in got["metrics"]["material_text"] and entry.kept() is None


@only("entry", ["open"], indirect=True)
def test_学ぶ問いは読ませない(entry: Entry, reader: Reader, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.learn, "open_problem", lambda *_: None)
    options = [{"label": name, "changes": "画面が変わる", "reason": "動きを書いたため"} for name in ("止まる", "続く")]
    entry.given = {
        "source": files.LEARN, "issue": 7, "aspect": "exceptions", "phase": "pr", "question": "通信が切れると、画面はどうなる？", "options": options,
    }  # fmt: skip
    got = entry.run()
    assert got["status"] == "ok" and reader.calls == [] and "first_read" not in got["metrics"]


@only("entry", ["revise"], indirect=True)
def test_確かめずに出した質問を_通じる文に直すと_マーカーが消える(entry: Entry, reader: Reader) -> None:
    reader.answer = None
    assert first_read.NOT_READ in _screen_text(entry.run()["items"][0])
    reader.answer = reading()
    Path("more.json").write_text(json.dumps({"changes_if": "費用が下がったとき"}, ensure_ascii=False), encoding="utf-8")
    got = entry.ask("revise", entry.ident, "--reason", "直すため", "--file", "more.json", "--language", "ja")
    assert got["status"] == "ok" and first_read.NOT_READ not in _screen_text(got["items"][0])
    assert first_read.NOT_READ not in reader.calls[-1][1]


@only("entry", ["revise"], indirect=True)
def test_前の形の質問の直しも読ませ_直せる前の形の欄の名前で直す所を返す(entry: Entry, reader: Reader) -> None:
    old = {k: v for k, v in GIVEN.items() if k not in ("premise", "problem", "to_decide", "materials")}
    evidence = [{**OUTPUT, "excerpt": "x", "clipped": False, "redacted": False}]
    asked = {**old, "background": "確かめの場所の話", "blocked": "確かめを始められない", "evidence": evidence}
    entry.ident = window.put_question(asked, entry.main, entry.main, "会話の目印")["id"]
    reader.answer = reading("topic", "problem")
    got = entry.run()
    assert got["status"] == "stopped" and [row["name"] for row in got["items"]] == ["background", "blocked"]
    assert all(text in reader.calls[0][1] for text in ("確かめの場所の話", "確かめを始められない", "毎日使うなら足す"))


# --- 資料を書く AI へ戻す --------------------------------------------------------


@only("entry", ["draft"], indirect=True)
def test_書かせた資料が通じなければ_直す所を渡して書き直させ_3_回目は確かめずに人へ出す(entry: Entry, reader: Reader) -> None:
    reader.drafts = [{**ANSWER, "changes_if": f"夜間に使う人が {n} 人見つかったとき"} for n in (1, 2, 3)]
    reader.answer = reading("problem")
    got = entry.run()
    now = entry.kept()
    assert got["status"] == "ok" and now is not None and len(reader.draft_prompts) == 3 and len(reader.calls) == 2
    assert now["changes_if"] == reader.drafts[2]["changes_if"]
    assert all("problem を足す" in prompt for prompt in reader.draft_prompts[1:]) and "problem を足す" not in reader.draft_prompts[0]
    assert entry.record()["result"] == "limit" and first_read.NOT_READ in got["summary"]
    assert first_read.NOT_READ in _screen_text(entry.ask("show", now["id"])["items"][0])


@only("entry", ["draft"], indirect=True)
def test_書き直した資料が通じれば_マーカー無しで人へ出る(entry: Entry, reader: Reader) -> None:
    reader.drafts = [{**ANSWER, "premise": "カナリア手順の話"}, ANSWER]
    reader.answer = reading(words={"カナリア手順": UNKNOWN})  # 書き直した資料には無い言葉なので、2 回目は通じる
    got = entry.run()
    assert got["status"] == "ok" and len(reader.draft_prompts) == 2 and "「カナリア手順」" in reader.draft_prompts[1]
    assert entry.record()["result"] == "understood" and first_read.NOT_READ not in got["summary"]


@only("entry", ["draft"], indirect=True)
def test_形の検査で断られた資料は_読ませない(entry: Entry, reader: Reader) -> None:
    reader.drafts = [{**ANSWER, "findings": ["保存が止まる。費用も増える。"]}]
    assert entry.run()["status"] == "stopped"
    assert len(reader.draft_prompts) == 3 and reader.calls == [] and entry.kept() is None
