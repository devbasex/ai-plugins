"""`ndf ask` の検証リクエスト: 書式の欠けたリクエストを断り、人の回答だけを受け、回答に添えるものを確かめる（#6389）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf import contracts
from ndf.domains.ask import cli, reflect, shape

STEPS = [
    {"open": "設定 → シークレット", "do": "AWS の設定を貼って保存する", "expect": "一覧に 1 行増える"},
    {"open": "会話", "do": "AWS にログインしてと送る", "expect": "アカウント名が出る"},
]
# Claude Code と Codex が、会話の中で打つコマンドに渡す環境変数
RUNTIME_MARKERS = ("CLAUDECODE", "CODEX_THREAD_ID")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("NDF_ASK_SCREEN", raising=False)  # フロントが無くても検証リクエストは残す
    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)
    for marker in RUNTIME_MARKERS:  # 人の端末から打つ
        monkeypatch.delenv(marker, raising=False)
    # Issue への反映は test_queue_reflect_answers.py が確かめる
    monkeypatch.setattr(reflect, "reflect_answer", lambda _folder, question: (question, ""))
    return main


def _given(**changed: Any) -> dict[str, Any]:
    return {
        "kind": "verification",
        "premise": "新しい画面の話",
        "title": "本物の SSO の設定で AWS にログインできること",
        "target": {"ref": "#123", "title": "AWS を使えるようにする", "version": "0.14.0"},
        "problem": "まだ誰も確かめていない",
        "to_decide": "済むと #123 を閉じられる",
        "why_you": "あなたのアカウントでのログインが必要",
        "cost": "約 5 分。影響は無し",
        "preparation": "無し",
        "steps": STEPS,
        "rollback": "シークレットの行を消す",
        **changed,
    }


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    cli.main(list(argv))
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _open(capsys: pytest.CaptureFixture[str], given: Any) -> dict[str, Any]:
    Path("v.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    return _run(capsys, "open", "--language", "ja", "--file", "v.json")


def _asked(capsys: pytest.CaptureFixture[str]) -> str:
    return _open(capsys, _given())["items"][0]["id"]


def test_出した検証リクエストを読み_回答し_待つ側へ届き_形がスキーマに合う(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    opened = _open(capsys, _given())
    ident = opened["items"][0]["id"]
    assert (opened["status"], opened["next"]["argv"]) == ("ok", ["ndf", "ask", "wait", ident])
    assert f"ndf ask answer {ident} --option 期待どおり" in opened["summary"]  # 会話が人へ回答の仕方を伝える
    shown = _run(capsys, "show", ident)
    assert "| 2 | 会話 | AWS にログインしてと送る | アカウント名が出る |" in shown["summary"]
    assert [q["id"] for q in _run(capsys, "list")["items"]] == [ident]
    answered = _run(capsys, "answer", ident, "--option", "期待と違う", "--step", "2", "--note", "エラーが出た", "--by", "オーナー")
    assert answered["metrics"]["applied"] is True
    waited = _run(capsys, "wait", ident)
    got = waited["items"][0]
    assert (waited["metrics"]["delivered"], got["answer"]["step"], got["answer"]["note"], got["issue"]) == (True, 2, "エラーが出た", None)
    assert contracts.schema_errors(got, shape.SCHEMA) == []


def test_取り下げた検証リクエストは回答を受けず_待ちが終わる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _asked(capsys)
    assert _run(capsys, "retract", ident, "--reason", "AI が確かめられた")["metrics"]["applied"] is True
    assert _run(capsys, "answer", ident, "--option", "期待どおり")["cause"]["kind"] == "precondition"
    assert _run(capsys, "wait", ident)["metrics"]["woke_by"] == "retracted"


@pytest.mark.parametrize(
    "name", ["title", "target", "premise", "problem", "to_decide", "why_you", "cost", "preparation", "steps", "rollback"]
)
def test_必須の欄が欠けるか空なら_欠けた欄を返して出さない(repo: Path, capsys: pytest.CaptureFixture[str], name: str) -> None:
    given = _given()
    empty = {**given, name: [] if isinstance(given[name], list) else {} if isinstance(given[name], dict) else " "}
    for bad in ({k: v for k, v in given.items() if k != name}, empty):
        got = _open(capsys, bad)
        assert (got["status"], got["metrics"]["missing"][0].split("/")[0]) == ("stopped", name)
    assert _run(capsys, "list", "--all")["items"] == []


def test_こうなれば正しいの無い手順があれば_その手順の場所を返して出さない(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    got = _open(capsys, _given(steps=[STEPS[0], {"open": "会話", "do": "送る"}]))
    assert (got["status"], got["metrics"]["missing"]) == ("stopped", ["steps/1/expect"])


@pytest.mark.parametrize(
    "argv",
    [
        ("--option", "期待と違う", "--note", "エラー"),  # 手順の番号が無い
        ("--option", "期待と違う", "--step", "1"),  # 起きたことが無い
        ("--option", "期待と違う", "--step", "3", "--note", "x"),  # 手順に無い番号
        ("--option", "できない"),  # 理由が無い
        ("--option", "できない", "--note", " "),
        ("--option", "期待どおり", "--step", "1"),
        ("--option", "たぶん大丈夫"),
    ],
)
def test_添えるものの無い回答は受けない(repo: Path, capsys: pytest.CaptureFixture[str], argv: tuple[str, ...]) -> None:
    ident = _asked(capsys)
    assert _run(capsys, "answer", ident, *argv)["cause"]["kind"] == "invalid"
    assert _run(capsys, "show", ident)["items"][0]["state"] == "waiting"


def test_できないは後でを選べ_期待どおりはメモを省ける(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    later, done = _asked(capsys), _asked(capsys)
    assert _run(capsys, "answer", later, "--option", "できない", "--later")["items"][0]["answer"]["note"] == "後で"
    assert _run(capsys, "answer", done, "--option", "期待どおり")["items"][0]["answer"]["option"] == "期待どおり"


def test_選択肢の無い文だけの回答も_選択肢の名前なら_その選択肢として受ける(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _asked(capsys)
    answer = _run(capsys, "answer", ident, "--note", "できない\n端末が手元に無い")["items"][0]["answer"]
    assert (answer["option"], answer["note"]) == ("できない", "端末が手元に無い")


@pytest.mark.parametrize("marker", RUNTIME_MARKERS)
def test_AI_の中で動くコマンドからは回答を記録しない(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, marker: str
) -> None:
    ident = _asked(capsys)
    monkeypatch.setenv(marker, "1")
    assert _run(capsys, "answer", ident, "--option", "期待どおり", "--by", "オーナー")["cause"]["kind"] == "refused"
    assert _run(capsys, "show", ident)["items"][0]["state"] == "waiting"


def test_同じ運用の_Issue_の作業のリクエストは_回答を待つ間は_1_件だけ出せる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    first = _open(capsys, _given(operation_steps=[2]))
    ident = first["items"][0]["id"]
    second = _open(capsys, _given(operation_steps=[3]))
    assert (second["status"], ident in second["summary"]) == ("stopped", True)
    other = _given(operation_steps=[1], target={"ref": "#124", "title": "別", "version": "無し"})
    assert _open(capsys, other)["status"] == "ok"
    _run(capsys, "retract", ident, "--reason", "まとめ直す")
    assert _open(capsys, _given(operation_steps=[2, 3]))["status"] == "ok"


def test_後でに添えた文は_後での後ろに残る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    answered = _run(capsys, "answer", _asked(capsys), "--option", "できない", "--later", "--note", "明日する")
    assert answered["items"][0]["answer"]["note"] == "後で: 明日する"


def test_代えた環境が空なら回答を受けない(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _asked(capsys)
    assert _run(capsys, "answer", ident, "--option", "期待どおり", "--substitution", " ")["cause"]["kind"] == "invalid"
    assert _run(capsys, "show", ident)["items"][0]["state"] == "waiting"
