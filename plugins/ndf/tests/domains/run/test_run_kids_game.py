"""キッズモードの工程 `game`（#7511）: 段ごとの例題の順・選べるライブラリ・外から読まない決まり。設計は docs/ndf/detail/beginner-mode.md の「基盤と例題の順」。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf import contracts
from ndf.core import settings
from ndf.domains.run.kids_game import LOADS_OUTSIDE

from .conftest import git
from .test_run import run_with_mode
from .test_run_game import Playing

DATA = contracts.load_json("kids/game.json")
YOUNG = ["ボールをタップで動かす", "星をタップして点を数える", "時間で終わり、点を出す"]
MIDDLE = ["矢印とスワイプでキャラクターを動かす", "落ちてくる物を避けて点を数える", "敵とステージを 2 つ足す"]
JUNIOR = ["跳ぶ・落ちる動きを作る", "当たり判定と残りの数", "ステージを表で作り、終わりに点と残りの数を出す"]
# 段 → 設計（nd-factory の「例題」の表）の 3 つの例題
ORDER = {"g2": YOUNG, "g3": YOUNG, "g4": MIDDLE, "g5": MIDDLE, "g6": MIDDLE, "junior_first": JUNIOR, "junior_familiar": JUNIOR}
PAGE = '<script src="lib/p5.min.js"></script><script src="game.js"></script>'


class Making(Playing):
    """AI の代わりに、回ごとに決めたファイルを作業場所へ書く。尽きたら、最後のものを書いたままにする。"""

    def __init__(self, main: Path, *rounds: dict[str, str]):
        super().__init__(main)
        self.rounds = list(rounds)

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Any:
        for name, text in (self.rounds.pop(0) if self.rounds else {}).items():
            (worktree / name).parent.mkdir(parents=True, exist_ok=True)
            (worktree / name).write_text(text, encoding="utf-8")
        return super().ask(prompt, worktree, step, env)


def _ids(stage: str) -> list[str]:
    return [e["id"] for e in DATA["sample_games"][DATA["stages"][stage]["games"]]]


def _made(done: list[str], **files: str) -> dict[str, str]:
    return {"examples.json": json.dumps(done), "index.html": PAGE, **files}


def _publish(repo: Path, done: list[str]) -> None:
    """例題 `done` までできた作品を、マージ先に置く。"""
    (repo / "examples.json").write_text(json.dumps(done), encoding="utf-8")
    git(repo, "add", "examples.json")
    git(repo, "commit", "-qm", "例題")
    git(repo, "push", "-q", "origin", "HEAD:main")


@pytest.fixture
def at_kids(monkeypatch: pytest.MonkeyPatch):
    return lambda stage: monkeypatch.setenv("NDF_KIDS_STAGE", stage)


def test_どの段にも_3_つの例題と基盤がある() -> None:
    assert list(DATA["stages"]) == settings.definition("kids.stage").schema["enum"] == list(ORDER)
    ids = [e["id"] for examples in DATA["sample_games"].values() for e in examples]
    assert len(ids) == len(set(ids)) == 9
    assert {row["libraries"][0] for row in DATA["stages"].values()} == {"p5"}


def test_ライブラリのバージョンを固定しない() -> None:
    assert {name: library["package"] for name, library in DATA["libraries"].items()} == {"p5": "p5", "phaser": "phaser"}


@pytest.mark.parametrize("done", [0, 1, 2])
@pytest.mark.parametrize("stage", ORDER)
def test_段ごとに_表の順で次の例題だけを作らせる(repo: Path, at_kids: Any, stage: str, done: int) -> None:
    at_kids(stage)
    ids = _ids(stage)
    if done:
        _publish(repo, ids[:done])
    outside = Making(repo, _made(ids[: done + 1]))
    data = run_with_mode(repo, outside)
    assert (data["mode"], data["status"], data["step"], data["repairs"]) == ("game", "waiting", "play", 0)
    assert "mode" not in outside.calls
    assert [make for make in ORDER[stage] if make in outside.prompts[0]] == [ORDER[stage][done]]
    assert json.dumps(ids[: done + 1]) in outside.prompts[0]


def test_例題がすべてできた後は_頼みだけを作らせる(repo: Path, at_kids: Any) -> None:
    at_kids("g4")
    _publish(repo, _ids("g4"))
    outside = Making(repo, {"index.html": PAGE})
    assert run_with_mode(repo, outside)["repairs"] == 0
    assert "例題はすべてできている" in outside.prompts[0] and not any(make in outside.prompts[0] for make in MIDDLE)


def test_学年が上がったら_できた例題を残して_新しい段の_1_つ目へ進む(repo: Path, at_kids: Any) -> None:
    at_kids("g4")
    _publish(repo, _ids("g3")[:2])
    outside = Making(repo, _made([*_ids("g3")[:2], "move-hero"]))
    assert run_with_mode(repo, outside)["repairs"] == 0
    assert MIDDLE[0] in outside.prompts[0]


def test_今の作品を直すだけの頼みでは_例題を進めなくてよい(repo: Path, at_kids: Any) -> None:
    at_kids("g3")
    _publish(repo, ["tap-ball"])
    assert run_with_mode(repo, Making(repo, {"index.html": PAGE}))["repairs"] == 0


@pytest.mark.parametrize("wrong", [None, "[]", '["tap-stars"]', '["tap-ball", "tap-stars"]', '["move-hero"]', "{}", "こわれた"])
def test_例題の順と違えば_遊んでもらう前に直させる(repo: Path, at_kids: Any, wrong: Optional[str]) -> None:
    at_kids("g3")
    first = {"index.html": PAGE} if wrong is None else {"index.html": PAGE, "examples.json": wrong}
    outside = Making(repo, first, _made(["tap-ball"]))
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["repairs"]) == ("waiting", "play", 1)
    assert "examples.json" in outside.prompts[1] and outside.calls.count("open") == 1


@pytest.mark.parametrize("stage", ORDER)
def test_Phaser_を選べるのは_junior_familiar_だけ(repo: Path, at_kids: Any, stage: str) -> None:
    at_kids(stage)
    game = {"index.html": '<script src="lib/phaser.min.js"></script>', "lib/phaser.min.js": "/* MIT */", "game.js": "new Phaser.Game({})"}
    outside = Making(repo, {**_made(_ids(stage)[:1]), **game})
    data = run_with_mode(repo, outside)
    if stage == "junior_familiar":
        assert (data["status"], data["repairs"]) == ("waiting", 0)
        assert "本人が Phaser を望んでいるときだけ" in outside.prompts[0]
    else:
        assert (data["status"], data["repairs"]) == ("stopped", 3)
        assert "Phaser は、Issue で頼まれていても使わない" in outside.prompts[0]
        assert "lib/phaser.min.js: この段では Phaser を使えない" in outside.prompts[1] and "preview play" not in outside.calls


def test_ライブラリは作品の中から読ませ_外の_CDN_から読めば直させる(repo: Path, at_kids: Any) -> None:
    at_kids("g5")
    cdn = '<html>\n<script src="https://cdn.jsdelivr.net/npm/p5@2.4.0/lib/p5.min.js"></script>'
    library = {"lib/p5.min.js": 'fetch("https://p5js.org/")'}  # ライブラリの中身は見ない
    outside = Making(repo, {**_made(["move-hero"]), "index.html": cdn, **library}, _made(["move-hero"]))
    assert run_with_mode(repo, outside)["repairs"] == 1
    assert "lib/p5.min.js から読む" in outside.prompts[0] and "`npm pack p5` で取った最新のバージョン" in outside.prompts[0]
    assert "index.html:2: 外の URL から読んでいる" in outside.prompts[1]


@pytest.mark.parametrize(
    "code",
    [
        "<script defer src='//unpkg.com/p5'></script>",
        "<script src=https://unpkg.com/p5></script>",
        '<link rel="stylesheet" href="https://fonts.example/a.css">',
        'import Phaser from "https://esm.sh/phaser"',
        'await import("https://esm.sh/p5")',
        '<script type="importmap">{"imports": {"p5": "https://esm.sh/p5"}}</script>',
        'script.src = "https://unpkg.com/p5"',
        "this.load.image('cat', 'https://example.com/cat.png')",
        "@import url(https://fonts.example/a.css)",
    ],
)
def test_外から読む書き方を見つける(code: str) -> None:
    assert LOADS_OUTSIDE.search(code)


@pytest.mark.parametrize(
    "code",
    [
        PAGE,
        "// 絵の出典: https://kenney.nl （CC0）",
        '<a href="https://kenney.nl">絵の出典</a>',
        "loadImage('assets/cat.png') // https://kenney.nl",
        "img.src = 'data:image/png;base64,AA//'",
        '<svg xmlns="http://www.w3.org/2000/svg">',
    ],
)
def test_作品の中から読む書き方と出典は止めない(code: str) -> None:
    assert not LOADS_OUTSIDE.search(code)


def test_受けられない段なら_作り始めずに理由を出して止まる(repo: Path, at_kids: Any) -> None:
    at_kids("g9")
    outside = Making(repo)
    data = run_with_mode(repo, outside)
    assert data["status"] == "stopped" and "kids.stage" in data["reason"] and outside.prompts == []


@pytest.mark.parametrize("flag", ["0", "1"])
def test_ビギナーモードのフラグに依らず_game_で進め_引いた値を記録に残す(
    repo: Path, at_kids: Any, monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    at_kids("g3")
    monkeypatch.setenv("NDF_FEATURE_BEGINNER_MODE", flag)
    data = run_with_mode(repo, Making(repo, _made(_ids("g3")[:1])))
    [mode] = [t for t in data["times"] if t["step"] == "mode"]
    assert data["mode"] == "game" and mode["features"] == {"beginner_mode": {"value": flag == "1", "scope": "launch"}}
