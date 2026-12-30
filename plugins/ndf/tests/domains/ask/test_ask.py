"""`ndf ask`: 材料の欠けた質問を拒み、抜粋を実物から取り、別のプロセスの回答を待つ側へ 1 回だけ届ける（#5995）。"""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from ask_forms import FOUR, OUTPUT, URL_TARGET, issue_answer
from ndf import child_command, contracts
from ndf.adapters import notify as slack
from ndf.domains.ask import cli, evidence, shape, store

TOKEN = "ghp_" + "a1B2" * 9


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    (main / "a.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)
    return main


def _given(**changed: Any) -> dict[str, Any]:
    return {
        "source": "ndf-ask:cost",
        "question": "有料の環境を足すか",
        "blocked": "負荷の確かめを始められない",
        "findings": ["手元では 3 倍の時間がかかる"],
        "evidence": [{**OUTPUT, "ref": "a.py:2-3"}],
        **FOUR,
        "options": [{"label": "足す", "changes": "月 10 ドル増える"}, {"label": "足さない", "changes": "確かめが 3 倍かかる"}],
        "recommendation": {"option": "足さない", "reason": "急がないため"},
        **changed,
    }


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    cli.main(list(argv))
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _open(capsys: pytest.CaptureFixture[str], given: Any) -> dict[str, Any]:
    Path("q.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    return _run(capsys, "open", "--language", "ja", "--file", "q.json")


def _asked(capsys: pytest.CaptureFixture[str]) -> str:
    return _open(capsys, _given())["items"][0]["id"]


@pytest.mark.parametrize("name", ["source", *FOUR, "question", "blocked", "findings", "evidence", "options", "recommendation"])
def test_必須の項目が欠けるか空なら_欠けた項目を返して出さない(repo: Path, capsys: pytest.CaptureFixture[str], name: str) -> None:
    given = _given()
    empty = {**given, name: [] if isinstance(given[name], list) else {} if isinstance(given[name], dict) else " "}
    for bad in ({k: v for k, v in given.items() if k != name}, empty):
        got = _open(capsys, bad)
        assert got["status"] == "stopped"
        assert got["metrics"]["missing"][0].startswith(name)
    assert _run(capsys, "list", "--all")["items"] == []


def test_選択肢ごとに変わることと推奨の理由が無ければ拒み_欠けた場所を並べる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    got = _open(capsys, _given(options=[{"label": "足す"}, {"label": "足さない", "changes": "変わる"}], recommendation={"option": "足す"}))
    assert got["metrics"]["missing"] == ["options/0/changes", "recommendation/reason"]


@pytest.mark.parametrize(
    ("changed", "where"),
    [
        ({"source": "ndf-gate:2"}, "source"),  # 承認は ndf run --approve で行い、この回答を代わりにしない
        ({"recommendation": {"option": "無い", "reason": "急がないため"}}, "recommendation/option"),
        ({"options": [{"label": "足さない", "changes": "変わる"}] * 2}, "options"),
        ({"evidence": [{"kind": "file", "ref": "a.py:1", "excerpt": "AI が書いた抜粋"}]}, "evidence/0"),
        ({"evidence": [{"kind": "file", "ref": "none.py:1"}]}, "evidence/0/ref"),
        ({"evidence": [{"kind": "file", "ref": "a.py:4"}]}, "evidence/0/ref"),
        ({"evidence": [{"kind": "file", "ref": "a.py"}]}, "evidence/0/ref"),
        ({"evidence": [{"kind": "output", "ref": "none.txt", "command": "make"}]}, "evidence/0/ref"),
        ({"evidence": [{"kind": "issue", "ref": "5995"}]}, "evidence/0/ref"),
    ],
)
def test_誤った値と参照先の無い根拠を_場所と理由を返して拒む(
    repo: Path, capsys: pytest.CaptureFixture[str], changed: dict[str, Any], where: str
) -> None:
    got = _open(capsys, _given(**changed))
    assert (got["status"], got["items"][0]["name"], got["metrics"]["missing"]) == ("stopped", where, [])


def test_抜粋を参照先の実物から取り_秘密らしい値を伏せる(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / "out.txt").write_text("\n".join([*(f"line {i}" for i in range(100)), f"token={TOKEN}"]), encoding="utf-8")
    (repo / "key.txt").write_text("-----BEGIN PRIVATE KEY-----\nQUJDRA\n-----END PRIVATE KEY-----\n", encoding="utf-8")
    monkeypatch.setattr(evidence, "read_issue", lambda repo, number: issue_answer(number, title=f"{repo} の {number}"))
    refs = [
        {**OUTPUT, "ref": "a.py:2-3", "note": "ここ"},
        {"kind": "output", "ref": "out.txt", "command": "make test"},
        {**OUTPUT, "ref": "key.txt:2"},
        {"kind": "issue", "ref": "o/r#7"},
    ]
    got = _open(capsys, _given(evidence=refs))["items"][0]["evidence"]
    assert (got[0]["excerpt"], got[0]["clipped"], got[0]["redacted"]) == ("two\nthree", False, False)
    assert "line 99" in got[1]["excerpt"] and "line 1\n" not in got[1]["excerpt"] and TOKEN not in got[1]["excerpt"]
    assert (got[1]["clipped"], got[1]["redacted"], got[2]["redacted"]) == (True, True, True)
    assert "QUJDRA" not in got[2]["excerpt"]
    assert (got[3]["excerpt"], got[3]["url"]) == ("o/r の 7\n\n本文", "https://github.com/o/r/issues/7")


def _child(*argv: str) -> "subprocess.Popen[str]":
    return subprocess.Popen(child_command.ndf_command("ask", *argv), stdout=subprocess.PIPE, text=True)


def _result_of(child: "subprocess.Popen[str]") -> dict[str, Any]:
    out, _ = child.communicate(timeout=60)
    return json.loads(out.strip().splitlines()[-1])


def test_待つ側を落として起動し直しても_別のプロセスの回答が_1_回だけ届く(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    opened = _open(capsys, _given())
    ident = opened["items"][0]["id"]
    assert opened["next"]["argv"] == ["ndf", "ask", "wait", ident]
    killed = _child("wait", ident)
    with pytest.raises(subprocess.TimeoutExpired):  # 回答が無い間は待ち続ける
        killed.wait(timeout=3)
    killed.kill()
    killed.communicate()
    assert _result_of(_child("answer", ident, "--option", "足す", "--by", "オーナー"))["metrics"]["applied"] is True
    waits = [_result_of(child) for child in [_child("wait", ident), _child("wait", ident)]]  # 同時に待っても受け取るのは 1 つ
    again = _run(capsys, "wait", ident)
    assert sorted(w["metrics"]["delivered"] for w in [*waits, again]) == [False, False, True]
    assert {w["items"][0]["answer"]["option"] for w in [*waits, again]} == {"足す"}


def test_回答を待っている間に届いた回答で_待ちが終わる(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    ident = _asked(capsys)
    real = store.limits.value
    monkeypatch.setattr(store.limits, "value", lambda name, key: 0.02 if key == "interval" else real(name, key))
    folder = cli.places.prepare("ndf-ask", repo)
    late = threading.Timer(0.2, lambda: store.settle(folder, ident, store.ANSWERED, {"option": None, "note": "別の案", "by": None}))
    late.start()
    got = _run(capsys, "wait", ident)
    late.join()
    assert (got["metrics"]["woke_by"], got["metrics"]["delivered"], got["items"][0]["answer"]["note"]) == ("answered", True, "別の案")


def test_上限の秒で戻ったら_同じ質問を待ち直すコマンドを返す(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    ident = _asked(capsys)
    monkeypatch.setattr(store.limits, "seconds", lambda name: 0)
    got = _run(capsys, "wait", ident)
    assert (got["metrics"]["woke_by"], got["next"]["argv"][1:]) == ("timeout", ["ask", "wait", ident])


def test_同じ回答は_1_回だけ効き_違う回答と取り下げは受けない(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _asked(capsys)
    first = _run(capsys, "answer", ident, "--option", "足す")
    second = _run(capsys, "answer", ident, "--option", "足す")
    assert (first["metrics"]["applied"], second["metrics"]["applied"]) == (True, False)
    assert second["items"][0]["answer"] == first["items"][0]["answer"]
    for argv in (["answer", ident, "--option", "足さない"], ["retract", ident, "--reason", "x"]):
        assert _run(capsys, *argv)["cause"]["kind"] == "precondition"
    assert _run(capsys, "show", ident)["items"][0]["answer"]["option"] == "足す"


def test_取り下げた質問は回答を受けず_待ちが終わり_一覧から外れる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _asked(capsys)
    assert [q["id"] for q in _run(capsys, "list")["items"]] == [ident]
    assert _run(capsys, "retract", ident, "--reason", "自分で決めた")["metrics"]["applied"] is True
    assert _run(capsys, "answer", ident, "--option", "足す")["status"] == "stopped"
    waited = _run(capsys, "wait", ident)
    assert (waited["metrics"]["woke_by"], waited["metrics"]["delivered"], "next" in waited) == ("retracted", False, False)
    assert _run(capsys, "list")["items"] == []
    assert [q["state"] for q in _run(capsys, "list", "--all")["items"]] == ["retracted"]


@pytest.mark.parametrize("argv", [("--option", "無い名前"), ("--note", " "), ()])
def test_選択肢に無い名前と空の回答は拒む(repo: Path, capsys: pytest.CaptureFixture[str], argv: tuple[str, ...]) -> None:
    ident = _asked(capsys)
    assert _run(capsys, "answer", ident, *argv)["cause"]["kind"] == "invalid"
    assert _run(capsys, "show", ident)["items"][0]["state"] == "waiting"


@pytest.mark.parametrize(
    ("note", "option", "kept"),
    [
        (" 足す \n", "足す", None),  # 文が選択肢の名前そのもの
        ("足す\n来月から\n上限を見る", "足す", "来月から\n上限を見る"),  # 1 行目が選択肢の名前（nd-factory が送る形）
        ("足すかは来月決める", None, "足すかは来月決める"),  # 名前で始まる 1 行でも、名前そのものでなければ文のまま
        ("別の環境を探す", None, "別の環境を探す"),
    ],
)
def test_選択肢の無い文だけの回答は_選択肢の名前なら_その選択肢として記録する(
    repo: Path, capsys: pytest.CaptureFixture[str], note: str, option: Any, kept: Any
) -> None:
    ident = _asked(capsys)
    answer = _run(capsys, "answer", ident, "--note", note)["items"][0]["answer"]
    assert (answer["option"], answer["note"]) == (option, kept)


@pytest.mark.parametrize("ident", ["0" * 32, "../x"])
def test_無い質問は拒む(repo: Path, capsys: pytest.CaptureFixture[str], ident: str) -> None:
    assert _run(capsys, "show", ident)["cause"]["kind"] == "precondition"


def test_フロントを持つ受け手が無ければ残さず_AskUserQuestion_の入力を返す(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NDF_ASK_SCREEN")
    got = _open(capsys, _given())
    assert (got["status"], got["metrics"]["receiver"], "next" in got) == ("ok", "none", False)
    asked = got["metrics"]["ask_user_question"]
    assert asked["metadata"] == {"source": "ndf-ask:cost"}
    assert [o["label"] for o in asked["questions"][0]["options"]] == ["足さない（推奨）", "足す"]
    assert got["items"][0]["evidence"][0]["excerpt"] == "two\nthree"
    assert _run(capsys, "list", "--all")["items"] == []


def test_出した質問を_Slack_の口で知らせ_送れなくても質問は残る(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SLACK_BOT_TOKEN", "x")
    monkeypatch.setenv("SLACK_CHANNEL_ID", "C1")
    sent: list[str] = []
    monkeypatch.setattr(slack, "slack_call", lambda method, payload, settings, timeout: sent.append(payload["text"]))
    _asked(capsys)
    assert len(sent) == 1 and "有料の環境を足すか" in sent[0]

    def down(*_args: Any) -> None:
        raise slack.PostError("Slack が落ちている")

    monkeypatch.setattr(slack, "slack_call", down)
    ident = _asked(capsys)
    assert _run(capsys, "show", ident)["items"][0]["state"] == "waiting"


def test_資料のリンクはフロントでは質問の欄に残り_端末では本文に書く行で返る(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    ident = _open(capsys, _given())["items"][0]["id"]
    shown = _run(capsys, "show", ident)["items"][0]
    assert shown["links"] == [{"kind": "doc", "url": URL_TARGET["place"], "title": URL_TARGET["title"]}]
    assert contracts.schema_errors(shown, shape.SCHEMA) == []
    monkeypatch.delenv("NDF_ASK_SCREEN")
    assert _open(capsys, _given())["metrics"]["link_lines"] == [f"{URL_TARGET['title']}: {URL_TARGET['place']}"]


def test_返す質問の形がコントラクトのスキーマに合い_バージョンを持つ(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    option = {"changes": "変わる", "compare": {"費用": "0"}, "sample": "$ make"}
    options = [{"label": "足す", **option}, {"label": "足さない", **option}]
    ident = _open(capsys, _given(options=options, changes_if="安い環境が出たら", reversible="1 行で戻せる"))["items"][0]["id"]
    _run(capsys, "answer", ident, "--option", "足す", "--note", "今月だけ")
    _run(capsys, "wait", ident)
    question = _run(capsys, "show", ident)["items"][0]
    assert contracts.schema_errors(question, shape.SCHEMA) == []
    assert question["version"] == 1
    assert contracts.schema_errors({**question, "state": "unknown"}, shape.SCHEMA) != []


def test_結果の要約と_metrics_は口ごとに決まった形で返る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """結果の組み方を 1 か所へ集める前の振る舞いを固定する（#6058）。"""
    version = {"ask_version": shape.shape_version()}

    def seen(*argv: str) -> tuple[Any, Any]:
        got = _run(capsys, *argv)
        return (got["summary"] if got["status"] == "ok" else got["cause"]["detail"]), got.get("metrics")

    first, second = _asked(capsys), _asked(capsys)
    assert seen("list") == ("回答を待つ質問 2 件", version)
    text, metrics = seen("show", first)
    assert (text.splitlines()[0], metrics) == ("# 質問: 有料の環境を足すか", version)
    assert seen("answer", first, "--option", "足す") == (f"質問 {first} に回答した", {**version, "applied": True})
    assert seen("answer", first, "--option", "足す") == (
        f"質問 {first} は先に同じ内容で回答した。何も変えていない",
        {**version, "applied": False},
    )
    assert seen("retract", first, "--reason", "x")[0] == f"質問 {first} は回答済みなので受けない"
    assert seen("retract", second, "--reason", "x") == (f"質問 {second} を取り下げた", {**version, "applied": True})
    assert seen("retract", second, "--reason", "y") == (
        f"質問 {second} は先に同じ内容で取り下げた。何も変えていない",
        {**version, "applied": False},
    )
    assert seen("answer", second, "--note", "n")[0] == f"質問 {second} は取り下げ済みなので受けない"
    said, metrics = seen("wait", first)
    assert metrics == {**version, "woke_by": "answered", "delivered": True}
    assert "への回答: 足す。回答した人: " in said and "会話で利用者へ報告する" in said and "オーガナイザー（この会話）" in said
