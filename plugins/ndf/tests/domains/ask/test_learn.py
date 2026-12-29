"""学ぶ問い（区分 `ndf-ask:learn`。#6736）: 工程を待たせず、一覧と知らせに出さず、人だけが任意で回答する。"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ask_forms import FOUR, OUTPUT

from ndf import contracts
from ndf.contracts import result
from ndf.core import places
from ndf.domains.ask import cli, files, shape, window
from ndf.domains.queue import cli as queue_cli

STAGES = {row["stage"]: row["mode"] for row in contracts.load_json("beginner/stages.json")["stages"]}
SESSION = "s1"


def _settings(stage: str | None, enabled: bool = True) -> None:
    folder = Path(os.environ["XDG_CONFIG_HOME"]) / "ndf" / "settings"
    folder.mkdir(parents=True, exist_ok=True)
    data = {"version": 1, "features": {"beginner_mode": enabled}, **({} if stage is None else {"beginner": {"stage": stage}})}
    (folder / "user.json").write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """ビギナーモードの利用者の、フロントの会話。"""
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    (main / "a.py").write_text("処理\n", encoding="utf-8")
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    for name in ("SLACK_BOT_TOKEN", "NDF_BEGINNER_STAGE", "CLAUDECODE"):
        monkeypatch.delenv(name, raising=False)
    _settings("starter")
    return main


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """送った知らせの文。"""
    sent: list[str] = []
    monkeypatch.setattr(window.Window, "notify", lambda self, kind, text: sent.append(text))
    return sent


def _learn(**changed: Any) -> dict[str, Any]:
    return {
        "source": "ndf-ask:learn",
        "issue": 7,
        "aspect": "exceptions",
        "phase": "pr",
        "question": "天気の通信がつながらないと、画面はどうなる？",
        "options": [
            {"label": "止まる", "changes": "画面が白いままになる", "reason": "失敗したときの動きを書いていないため"},
            {"label": "前の天気が出る", "changes": "古い天気が残る", "reason": "前の結果を取っておくため"},
        ],
        **changed,
    }


def _ordinary() -> dict[str, Any]:
    return {
        "source": "ndf-ask:cost",
        "question": "足すか",
        "blocked": "続きを始められない",
        "findings": ["遅い"],
        "evidence": [OUTPUT],
        **FOUR,
        "options": [{"label": "足す", "changes": "増える"}, {"label": "足さない", "changes": "変わらない"}],
        "recommendation": {"option": "足す", "reason": "早い"},
    }


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    code = cli.main(list(argv))
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result.errors(got, code) == []
    return got


def _open(capsys: pytest.CaptureFixture[str], given: dict[str, Any]) -> dict[str, Any]:
    Path("q.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    return _run(capsys, "open", "--language", "ja", "--file", "q.json")


def _ids(got: dict[str, Any]) -> list[str]:
    return [q["id"] for q in got["items"]]


@pytest.mark.parametrize("screen", [True, False])
def test_開くと待ちのコマンドを返さず_会話も_supervisor_も回答待ちに数えない(
    repo: Path, capsys, monkeypatch: pytest.MonkeyPatch, screen: bool
) -> None:
    if not screen:
        monkeypatch.delenv("NDF_ASK_SCREEN")
    opened = _open(capsys, _learn())
    assert (opened["status"], opened.get("next"), len(opened["items"])) == ("ok", None, 1)
    assert files.unreceived_questions(places.resolve("ndf-ask", repo).parent, SESSION) == []
    queue_cli.main(["--status"])
    status = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (status["items"], status["metrics"]["intake"]) == ([], 0)


def test_会話に届くのは_学ぶ問いでない質問の回答だけ(repo: Path, capsys, told: list[str]) -> None:
    learn, ordinary = (_ids(_open(capsys, given))[0] for given in (_learn(), _ordinary()))
    _run(capsys, "answer", learn, "--option", "止まる")
    _run(capsys, "answer", ordinary, "--option", "足す")
    assert [q["id"] for q in files.receive_answers(places.resolve("ndf-ask", repo).parent, SESSION)] == [ordinary]


def test_一覧の既定と知らせに出ず_kind_learn_でだけ返り_後の質問も隠さない(repo: Path, capsys, told: list[str]) -> None:
    ident = _ids(_open(capsys, _learn()))
    assert told == []
    ordinary = _ids(_open(capsys, _ordinary()))
    assert told == ["足すか"]  # 選ぶだけの段階は 1 つずつ出すが、先に出した学ぶ問いは数えない
    assert [_ids(_run(capsys, "list", *flags)) for flags in ((), ("--all",), ("--kind", "learn"))] == [ordinary, ordinary, ident]


def test_同じ_Issue_の同じ場面の_2_つ目を断り_ほかの場面とほかの_Issue_と取り下げた後は出せる(repo: Path, capsys) -> None:
    first = _ids(_open(capsys, _learn()))[0]
    assert _open(capsys, _learn(aspect="security"))["status"] == "stopped"
    assert [_open(capsys, _learn(**other))["status"] for other in ({"phase": "design"}, {"issue": 8})] == ["ok", "ok"]
    _run(capsys, "answer", first, "--option", "止まる")
    assert _open(capsys, _learn())["status"] == "stopped"  # 回答した後も、同じ場面には足さない
    third = _ids(_open(capsys, _learn(issue=9)))[0]
    _run(capsys, "retract", third, "--reason", "書き直す")
    assert _open(capsys, _learn(issue=9))["status"] == "ok"


@pytest.mark.parametrize("answer", [("--option", "止まる"), ("--note", "再び読み込むと思う")])
def test_回答を残す(repo: Path, capsys, answer: tuple[str, str]) -> None:
    ident = _ids(_open(capsys, _learn()))[0]
    got = _run(capsys, "answer", ident, *answer, "--by", "本人")["items"][0]
    assert (got["state"], got["answer"][answer[0][2:]], got["answer"]["by"]) == ("answered", answer[1], "本人")


def test_説明してほしいとあとでを残し_その後も回答できる(repo: Path, capsys) -> None:
    ident = _ids(_open(capsys, _learn()))[0]
    for flag, reply in (("--option", "説明してほしい"), ("--note", "あとで")):
        got = _run(capsys, "answer", ident, flag, reply)
        assert (got["status"], got["items"][0]["state"], got["items"][0]["reply"]["option"]) == ("ok", "waiting", reply)
    (listed,) = _run(capsys, "list", "--kind", "learn")["items"]
    assert listed["reply"]["option"] == "あとで"
    assert _run(capsys, "answer", ident, "--option", "止まる")["items"][0]["answer"]["option"] == "止まる"
    assert _run(capsys, "answer", ident, "--option", "あとで")["status"] == "stopped"


@pytest.mark.parametrize("reply", ["止まる", "説明してほしい", "あとで"])
def test_AI_の中からの回答は断り_何も残さない(repo: Path, capsys, monkeypatch: pytest.MonkeyPatch, reply: str) -> None:
    ident = _ids(_open(capsys, _learn()))[0]
    monkeypatch.setenv("CLAUDECODE", "1")
    refused = _run(capsys, "answer", ident, "--option", reply)
    assert (refused["status"], refused["cause"]["kind"]) == ("stopped", "refused")
    kept = _run(capsys, "show", ident)["items"][0]
    assert (kept["state"], kept["answer"], kept["reply"]) == ("waiting", None, None)


@pytest.mark.parametrize("name", ["issue", "aspect", "phase", "question", "options", "options/1/changes", "options/1/reason"])
def test_欠けた項目があれば場所を返して断る(repo: Path, capsys, name: str) -> None:
    given = _learn()
    holder: Any = given["options"][1] if "/" in name else given
    del holder[name.rsplit("/", 1)[-1]]
    got = _open(capsys, given)
    assert (got["status"], got["metrics"]["missing"]) == ("stopped", [name])
    assert _run(capsys, "list", "--kind", "learn", "--all")["items"] == []


@pytest.mark.parametrize(
    ("changed", "where"),
    [
        ({"phase": "review"}, "phase"),
        ({"aspect": "cost"}, "aspect"),
        ({"options": [_learn()["options"][0]] * 2}, "options"),
        ({"options": [{**_learn()["options"][0], "label": "あとで"}, _learn()["options"][1]]}, "options/0/label"),
    ],
)
def test_決めた値でない観点と場面と_重なる選択肢の名前を断る(repo: Path, capsys, changed: dict[str, Any], where: str) -> None:
    got = _open(capsys, _learn(**changed))
    assert (got["status"], [row["name"] for row in got["items"]]) == ("stopped", [where])


def test_そろった質問は_観点と場面と選択肢の結果と理由が記録に残る(repo: Path, capsys) -> None:
    given = _learn()
    _open(capsys, given)
    (kept,) = _run(capsys, "list", "--kind", "learn")["items"]
    assert (kept["aspect"], kept["phase"], kept["issue"]) == ("exceptions", "pr", 7)
    # starter の文の直しは常用漢字の文を変えない。見せる名前（shown）だけが足される
    assert [{k: o[k] for k in ("label", "changes", "reason")} for o in kept["options"]] == given["options"]
    assert contracts.schema_errors(kept, shape.SCHEMA) == []


@pytest.mark.parametrize(
    ("stage", "enabled", "status"),
    [
        *((stage, True, "ok" if mode == "beginner" else "stopped") for stage, mode in STAGES.items()),
        ("starter", False, "stopped"),
        (None, True, "stopped"),
    ],
)
def test_フラグが_On_のビギナーモードの利用者にだけ開く(repo: Path, capsys, stage: str | None, enabled: bool, status: str) -> None:
    _settings(stage, enabled)
    assert _open(capsys, _learn())["status"] == status
    assert len(_run(capsys, "list", "--kind", "learn")["items"]) == (status == "ok")
