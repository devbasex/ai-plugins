"""Vision への提案を選ぶ質問（#7895）: 1 つの質問で提案を 3 つまで、1 つずつ「作る・後で・作らない」を選べる。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Optional

import pytest
from ask_forms import ASKED

from ndf import contracts
from ndf.contracts import result
from ndf.core import places
from ndf.domains.ask import cli, files, proposal_ask, window

NO_REASON = proposal_ask.NO_REASON
TITLES = ["使われない画面を消す", "検索を足す", "通知をまとめる"]


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """フロントのあるセッションの、人の端末。"""
    root = tmp_path / "main"
    root.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    monkeypatch.chdir(root)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    for name in ("SLACK_BOT_TOKEN", "CLAUDECODE", "CODEX_THREAD_ID", "NDF_BEGINNER_STAGE"):
        monkeypatch.delenv(name, raising=False)
    return root


@pytest.fixture
def by_step(monkeypatch: pytest.MonkeyPatch) -> None:
    """質問の形が「選ぶだけ」の利用者。"""
    monkeypatch.setenv("NDF_BEGINNER_STAGE", "grade3")
    monkeypatch.setenv("NDF_FEATURE_BEGINNER_MODE", "1")


def proposal_form(count: int = 3) -> dict[str, Any]:
    form = {
        **ASKED,
        "findings": ["調べられなかった Vision の文: 1 つ"],
        "evidence": [{"kind": "file", "ref": ".ndf/mvv.md:1", "excerpt": "x", "clipped": False, "redacted": False}],
        "recommendation": {"option": "全部後で", "reason": "急ぐものが無い"},
    }
    items = [proposal_ask.Item(t, [f"効く Vision: {t}", "根拠: 直近 90 日の利用が 0 回"]) for t in TITLES]
    return proposal_ask.with_items(form, (items * 2)[:count])


def _put(main: Path, count: int = 3) -> str:
    return str(window.put_question(proposal_form(count), main, main)["id"])


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    capsys.readouterr()
    code = cli.main(list(argv))
    got: dict[str, Any] = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result.errors(got, code) == []
    return got


def _kept(main: Path, ident: str) -> dict[str, Any]:
    found = files.question_at(places.prepare("ndf-ask", main), ident)
    assert found is not None
    return found


def _picks(main: Path, ident: str) -> list[tuple[int, str, Optional[str]]]:
    return [(c["number"], c["choice"], c["reason"]) for c in _kept(main, ident)["answer"]["choices"]]


@pytest.mark.parametrize("count", [0, 4])
def test_a_question_holds_one_to_three_proposals(count: int) -> None:
    with pytest.raises(ValueError):
        proposal_form(count)


@pytest.mark.parametrize(
    ("argv", "wanted"),
    [
        (
            ["--note", "1 作る、2 作らない: 使う人が、まだいる、3 後で"],
            [("作る", None), ("作らない", "使う人が、まだいる"), ("後で", None)],
        ),
        (["--note", "３：後で\n１ 作らない\n２は作る"], [("作らない", NO_REASON), ("作る", None), ("後で", None)]),
        (["--option", "全部作る"], [("作る", None)] * 3),
        (["--note", "全部後で"], [("後で", None)] * 3),
        (["--option", "全部作らない", "--note", "先に速くする"], [("作らない", "先に速くする")] * 3),
    ],
)
def test_each_proposal_gets_its_own_choice(
    main: Path, capsys: pytest.CaptureFixture[str], argv: list[str], wanted: list[tuple[str, Optional[str]]]
) -> None:
    ident = _put(main)
    (item,) = _run(capsys, "answer", ident, *argv)["items"]
    assert contracts.schema_errors(item, "schemas/ask.schema.json#/$defs/question") == []
    assert _picks(main, ident) == [(n, *row) for n, row in enumerate(wanted, 1)]


@pytest.mark.parametrize(
    "argv",
    [
        ["--note", "1 作る、2 後で"],  # 足りない
        ["--note", "1 作る、2 後で、3"],
        ["--note", "1 作る、2 後で、4 作る"],
        ["--note", "1 作る、1 後で、2 作る、3 作る"],
        ["--note", "1 作る、2 後で、3 作るのはやめる"],
        ["--note", "進めてください"],
        ["--option", "作る"],
        ["--option", "1 作る"],
        ["--option", "全部作る", "--note", "ただし 2 は作らない"],
        ["--option", "全部作らない", "--note", "2 だけは欲しい"],
        [],
    ],
)
def test_an_unreadable_or_short_answer_is_refused_with_how_to_write(
    main: Path, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    ident = _put(main)
    got = _run(capsys, "answer", ident, *argv)
    assert got["cause"]["kind"] == "invalid" and "1 作る、2 作らない" in got["summary"]
    assert _kept(main, ident)["state"] == "waiting"


@pytest.mark.parametrize("marker", ["CLAUDECODE", "CODEX_THREAD_ID"])
def test_an_ai_cannot_answer(main: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, marker: str) -> None:
    ident = _put(main)
    monkeypatch.setenv(marker, "1")
    assert _run(capsys, "answer", ident, "--option", "全部作る")["cause"]["kind"] == "refused"
    assert _kept(main, ident)["state"] == "waiting"


def test_a_screen_that_does_not_know_the_items_still_shows_every_proposal(main: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _put(main)
    (item,) = _run(capsys, "list")["items"]
    assert [o["label"] for o in item["options"]] == ["全部作る", "全部後で", "全部作らない"]
    assert all(any(title in line for line in item["findings"]) for title in TITLES)


def test_only_ndf_opens_the_question_and_nobody_revises_it(main: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = main / "q.json"
    path.write_text(json.dumps({"source": proposal_ask.SOURCE, "happens_next": "x"}), encoding="utf-8")
    assert _run(capsys, "open", "--language", "ja", "--file", str(path))["cause"]["kind"] == "invalid"
    ident = _put(main)
    assert _run(capsys, "revise", ident, "--reason", "直す", "--language", "ja", "--file", str(path))["cause"]["kind"] == "precondition"


def test_a_choose_one_user_picks_one_proposal_at_a_time(main: Path, capsys: pytest.CaptureFixture[str], by_step: None) -> None:
    ident = _put(main)
    for number, choice in enumerate(("作る", "作らない", "後で"), 1):
        (item,) = _run(capsys, "list")["items"]
        assert contracts.schema_errors(item, "schemas/ask.schema.json#/$defs/question") == []
        labels = [o["label"] for o in item["options"]]
        assert item["id"] == ident and labels == [f"{number} {c}" for c in ("作る", "後で", "作らない")]
        assert all(o["shown"] for o in item["options"]) and item["recommendation"]["option"] in labels
        assert _run(capsys, "answer", ident, "--option", f"{number} {choice}")["status"] == "ok"
    assert _picks(main, ident) == [(1, "作る", None), (2, "作らない", NO_REASON), (3, "後で", None)]
    assert _run(capsys, "answer", ident, "--option", "3 後で")["metrics"]["applied"] is False


def test_answering_a_step_twice_does_not_answer_the_next_one(main: Path, capsys: pytest.CaptureFixture[str], by_step: None) -> None:
    ident = _put(main)
    for _ in range(2):
        (item,) = _run(capsys, "answer", ident, "--option", "1 作る")["items"]
        assert item["options"][0]["label"] == "2 作る"
    assert _run(capsys, "answer", ident, "--option", "1 後で")["cause"]["kind"] == "precondition"


def test_a_child_session_leaves_the_choice_to_the_guardian(
    main: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, by_step: None
) -> None:
    monkeypatch.setenv("NDF_KIDS_STAGE", "g3")
    ident = _put(main, 1)
    assert _run(capsys, "list")["items"] == []
    assert _run(capsys, "answer", ident, "--option", "1 作る")["cause"]["kind"] == "refused"
    (item,) = _run(capsys, "list", "--guardian")["items"]
    assert item["options"][0]["label"] == "1 作る"
    assert _run(capsys, "answer", ident, "--guardian", "--option", "1 作る")["status"] == "ok"
    assert _picks(main, ident) == [(1, "作る", None)]
