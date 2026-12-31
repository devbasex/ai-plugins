"""`ndf beginner render` と、人との窓口の出口で文を利用者の段階に合わせること（#6700）。"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ask_forms import ASKED, OUTPUT, URL_TARGET

from ndf import contracts
from ndf.adapters import notify as slack
from ndf.contracts import result
from ndf.core import places
from ndf.domains.ask import beginner, beginner_exit, beginner_text, cli, intake, shape, store, window

GRADES = ["grade2", "grade3", "grade4", "grade5", "grade6"]
# 子ども向けの文の見本
SAMPLES = [
    "敵の動きが速すぎて避けられない。もう一度、新しい作品を試すか？",
    "使用許諾を確かめてから、作ったゲームを公開する。",
    "画面の右上に得点を表示し、主人公が跳ぶ高さを少し低くする。",
    "保護者か先生が許すまで、外部の仕組みへ接続しない。",
    "失敗した検査の原因を調べて、設定を元に戻す。",
    "CI の検査が通ったら、PR をマージして、不具合の Issue を閉じる。",
]
_RUBY = re.compile(r"｜[^《]*《([^》]*)》")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    (main / "a.py").write_text("処理\n", encoding="utf-8")
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    for name in ("SLACK_BOT_TOKEN", "SLACK_CHANNEL_ID", "SLACK_USER_MENTION", "NDF_BEGINNER_STAGE"):
        monkeypatch.delenv(name, raising=False)
    return main


def _stage(stage: str) -> None:
    """利用者の段階を設定する（ユーザーのスコープ）。"""
    folder = Path(os.environ["XDG_CONFIG_HOME"]) / "ndf" / "settings"
    folder.mkdir(parents=True, exist_ok=True)
    data = {"version": 1, "features": {"beginner_mode": True}, "beginner": {"stage": stage}}
    (folder / "user.json").write_text(json.dumps(data), encoding="utf-8")


def _given(**changed: Any) -> dict[str, Any]:
    return {
        "source": "ndf-ask:cost",
        "question": "プルリクエストをマージするか",
        "findings": ["プルリクエストの検査は通った"],
        "evidence": [OUTPUT],
        **ASKED,
        "problem": "検査の続きを始められない",
        "options": [{"label": "承認する", "changes": "マージする"}, {"label": "待つ", "changes": "変わらない"}],
        "recommendation": {"option": "承認する", "reason": "検査が通ったため"},
        **changed,
    }


def _last(capsys: pytest.CaptureFixture[str], code: int) -> dict[str, Any]:
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result.errors(got, code) == []
    return got


def _ask(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    return _last(capsys, cli.main(list(argv)))


def _file(given: dict[str, Any]) -> str:
    Path("q.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    return "q.json"


def _records() -> list[dict[str, Any]]:
    path = places.file_path("beginner-fixed", Path.cwd())
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _fix(stage: str, text: str) -> str:
    return beginner_text.Fixer(beginner_text.stage_named(stage)).fix(text)


def test_starter_は言い換えと語を初めて出す所だけに並べ_語を消さない() -> None:
    got = _fix("starter", "プルリクエストをマージする。次のプルリクエストもマージする。")
    assert got == "変更の提案（プルリクエスト）を合流（マージ）する。次のプルリクエストもマージする。"
    assert (
        _fix("starter", "変更の提案（プルリクエスト）を見る。プルリクエストを閉じる。")
        == "変更の提案（プルリクエスト）を見る。プルリクエストを閉じる。"
    )


@pytest.mark.parametrize("stage", GRADES)
def test_キッズモードの学年は専門の語を言い換えで置き換える(stage: str) -> None:
    got = _fix(stage, "プルリクエストをマージした。使用許諾は？マージしない。変更の提案（プルリクエスト）")
    assert got == "へんこうの ていあんをまとめた。つかって いいかは？まとめない。へんこうの ていあん"


def test_familiar_は語を残して初めて出す所に短い説明を添える() -> None:
    assert _fix("familiar", "マージする。マージした。") == "マージ（合流）する。マージした。"


@pytest.mark.parametrize("stage", GRADES)
@pytest.mark.parametrize("text", SAMPLES)
def test_子ども向けの見本に_読みの無い表の外の漢字が残らない(stage: str, text: str) -> None:
    got = _fix(stage, text)
    assert beginner_text.kanji_outside(_RUBY.sub(r"\1", got), stage) == []
    assert _fix(stage, got) == got  # nd-factory がもう一度通しても変わらない


def test_名詞はふりがな_ほかはかなに開き_辞書の読みを先に当てる() -> None:
    assert _fix("grade2", "敵を避ける。") == "｜敵《てき》をさける。"
    for row in contracts.load_json("beginner/plain-words.json")["readings"]:
        assert _fix("grade2", f"新しい{row['word']}見る。") == f"新しい｜{row['word']}《{row['reading']}》見る。"


def test_コードと_URL_とパスと長い語の一部は変えない() -> None:
    text = "`設計` https://a.jp/PR/1 /work/設計/a.md マージン API_KEY PR-1\n```\n承認\n```"
    assert _fix("grade2", text) == text


@pytest.mark.parametrize("word", contracts.load_json("beginner/plain-words.json")["words"], ids=lambda w: w["word"])
def test_辞書のどの語も言い換えを持ち_2_度直しても変わらない(word: dict[str, str]) -> None:
    assert {"beside", "instead"} & set(word)
    for stage in ("grade2", "starter", "familiar"):
        once = _fix(stage, f"{word['word']}を見る")
        assert _fix(stage, once) == once


def test_render_は直した文と数を返し_長い文は数えるだけにする(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    source = tmp_path / "text.txt"
    source.write_text("敵を避けて、" + "あ" * 30 + "。マージする。\n", encoding="utf-8")
    metrics = _last(capsys, beginner.main(["render", "--stage", "grade2", "--file", str(source)]))["metrics"]
    assert metrics["text"] == "｜敵《てき》をさけて、" + "あ" * 30 + "。まとめる。\n"
    assert {k: metrics[k] for k in beginner_text.COUNTS} == {"words": 1, "ruby": 1, "kana": 1, "unreadable": 0, "long_sentences": 1}


def test_問う口は質問を段階に合わせて見せ_元の文と直した数を残す(repo: Path, capsys, monkeypatch) -> None:
    _stage("grade2")
    opened = _ask(capsys, "open", "--language", "ja", "--file", _file(_given()))["items"][0]
    (shown,) = _ask(capsys, "list")["items"]
    assert shown == opened
    assert shown["question"] == "へんこうの ていあんをまとめるか"
    assert shown["blocked"] == "｜検査《けんさ》の｜続き《つづき》をはじめられない"
    assert shown["evidence"][0]["excerpt"].strip().endswith("処理")
    assert [(o["label"], o["shown"]) for o in shown["options"]] == [("承認する", "みとめる"), ("待つ", "まつ")]
    # ndf supervisor が Issue へ写す文は元のまま
    assert store.question_of(places.resolve("ndf-ask", repo), shown["id"])["question"] == "プルリクエストをマージするか"
    (row,) = [r for r in _records() if r["port"] == "ask"]
    assert (row["stage"], row["words"] > 0, row["ruby"] > 0, row["kana"] > 0) == ("grade2", True, True, True)
    # 回答は元の名前で受ける
    assert _ask(capsys, "answer", shown["id"], "--option", "承認する")["items"][0]["answer"]["option"] == "承認する"


def test_forward_は形を直した文を段階に合わせて人へ出す(repo: Path, capsys, monkeypatch) -> None:
    _stage("starter")
    question, _ = shape.with_excerpts(_given(), repo)
    kept = window.put_question(question, repo, repo, intake=intake.entry({"NDF_ASK_SCREEN": "1"}, 7))
    (held,) = _ask(capsys, "list", "--intake")["items"]
    assert held["question"] == "プルリクエストをマージするか"
    got = _ask(capsys, "forward", kept["id"], "--file", _file(_given(question="PR をマージしてよいか")), "--language", "ja")
    assert got["items"][0]["question"] == "変更の提案（PR） を合流（マージ）してよいか"
    assert [r["port"] for r in _records()] == ["ask", "forward"]


def test_検証リクエストの手順も段階に合わせて見せる(repo: Path, capsys, monkeypatch) -> None:
    _stage("grade2")
    step = {"open": "設定", "do": "`設定` を選ぶ", "expect": "表示が変わる"}
    request = {
        "kind": "verification", "premise": "新しい画面の話", "title": "表示を確かめる", "target": {"ref": "#7", "title": "表示", "version": "1.0"}, "problem": "まだ確かめていない", "to_decide": "公開する",
        "why_you": "本人だけができる", "cost": "無し", "preparation": "無し", "steps": [step], "rollback": "不要", "condition": "human: 表示を確かめる",
    }  # fmt: skip
    ident = _ask(capsys, "open", "--language", "ja", "--file", _file(request))["items"][0]["id"]
    shown = _ask(capsys, "show", ident)["items"][0]["request"]
    assert shown["steps"] == [{"open": "｜設定《せってい》", "do": "`設定` をえらぶ", "expect": "｜表示《ひょうじ》がかわる"}]
    assert shown["condition"] == "human: 表示を確かめる"


def test_端末ではふりがなを括弧で書き_承認ゲートも直す(repo: Path, monkeypatch) -> None:
    _stage("grade2")
    asked = window.of({**os.environ, "NDF_ASK_SCREEN": ""}, repo).ask(_given(evidence=[]))
    row = asked.metrics["ask_user_question"]["questions"][0]
    assert (row["question"].splitlines()[-1], row["options"][0]["label"]) == ("へんこうの ていあんをまとめるか", "みとめる（推奨）")
    assert "検査（けんさ）" in asked.item["problem"]
    approval = {"what": "本番へのマージ", "pulls": ["https://github.com/o/r/pull/70"], "head": "a" * 40}
    gate = window.of({**os.environ, "NDF_ASK_SCREEN": ""}, repo).ask(window.Gate(12, approval, "ndf run 12"))
    options = gate.metrics["ask_user_question"]["questions"][0]["options"]
    assert options[0] == {"label": "みとめる", "description": "ndf run 12 --approve でつづける"}
    line = window.of(os.environ, repo).ask(window.Gate(12, approval, "ndf run 12")).metrics["approval_line"]
    assert f"ndf supervisor --approve 12 --head {'a' * 40}" in line and "マージ" not in line
    assert [r["port"] for r in _records()] == ["ask", "ask", "ask"]


def _notify(repo: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    (repo / ".env").write_text("SLACK_BOT_TOKEN=t\nSLACK_CHANNEL_ID=C1\n", encoding="utf-8")
    sent: list[str] = []
    monkeypatch.setattr(slack, "slack_call", lambda method, payload, settings, timeout: sent.append(payload["text"]))
    assert window.of(os.environ, repo).notify("failure", "検査の PR をマージした") is True
    return sent[0]


def test_知らせる口は_Slack_の書き方で直し_直した数を残す(repo: Path, monkeypatch) -> None:
    _stage("grade2")
    text = _notify(repo, monkeypatch)
    assert "検査（けんさ）の へんこうの ていあん をまとめた" in text and str(repo) in text
    assert [(r["port"], r["words"]) for r in _records()] == [("notify", 2)]


def test_段階が無ければ質問も知らせも変えず_何も記録しない(repo: Path, capsys, monkeypatch) -> None:
    opened = _ask(capsys, "open", "--language", "ja", "--file", _file(_given()))["items"][0]
    assert {k: opened[k] for k in ("question", "problem", "options", "recommendation")} == {
        k: _given()[k] for k in ("question", "problem", "options", "recommendation")
    }
    assert opened["findings"][6:8] == [f"依頼の ID: {opened['short_id']}", *_given()["findings"]]
    assert _notify(repo, monkeypatch).endswith(f": 検査の PR をマージした\n{repo}")
    assert _records() == []


# 質問の形が「選ぶだけ」の段階の、質問の形（#6701）
CHOOSE_ONE = [row["stage"] for row in contracts.load_json("beginner/stages.json")["stages"] if row["question"] == "choose_one"]
STEP = {"open": "設定", "do": "選ぶ", "expect": "変わる"}


def _many(*labels: str) -> dict[str, Any]:
    options = [{"label": label, "changes": f"{label}にする", "compare": {"費用": f"{label}円"}} for label in labels]
    return _given(options=options, recommendation={"option": labels[-1], "reason": "安い"})


def _request(steps: int = 1) -> dict[str, Any]:
    return {
        "kind": "verification", "premise": "新しい画面の話", "title": "表示を確かめる", "target": {"ref": "#7", "title": "表示", "version": "1.0"}, "problem": "まだ確かめていない", "to_decide": "確かめる",
        "why_you": "本人だけができる", "cost": "無し", "preparation": "無し", "steps": [STEP] * steps, "rollback": "不要",
    }  # fmt: skip


@pytest.fixture
def human(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """人が回答する（AI のランタイムの外）。Issue は変えない。"""
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setattr(cli.reflect, "reflect_answer", lambda folder, question: (question, ""))
    return repo


@pytest.mark.parametrize("stage", CHOOSE_ONE)
def test_選ぶだけの段階では_選択肢が_4_つの質問を断り_減らして人へ出せる(repo: Path, capsys, stage: str) -> None:
    _stage(stage)
    refused = _last(capsys, cli.main(["open", "--language", "ja", "--file", _file(_many("甲", "乙", "丙", "丁"))]))
    assert (refused["status"], [i["name"] for i in refused["items"]]) == ("stopped", ["options"])
    assert _ask(capsys, "list")["items"] == []
    held = window.put_question(
        shape.with_excerpts(_many("甲", "乙", "丙", "丁"), repo)[0], repo, repo, intake=intake.entry({"NDF_ASK_SCREEN": "1"}, 7)
    )
    forward = ("forward", held["id"], "--language", "ja", "--file")
    assert _last(capsys, cli.main([*forward, _file(_many("甲", "乙", "丙", "丁"))]))["status"] == "stopped"
    assert _last(capsys, cli.main([*forward, _file(_many("甲", "戊"))]))["status"] == "stopped"  # 無い名前は足せない
    assert [o["label"] for o in _ask(capsys, *forward, _file(_many("甲", "丁")))["items"][0]["options"]] == ["甲", "丁"]


def test_形を直さずに出る質問は_推奨を先頭にして残りをそのほかにまとめ_回答は元の名前で残す(repo: Path, capsys) -> None:
    _stage("starter")
    kept = window.put_question(shape.with_excerpts(_many("甲", "乙", "丙", "丁"), repo)[0], repo, repo)
    (shown,) = _ask(capsys, "list")["items"]
    assert [o["label"] for o in shown["options"]] == ["丁", "甲", "そのほか"]
    assert (shown["options"][2]["changes"], shown["options"][2]["compare"]) == ("乙: 乙にする／丙: 丙にする", {"費用": "乙円／丙円"})
    answer = _ask(capsys, "answer", kept["id"], "--option", "そのほか")["items"][0]["answer"]
    assert (answer["option"], answer["note"]) == (None, "そのほか（乙・丙 のどれか）")


def test_元の選択肢にそのほかがあっても_名前が重ならない(repo: Path, capsys) -> None:
    _stage("starter")
    kept = window.put_question(shape.with_excerpts(_many("甲", "乙", "丙", "そのほか"), repo)[0], repo, repo)
    assert [o["label"] for o in _ask(capsys, "show", kept["id"])["items"][0]["options"]] == ["甲", "乙", "そのほか"]
    assert _ask(capsys, "answer", kept["id"], "--option", "そのほか")["items"][0]["answer"]["option"] == "そのほか"


@pytest.mark.parametrize("stage", CHOOSE_ONE)
def test_選ぶだけの段階では_一番古い質問を_1_つだけ出し_回答すると次が出る(repo: Path, capsys, monkeypatch, stage: str) -> None:
    _stage(stage)
    told: list[str] = []
    monkeypatch.setattr(window.Window, "notify", lambda self, kind, text: told.append(text))
    first, second = (_ask(capsys, "open", "--language", "ja", "--file", _file(_given()))["items"][0]["id"] for _ in range(2))
    for listed in (_ask(capsys, "list"), _ask(capsys, "list", "--all")):
        assert ([q["id"] for q in listed["items"]], listed["metrics"]["held"], len(told)) == ([first], 1, 1)
    _ask(capsys, "answer", first, "--option", "待つ")
    listed = _ask(capsys, "list")
    assert ([q["id"] for q in listed["items"]], listed["metrics"]["held"]) == ([second], 0)


@pytest.mark.parametrize(("steps", "step"), [(1, 1), (2, None)])
def test_検証リクエストの理由は_文でなく次の質問で選ぶ(human: Path, capsys, steps: int, step: int | None) -> None:
    _stage("starter")
    opened = _ask(capsys, "open", "--language", "ja", "--file", _file(_request(steps)))
    ident = opened["items"][0]["id"]
    assert "--note" not in opened["summary"] + _ask(capsys, "show", ident)["summary"]
    assert all("添える" not in o["changes"] for o in opened["items"][0]["options"])
    for option in ("できない", "期待と違う"):  # 選び直すと、理由の質問は入れ替わる
        _ask(capsys, "answer", ident, "--option", option)
    (reason,) = _ask(capsys, "list")["items"]
    assert reason["source"] == "ndf-ask:reason" and 2 <= len(reason["options"]) <= 3
    assert _last(capsys, cli.main(["answer", reason["id"], "--note", "赤い"]))["status"] == "stopped"
    _ask(capsys, "answer", reason["id"], "--option", "見た目")
    answer = _ask(capsys, "show", ident)["items"][0]["answer"]
    assert (answer["option"], answer["note"], answer["step"]) == ("期待と違う", "見た目", step)
    assert _ask(capsys, "list")["items"] == []


def test_検証リクエストが先に終われば_理由の質問も残らない(human: Path, capsys) -> None:
    _stage("starter")
    ident = _ask(capsys, "open", "--language", "ja", "--file", _file(_request()))["items"][0]["id"]
    _ask(capsys, "answer", ident, "--option", "できない")
    _ask(capsys, "answer", ident, "--option", "期待どおり")
    assert _ask(capsys, "list")["items"] == []


@pytest.mark.parametrize("stage", ["familiar", None])
def test_familiar_と段階の無い利用者では_質問の形は今のまま(human: Path, capsys, stage: str | None) -> None:
    if stage is not None:
        _stage(stage)
    many = _ask(capsys, "open", "--language", "ja", "--file", _file(_many("甲", "乙", "丙", "丁")))["items"][0]
    request = _ask(capsys, "open", "--language", "ja", "--file", _file(_request()))["items"][0]
    listed = _ask(capsys, "list")
    assert ([q["id"] for q in listed["items"]], "held" in listed["metrics"]) == ([many["id"], request["id"]], False)
    assert [o["label"] for o in listed["items"][0]["options"]] == ["甲", "乙", "丙", "丁"]
    assert "起きたことを添える" in request["options"][1]["changes"]
    assert _last(capsys, cli.main(["answer", request["id"], "--option", "できない"]))["status"] == "stopped"


def test_書き方の指示が守られた度合いを_字数あたりの直した数で比べられる(repo: Path) -> None:
    _stage("starter")
    for text in ("PR をマージする", "変更の提案（PR）を合流（マージ）する"):  # 指示を守らない文と、守った文
        out = beginner_exit.Exit("forward", repo, os.environ, ruby=True)
        out.text(text)
        out.record()
    assert [(r["length"], r["words"]) for r in _records()] == [(9, 2), (19, 0)]


def test_足した見出しも段階に合わせ_書いた人の文は_2_度直さない(repo: Path, capsys, monkeypatch) -> None:
    _stage("grade2")
    opened = _ask(
        capsys,
        "open",
        "--language",
        "ja",
        "--file",
        _file(_given(asks_for="choice", premise="敵を避ける話", target={**URL_TARGET, "title": "てき"})),
    )["items"][0]
    head = opened["findings"][:7]
    # 対象（5 行目）の題と URL は直さない
    assert beginner_text.kanji_outside(_RUBY.sub(r"\1", "".join((*head[:4], *head[5:]))), "grade2") == []
    assert "｜敵《てき》をさける" in head[0] and head[6].endswith(opened["short_id"])
