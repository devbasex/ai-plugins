"""ゲームの工程の定義 `game` と、遊んで確かめる工程（#6702）。設計は docs/ndf/detail/beginner-mode.md の「ゲームの開発の流れ」。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf import contracts
from ndf.core import places
from ndf.domains.ask import beginner, beginner_exit, files, shape, store
from ndf.domains.ask import cli as ask_cli
from ndf.domains.run import flow, leftover, steps
from ndf.domains.run.outside import Failed
from ndf.domains.worktree.testenv import Entry

from .test_run import Fake, _with_phase, run_with_mode

STAGES = contracts.load_json("beginner/stages.json")["stages"]
URL = "http://localhost:20001"
GAME = flow.load("game")
PLAY = next(s for s in GAME["steps"] if s["id"] == "play")
OK, DIFFERENT, BROKEN = (o["label"] for o in PLAY["ask"]["options"])


class Playing(Fake):
    """ローカル検証環境を起動した形にし、`## 進行` の行を本文に足す外。`broken` は画面の読み込みが落ちる残りの回数。"""

    broken = 0

    def open_preview(self, worktree: Path, kind: str) -> Entry:
        self.calls.append(f"preview {kind}")
        return Entry(URL, "open-page", {"BASE_URL": URL})

    def command(self, command: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Optional[str]:
        if command != "open-page":
            return super().command(command, worktree, seconds, env)
        assert env is not None and env["BASE_URL"] == URL
        self.calls.append("open")
        self.broken -= 1
        return "ReferenceError: neko is not defined" if self.broken >= 0 else None

    def add_progress(self, number: int, line: str) -> None:
        body = self.issue_text["body"]
        head = "" if leftover.PROGRESS_SECTION in body else f"\n\n{leftover.PROGRESS_SECTION}\n\n"
        self.issue_text = {**self.issue_text, "body": f"{body}{head}{line}\n"}


@pytest.fixture
def at_stage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """利用者の段階とビギナーモードのフラグを、ユーザーのスコープの設定に書く。"""
    monkeypatch.delenv("CLAUDECODE", raising=False)

    def put(stage: Optional[str], flag: bool = True) -> None:
        folder = tmp_path / "config" / "ndf" / "settings"
        folder.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = {"version": 1, "features": {"beginner_mode": flag}}
        if stage is not None:
            data["beginner"] = {"stage": stage}
        (folder / "user.json").write_text(json.dumps(data), encoding="utf-8")

    return put


def _asked(repo: Path) -> dict[str, Any]:
    """回答を待つ、ただ 1 つの質問。"""
    (question,) = store.questions(places.resolve("ndf-ask", repo), False)
    return question


def _answer(repo: Path, option: str) -> None:
    store.settle(places.resolve("ndf-ask", repo), _asked(repo)["id"], files.ANSWERED, {"option": option, "note": None, "by": "人"})


def _start(repo: Path, at_stage: Any) -> tuple[Playing, dict[str, Any]]:
    at_stage("grade3")
    outside = Playing(repo)
    return outside, run_with_mode(repo, outside)


@pytest.mark.parametrize("row", [*STAGES, {"stage": None, "workflow": None}], ids=lambda r: str(r["stage"]))
def test_game_を強いるのは_段階の行の_workflow_が_game_のときだけ(repo: Path, at_stage: Any, row: dict[str, Any]) -> None:
    at_stage(row["stage"])
    outside = Playing(repo)
    data = run_with_mode(repo, outside)
    assert (data["mode"], "mode" in outside.calls) == (("standard", True) if row["workflow"] is None else (row["workflow"], False))


def test_フラグが_Off_なら_段階があってもモードを選ぶ(repo: Path, at_stage: Any) -> None:
    at_stage("grade3", flag=False)
    outside = Playing(repo)
    assert run_with_mode(repo, outside)["mode"] == "standard" and outside.calls[0] == "mode"


def test_AI_が選ぶモードに_game_は無い() -> None:
    assert "game" not in contracts.load_json("workflow/run/mode.schema.json")["properties"]["mode"]["enum"]


def test_定義の順に進み_思ったとおりなら_PR_を出してマージする(repo: Path, at_stage: Any) -> None:
    _with_phase(repo, "initial")
    outside, data = _start(repo, at_stage)
    assert (data["status"], data["step"], data.get("pr")) == ("waiting", "play", None)
    assert outside.calls == ["ask", "check", "preview play", "open"]  # 回答の前に PR を出さない
    _answer(repo, OK)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["pr"]) == ("done", 70)
    assert outside.calls[4:] == ["pr", "merge", "close"]
    passed = list(dict.fromkeys(t["step"] for t in data["times"]))
    assert passed == ["mode", *(s["id"] for s in GAME["steps"])]
    assert f"遊んで確かめた: {OK}" in outside.issue_text["body"]


def test_承認が必要なリポジトリでは_遊んだ後も承認を待ってからマージする(repo: Path, at_stage: Any) -> None:
    outside, _ = _start(repo, at_stage)
    _answer(repo, OK)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge") and "merge" not in outside.calls


def test_遊ぶ所の_URL_を_kind_が_preview_のリンクで人へ渡す(repo: Path, at_stage: Any) -> None:
    _, data = _start(repo, at_stage)
    question = _asked(repo)
    assert [(link["kind"], link["url"]) for link in question["links"]] == [("preview", URL)]
    shown = beginner_exit.shown_question(question)  # 段階に合わせて直した、人が見る形
    assert shown["links"][0]["url"] == URL
    assert contracts.schema_errors(shown, shape.SCHEMA) == []
    assert data["approval"]["playtest"]["question"] == question["id"]


def test_題を読めたら_質問の対象と根拠に題を書く(repo: Path, at_stage: Any) -> None:
    _start(repo, at_stage)
    question = _asked(repo)
    assert (question["target"]["title"], question["evidence"][0]["excerpt"]) == ("#7『直す』", "直す")


def test_題を読めなくても_読めなかったと書いた質問を出して回答を待つ(repo: Path, at_stage: Any) -> None:
    class Unreadable(Playing):
        def issue(self, number: int) -> dict:
            if "open" in self.calls:  # 遊ぶ所を開いた後から、GitHub を読めない
                raise Failed("GitHub から Issue を読めない")
            return super().issue(number)

    at_stage("grade3")
    data = run_with_mode(repo, Unreadable(repo))
    question = _asked(repo)
    assert (data["status"], data["step"]) == ("waiting", "play")
    assert data["approval"]["playtest"]["question"] == question["id"]
    assert (question["target"]["title"], question["evidence"][0]["excerpt"]) == ("#7（題を読めなかった）", "（題を読めなかった）")


def test_回答の前にもう一度流しても_質問を増やさず待ち続ける(repo: Path, at_stage: Any) -> None:
    outside, _ = _start(repo, at_stage)
    before, calls = _asked(repo)["id"], list(outside.calls)
    assert run_with_mode(repo, outside)["status"] == "waiting"
    assert (_asked(repo)["id"], outside.calls) == (before, calls)


@pytest.mark.parametrize("result", [DIFFERENT, BROKEN])
def test_思ったとおりでなければ_違う所を続けて質問し_回答を材料に作る工程へ戻る(repo: Path, at_stage: Any, result: str) -> None:
    outside, _ = _start(repo, at_stage)
    _answer(repo, result)
    assert run_with_mode(repo, outside)["status"] == "waiting"
    assert _asked(repo)["question"] == PLAY["where"]["question"]
    _answer(repo, "うごきや 音")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["plays"]) == ("waiting", "play", 1)
    assert len(outside.prompts) == 2 and result in outside.prompts[-1] and "「うごきや 音」" in outside.prompts[-1]
    assert _asked(repo)["question"] == PLAY["ask"]["question"]  # 作り直した物を、もう一度遊んで確かめる
    assert "pr" not in outside.calls


def test_作り直しは_3_回までで_超えたら止まってオーガナイザーへ上げる(repo: Path, at_stage: Any) -> None:
    outside, _ = _start(repo, at_stage)
    data: dict[str, Any] = {}
    for _turn in range(4):
        for option in (DIFFERENT, "うごきや 音"):
            _answer(repo, option)
            data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "play")
    assert "オーガナイザー" in data["reason"] and "3 回" in data["reason"]
    assert len(outside.prompts) == 1 + 3  # 初めの 1 回と、作り直しの 3 回
    assert "pr" not in outside.calls
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    flow.redo_build(job, "ねこを 1 ぴきにする")  # 案内した `--reject`: オーガナイザーが理由を持って作り直す
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["plays"]) == ("waiting", "play", 0) and "ねこを 1 ぴきにする" in outside.prompts[-1]


def test_画面の読み込みが落ちたら_AI_が直してから遊んでもらう(repo: Path, at_stage: Any) -> None:
    at_stage("grade3")
    outside = Playing(repo)
    outside.broken = 1
    data = run_with_mode(repo, outside)
    assert (data["status"], data["repairs"]) == ("waiting", 1)
    assert "ReferenceError" in outside.prompts[-1]


def test_ローカル検証環境の設定が無ければ_理由を出して止まる(repo: Path) -> None:
    with pytest.raises(Failed, match="worktree.testenv"):
        Fake(repo).open_preview(repo, "play")


def test_遊んだ後に衝突を解いても_中身が同じならもう一度は質問しない(repo: Path, at_stage: Any) -> None:
    outside, _ = _start(repo, at_stage)
    _answer(repo, OK)
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    steps.ACTIONS["play"](job, PLAY, None)
    assert job.data["times"][-1].get("skipped") is None
    steps.ACTIONS["play"](job, PLAY, None)
    assert job.data["times"][-1]["skipped"] and store.questions(places.resolve("ndf-ask", repo), False) == []


def test_回答は人だけが_選択肢の名前で記録する(
    repo: Path, at_stage: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _start(repo, at_stage)
    ident = _asked(repo)["id"]
    monkeypatch.chdir(repo)
    monkeypatch.setenv("CLAUDECODE", "1")
    assert ask_cli.main(["answer", ident, "--option", OK]) != 0
    monkeypatch.delenv("CLAUDECODE")
    assert ask_cli.main(["answer", ident, "--note", "たのしい"]) != 0
    assert _asked(repo)["id"] == ident
    assert ask_cli.main(["answer", ident, "--option", OK]) == 0
    assert store.questions(places.resolve("ndf-ask", repo), False) == []


def test_質問の文は_一番下の段階の漢字だけで書く() -> None:
    texts = [json.dumps(PLAY[form], ensure_ascii=False) for form in ("ask", "where")]
    assert [found for text in texts for found in beginner.kanji_outside(text, STAGES[0]["stage"])] == []


def test_ビギナーモードの設定だけなら_キッズモードの決まりを足さず_作った物も見ない(repo: Path, at_stage: Any) -> None:
    outside, data = _start(repo, at_stage)  # 例題の進み具合のファイルを書かずに、遊ぶ所まで進む
    assert (data["status"], data["step"], data["repairs"]) == ("waiting", "play", 0)
    rules = next(s for s in GAME["steps"] if s["id"] == "build")["rules"]
    assert f"- {rules}\n- " in outside.prompts[0]
    assert not any(word in outside.prompts[0] for word in ("例題", "p5.js", "Phaser", "examples.json"))
