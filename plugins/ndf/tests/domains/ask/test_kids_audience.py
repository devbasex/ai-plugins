"""子どものセッション（設定 `kids.stage`）の質問と承認の宛て先（#7510）: 作品の中で戻せることだけを子どもに出し、ほかは見守る人を待つ。"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from ask_forms import ASKED, OUTPUT

from ndf import contracts
from ndf.contracts import limits, result
from ndf.domains.ask import cli, files, intake, shape, window

APPROVALS = ["redline:C3", "redline:C4", "redline:C5", "redline:P2", "irreversible", "cost", "legal", "human-action", "unknown"]
REQUEST = {
    "kind": "verification",
    "premise": "新しい画面の話",
    "title": "ログインできること",
    "target": {"ref": "#123", "title": "ログインを足す", "version": "0.14.0"},
    "problem": "まだ誰も確かめていない",
    "to_decide": "済むと #123 を閉じられる",
    "why_you": "あなたのアカウントが必要",
    "cost": "約 5 分",
    "preparation": "無し",
    "steps": [{"open": "設定", "do": "保存する", "expect": "1 行増える"}],
    "rollback": "行を消す",
}
LEARN = {
    "source": "ndf-ask:learn",
    "issue": 7,
    "aspect": "exceptions",
    "phase": "pr",
    "question": "つながらないと、画面はどうなる？",
    "options": [
        {"label": "止まる", "changes": "白いままになる", "reason": "動きを書いていないため"},
        {"label": "前の天気が出る", "changes": "古い天気が残る", "reason": "前の結果を取っておくため"},
    ],
}


@pytest.fixture
def child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """フロントのある、子どものセッション。"""
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    (main / "a.py").write_text("処理\n", encoding="utf-8")
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("NDF_KIDS_STAGE", "g3")
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    for name in ("SLACK_BOT_TOKEN", "CLAUDECODE"):
        monkeypatch.delenv(name, raising=False)
    return main


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    code = cli.main(list(argv))
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result.errors(got, code) == []
    return got


def _ago(seconds: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()


def _question(name: str) -> dict[str, Any]:
    return {
        "source": f"ndf-ask:{name}",
        "question": "進めてよいか",
        "findings": ["調べた"],
        "evidence": [OUTPUT],
        **ASKED,
        "options": [{"label": "進める", "changes": "変わる"}, {"label": "やめる", "changes": "変わらない"}],
        "recommendation": {"option": "やめる", "reason": "急がないため"},
    }


def _open(capsys: pytest.CaptureFixture[str], name: str) -> dict[str, Any]:
    return _open_json(capsys, _question(name))


def _open_json(capsys: pytest.CaptureFixture[str], given: dict[str, Any]) -> dict[str, Any]:
    Path("q.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    return _run(capsys, "open", "--language", "ja", "--file", "q.json")


def _listed(capsys: pytest.CaptureFixture[str], *more: str) -> list[str]:
    return [q["id"] for q in _run(capsys, "list", *more)["items"]]


@pytest.mark.parametrize("screen", [True, False], ids=["フロント", "端末"])
@pytest.mark.parametrize("name", APPROVALS)
def test_承認と知らない区分は_子どもに出ず見守る人宛てに残る(
    child: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, name: str, screen: bool
) -> None:
    if not screen:
        monkeypatch.delenv("NDF_ASK_SCREEN")
    got = _open(capsys, name)
    (question,) = got["items"]
    assert question["audience"] == "guardian" and "ask_user_question" not in got["metrics"]
    assert contracts.schema_errors(question, shape.SCHEMA) == []
    hidden = _run(capsys, "list")
    assert hidden["items"] == [] and hidden["metrics"]["guardian"] == 1
    assert _listed(capsys, "--all") == []
    assert _listed(capsys, "--guardian") == [question["id"]]


def test_見守る人の回答だけを受け_それまで待ちのままにする(
    child: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    ident = _open(capsys, "redline:C4")["items"][0]["id"]
    answer = ("answer", ident, "--option", "進める")
    assert _run(capsys, *answer)["cause"]["kind"] == "refused"
    monkeypatch.setenv("CLAUDECODE", "1")
    assert _run(capsys, *answer, "--guardian")["cause"]["kind"] == "refused"  # AI が見守る人を名乗っても受けない
    monkeypatch.delenv("CLAUDECODE")
    assert _run(capsys, "show", ident)["items"][0]["state"] == "waiting"
    assert _run(capsys, *answer, "--guardian")["items"][0]["state"] == "answered"


@pytest.mark.parametrize("late", [False, True], ids=["受け付けの中", "ask.intakeの秒を過ぎた後"])
def test_受け付けにある見守る人宛ての質問には_オーガナイザーが回答できず_人へ出すか取り下げるだけ(
    child: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, late: bool
) -> None:
    given = _question("cost")
    if late:
        monkeypatch.setattr(files, "now", lambda: _ago(limits.seconds(intake.LIMIT) + 1))
    excerpted, bad = shape.with_excerpts(given, child)
    assert not bad
    kept = window.put_question(excerpted, child, child, intake=intake.entry({"NDF_ASK_SCREEN": "1"}, 7))
    monkeypatch.setenv("CLAUDECODE", "1")
    ident = kept["id"]
    listed = _run(capsys, "list", "--intake")
    assert [q["id"] for q in listed["items"]] == [ident]
    assert "ndf ask answer" not in listed["summary"] and "ndf ask forward" in listed["summary"]
    for more in ([], ["--guardian"]):
        assert _run(capsys, "answer", ident, "--option", "進める", *more)["cause"]["kind"] == "refused"
    assert _run(capsys, "show", ident)["items"][0]["state"] == "waiting"
    Path("q.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    assert _run(capsys, "forward", ident, "--file", "q.json", "--language", "ja")["metrics"]["applied"]
    assert _run(capsys, "answer", ident, "--option", "進める")["cause"]["kind"] == "refused"
    monkeypatch.delenv("CLAUDECODE")
    assert _listed(capsys) == [] and _listed(capsys, "--guardian") == [ident]
    assert _run(capsys, "answer", ident, "--option", "進める", "--guardian")["items"][0]["state"] == "answered"


def test_作品の中で戻せることは子どもに出て_子どもが回答できる(child: Path, capsys: pytest.CaptureFixture[str]) -> None:
    waiting = _open(capsys, "redline:C4")["items"][0]["id"]
    (question,) = _open(capsys, "own-work")["items"]
    assert question["audience"] == "child"
    assert _listed(capsys) == [question["id"]] and _listed(capsys, "--guardian") == [waiting]
    assert _run(capsys, "answer", question["id"], "--option", "進める")["items"][0]["state"] == "answered"


def test_検証リクエストも見守る人宛てで_回答の仕方に見守る人のフラグを書く(child: Path, capsys: pytest.CaptureFixture[str]) -> None:
    got = _open_json(capsys, REQUEST)
    assert got["items"][0]["audience"] == "guardian" and "--guardian" in got["summary"]
    assert contracts.schema_errors(got["items"][0], shape.SCHEMA) == []


def test_理由を選ぶ質問は_元の検証リクエストの宛て先を継ぐ(
    child: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NDF_BEGINNER_STAGE", "grade3")
    monkeypatch.setenv("NDF_FEATURE_BEGINNER_MODE", "1")
    ident = _open_json(capsys, REQUEST)["items"][0]["id"]
    reason = _run(capsys, "answer", ident, "--option", "できない", "--guardian")["items"][0]
    assert reason["audience"] == "guardian"


@pytest.mark.parametrize("screen", [{"NDF_ASK_SCREEN": "1"}, {}], ids=["フロント", "端末"])
def test_マージの承認は子どもへ_リリースの承認は見守る人へ問う(child: Path, screen: dict[str, str]) -> None:
    env = {"NDF_KIDS_STAGE": "g3", **screen}
    approval = {"what": "本番ブランチへのマージ", "head": "0123456789abcdef", "pr": "https://github.com/o/r/pull/7"}
    own = window.of(env, child).ask(window.Gate(7, approval, "ndf run 7")).metrics
    assert own["audience"] == "child" and "--guardian" not in str(own)
    if not screen:
        assert own["ask_user_question"]["metadata"]["source"] == "ndf-ask:own-work"
    release = window.of(env, child).ask(window.Gate(window.RELEASE, approval, "ndf run --release patch")).metrics
    assert release["audience"] == "guardian" and "ask_user_question" not in release
    assert "--approve release --head 0123456789abcdef --guardian" in release["approval_line"]


def test_子どものセッションでなければ_宛て先は付かず今までどおり(
    child: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NDF_KIDS_STAGE")
    (question,) = _open(capsys, "redline:C4")["items"]
    assert "audience" not in question and _listed(capsys) == [question["id"]]
    assert _run(capsys, "answer", question["id"], "--option", "進める")["items"][0]["state"] == "answered"


# NOTE: 現状固定（#7543）。期待値は、`ndf ask list` の組み立てを分ける前の出力
def test_質問の一覧は_種類ごとに今の要約と件数を返す(child: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def said(*more: str) -> tuple[list[str], str, dict[str, Any]]:
        got = _run(capsys, "list", *more)
        return [q["id"] for q in got["items"]], got["summary"], {k: v for k, v in got["metrics"].items() if k != "ask_version"}

    assert said() == ([], "回答を待つ質問 0 件", {})
    first, second = (_open(capsys, "own-work")["items"][0]["id"] for _ in range(2))
    guarded = _open(capsys, "redline:C4")["items"][0]["id"]
    excerpted, _ = shape.with_excerpts(_question("own-work"), child)
    held = window.put_question(excerpted, child, child, intake=intake.entry({"NDF_ASK_SCREEN": "1"}, 7))["id"]
    assert said() == ([first, second], "回答を待つ質問 2 件", {"guardian": 1})
    assert said("--guardian") == ([guarded], "見守る人の回答を待つ質問 1 件", {})
    how = (
        f"自分で回答する（`ndf ask answer {held} --option <名前>`）／形を直して人へ出す（`ndf ask forward {held} --file <JSON> --language <言語>`）"
        f"／取り下げる（`ndf ask retract {held} --reason <理由>`）"
    )
    assert said("--intake") == ([held], f"受け付けで捌くのを待つ質問 1 件。{held}: {how}", {})
    _run(capsys, "answer", first, "--option", "進める")
    assert said("--all") == ([first, second, held], "回答を待つ質問 2 件", {"guardian": 1})
    folder = child.parent / "config" / "ndf" / "settings"
    folder.mkdir(parents=True)
    starter = {"version": 1, "features": {"beginner_mode": True}, "beginner": {"stage": "starter"}}
    (folder / "user.json").write_text(json.dumps(starter), encoding="utf-8")
    assert said() == ([second], "回答を待つ質問 1 件。一番古い 1 件だけを出し、残りは回答の後に出す", {"held": 0, "guardian": 1})
    learnt = _open_json(capsys, LEARN)["items"][0]["id"]
    assert said("--kind", "learn") == ([learnt], "学ぶ問い 1 件（回答は任意）", {})
    assert said("--intake", "--kind", "learn") == ([], "受け付けで捌くのを待つ質問 0 件。", {})
    assert said() == ([second], "回答を待つ質問 1 件。一番古い 1 件だけを出し、残りは回答の後に出す", {"held": 0, "guardian": 1})
