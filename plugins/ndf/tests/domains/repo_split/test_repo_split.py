"""`ndf repo-split`（#7704）: 親の Issue の本文に残した進みと、2 つのリポジトリの状態から、今の段・抜けている段・直す側を返す。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from ndf.adapters.github import GitHubError
from ndf.core import issue_body
from ndf.domains.repo_split import cli, facts, progress, stages

SOURCE, TARGET = "example/main", "example/tool"
PR = f"https://github.com/{SOURCE}/pull/12"
EMPTY_PR = f"https://github.com/{TARGET}/pull/1"
DATE = "2027-01-01T00:00:00Z"
TABLE = stages.read_stages()
# 記録だけで満たす条件を、順に満たすときの証拠
EVIDENCE = "確かめた"


@dataclass
class World:
    """2 つのリポジトリと、親の Issue の本文。キーはリポジトリの名前。"""

    visibility: dict[str, str] = field(default_factory=lambda: {SOURCE: "private", TARGET: "private"})
    files: dict[str, list[str]] = field(default_factory=lambda: {SOURCE: ["src/tool/a.py", "src/tool/sub/b.py", "README.md"], TARGET: []})
    dates: dict[str, str] = field(default_factory=lambda: {SOURCE: DATE, TARGET: DATE})
    merged: dict[str, set[int]] = field(default_factory=lambda: {SOURCE: set(), TARGET: set()})
    conclusion: str = "success"
    failing: GitHubError | None = None
    body: str = "人が書いた本文\n\n## 進行\n\n- 残す行\n"
    before_write: str | None = None  # 読んだ後に、ほかの会話が書き換えた本文
    writes: int = 0

    # --- 本文の保存先（`issue_body.BodyStore`）---

    def read(self, number: int) -> str:
        body = self.body
        if self.before_write is not None:
            self.body, self.before_write = self.before_write, None
        return body

    def write(self, number: int, body: str) -> None:
        self.body, self.writes = body, self.writes + 1

    def move(self) -> None:
        """移すパスのファイルを、名前を縮めて移す先に置く。"""
        self.files[TARGET] += ["a.py", "sub/b.py"]


@dataclass
class Hub:
    """偽の GitHub。`facts` が使う読み取りだけを持つ。"""

    world: World
    repo: str

    def of_repo(self, repo: str) -> Hub:
        return Hub(self.world, repo)

    def rest(self, method: str, path: str, params: Any = None) -> Any:
        assert method == "GET"  # 状態を調べるだけで、何も書かない
        if self.world.failing is not None:
            raise self.world.failing
        if self.repo not in self.world.visibility:
            raise GitHubError("Not Found", 404)
        if "/git/trees/" in path:
            rows = [{"path": f, "type": "blob"} for f in self.world.files[self.repo]]
            return {"tree": rows, "truncated": False}
        if path.endswith("/commits"):
            return [{"commit": {"author": {"date": self.world.dates[self.repo]}}}]
        return {"visibility": self.world.visibility[self.repo], "default_branch": "main"}

    def aliased(self, selections: dict[str, str]) -> dict[str, Any]:
        if self.repo not in self.world.visibility:
            raise GitHubError("repository が null")
        out: dict[str, Any] = {}
        for name, text in selections.items():
            if text.startswith("pullRequests"):
                out[name] = {"nodes": [{"number": n, "headRefOid": "a" * 40} for n in sorted(self.world.merged[self.repo])]}
                continue
            path = text.split('"HEAD:', 1)[1].split('"', 1)[0]
            there = any(f == path or f.startswith(f"{path}/") for f in self.world.files[self.repo])
            out[name] = {"__typename": "Tree"} if there else None
        return out

    def pull(self, number: int) -> Any:
        return type("Pull", (), {"number": number, "merged": number in self.world.merged[self.repo], "head_sha": "a" * 40})

    def check_runs(self, sha: str) -> list[dict[str, Any]]:
        return [
            {"id": 1, "name": "test", "status": "completed", "conclusion": self.world.conclusion, "completed_at": DATE, "started_at": DATE}
        ]


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def ndf(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Any:
    """`ndf repo-split` を呼び、結果 JSON を返す。呼ぶたびに読み書きの口を作り直す（覚えているのは本文だけ）。"""
    monkeypatch.setattr(issue_body.BodyLocks, "directory", tmp_path)
    monkeypatch.setattr(cli, "open_desk", lambda: cli.Desk(Hub(world, SOURCE), world, issue_body.BodyLocks(tmp_path), TABLE))  # type: ignore[arg-type]

    def run(*argv: object) -> dict[str, Any]:
        capsys.readouterr()
        code = cli.main([str(a) for a in argv])
        out = json.loads(capsys.readouterr().out.splitlines()[-1])
        assert (code == 0) == (out["status"] == "ok")
        return out

    return run


def _results(out: dict[str, Any]) -> dict[str, str]:
    return {i["condition"]: i["result"] for i in out["items"]}


def _refused(out: dict[str, Any], world: World, writes: int) -> str:
    """書かずに断ったことを確かめ、理由を返す。"""
    assert (out["status"], world.writes) == ("stopped", writes)
    return str(out["cause"]["detail"])


def _start(ndf: Any, *more: str) -> dict[str, Any]:
    return ndf("start", 5, "--target", TARGET, "--path", "src/tool", *more)


def _ready(world: World) -> None:
    """段 1 と段 2 の事実がそろった状態。"""
    world.merged = {SOURCE: {12}, TARGET: {1}}
    world.files[TARGET] = [".ndf/project.json"]


def _finish_until(ndf: Any, world: World, last: str) -> dict[str, Any]:
    """始めてから条件 `last` までを、段の表の順にすべて満たす。"""
    _ready(world)
    out = _start(ndf)
    for condition in [c.id for s in TABLE.stages for c in s.conditions]:
        if condition == "4a":
            world.move()
        if condition == "8a":
            world.files[SOURCE] = ["README.md"]
        out = ndf("done", 5, "--condition", condition, "--evidence", {"1a": PR, "2c": EMPTY_PR}.get(condition, EVIDENCE))
        assert out["status"] == "ok", out
        if condition == last:
            break
    return out


# --- 段の表 ---


def test_どの段にも_すること_条件_戻し方_人の要否_直すリポジトリがある() -> None:
    assert [s.id for s in TABLE.stages] == list(range(1, 9))
    for stage in TABLE.stages:
        assert all((stage.name, stage.does, stage.next, stage.undo, stage.conditions)), stage
        assert stage.fix_in in ("source", "switch", "target") and (stage.person is None or stage.person)
        assert set(stage.needs) < set(range(1, stage.id + 1))
        assert all(c.check is None or c.check in facts.CHECKS for c in stage.conditions)
    assert [s.id for s in TABLE.stages if s.skippable] == [5, 7]
    assert {c.check for s in TABLE.stages for c in s.conditions} - {None} == set(facts.CHECKS)


# --- 進みが残り、別の会話が続けられる ---


def test_本文に残した進みだけから_別の会話が続きの段を受け取る(ndf, world) -> None:
    _finish_until(ndf, world, "3b")
    out = ndf("status", 5)
    assert (out["metrics"]["stage"], out["metrics"]["furthest"], out["metrics"]["gaps"], out["metrics"]["fix_in"]) == (4, 3, [], "source")
    assert "- 残す行" in world.body and world.body.count(progress.HEADING) == 1


def test_すべての段を順に満たすと_今の段が無くなる(ndf, world) -> None:
    out = _finish_until(ndf, world, "8c")
    assert (out["metrics"]["stage"], out["metrics"]["fix_in"], set(_results(out).values())) == (None, "target", {"met"})


def test_同じ中身をもう一度渡しても書き換えない(ndf, world) -> None:
    _ready(world)
    _start(ndf)
    ndf("done", 5, "--condition", "1a", "--evidence", PR)
    before, writes = world.body, world.writes
    assert _start(ndf)["metrics"]["wrote"] is False
    assert ndf("done", 5, "--condition", "1a", "--evidence", PR)["metrics"]["wrote"] is False
    assert (world.body, world.writes) == (before, writes)


def test_未定だった移す先と_今のファイルだけの記録は_後から足せる(ndf, world) -> None:
    assert ndf("start", 5, "--path", "src/tool")["metrics"]["target"] is None
    out = _start(ndf, "--files-only")
    assert (out["metrics"]["target"], out["metrics"]["files_only"]) == (TARGET, True)
    assert ndf("start", 5, "--path", "src/tool")["metrics"]["files_only"] is True


@pytest.mark.parametrize("argv", [("--target", "example/other", "--path", "src/tool"), ("--target", TARGET, "--path", "README.md")])
def test_中身の違う章がもうあれば始めない(ndf, world, argv) -> None:
    _start(ndf)
    _refused(ndf("start", 5, *argv), world, 1)


def test_移す元に無いパスでは始めない(ndf, world) -> None:
    assert "src/none" in _refused(ndf("start", 5, "--target", TARGET, "--path", "src/tool", "src/none"), world, 0)


def test_読んだ後に章が書き換わっていれば書かない(ndf, world) -> None:
    _ready(world)
    _start(ndf)
    other = world.body.replace("履歴ごと", "今のファイルだけ")
    world.before_write = other
    _refused(ndf("done", 5, "--condition", "1a", "--evidence", PR), world, 1)
    assert world.body == other


def test_章が無ければ始め方を返す(ndf, world) -> None:
    assert "ndf repo-split start 5" in _refused(ndf("status", 5), world, 0)


def test_縦線と改行を含む証拠も_同じ文で読み戻せる() -> None:
    stage = TABLE.stage_of("3a")
    assert stage is not None
    record = progress.Progress(TARGET, ("src/tool", "tests/tool")).finish("3a", stage, progress.Entry("2027-01-04", "rg 'a|b' → 0 件"))
    section = progress.chapter_of(progress.render(record, TABLE))
    assert section is not None and progress.parse(section, TABLE) == record


def test_形の壊れた章は_満たしたと読まずに止まる(ndf, world) -> None:
    _start(ndf)
    world.body = world.body.rstrip() + "\n| 9z | 2027-01-04 | 済み |\n"
    assert "9z" in _refused(ndf("status", 5), world, 1)


# --- 途中から始めた会話 ---


def test_記録が無くても_今の段と抜けている段が分かる(ndf, world) -> None:
    _ready(world)
    world.move()
    out = ndf("status", "--target", TARGET, "--path", "src/tool")
    got = out["metrics"]
    assert (got["stage"], got["furthest"], got["gaps"], got["fix_in"]) == (1, 4, [1, 3], "source")
    assert "段 1" in got["next"] and len(out["items"]) == 17 and world.writes == 0


def test_見えない移す先では_調べずに断る(ndf, world) -> None:
    assert "example/none" in _refused(ndf("status", "--target", "example/none", "--path", "src/tool"), world, 0)


def test_記録と事実が食い違えば事実を採る(ndf, world) -> None:
    _finish_until(ndf, world, "8c")
    world.files[SOURCE] = ["src/tool/a.py"]
    out = ndf("status", 5)
    assert (_results(out)["8a"], out["metrics"]["stage"]) == ("unmet", 8)


def test_切り替えた後は_移す先の変更で_移す段へ戻らない(ndf, world) -> None:
    _finish_until(ndf, world, "6c")
    world.files[TARGET], world.conclusion = [".ndf/project.json", "renamed.py"], "failure"
    world.merged[TARGET] = {1}
    assert _results(ndf("status", 5))["4a"] == _results(ndf("status", 5))["4b"] == "met"


# --- 次の段へ進む条件 ---


def test_前の段が残っていれば断り_段_2_と段_3_は並べて進められる(ndf, world) -> None:
    world.merged[SOURCE] = {12}
    _start(ndf)
    _refused(ndf("done", 5, "--condition", "3a", "--evidence", EVIDENCE), world, 1)
    ndf("done", 5, "--condition", "1a", "--evidence", PR)
    assert _results(ndf("done", 5, "--condition", "3a", "--evidence", EVIDENCE))["3a"] == "met"
    ndf("done", 5, "--condition", "3b", "--evidence", EVIDENCE)
    assert "2" in _refused(ndf("done", 5, "--condition", "4a", "--evidence", EVIDENCE), world, 4)


@pytest.mark.parametrize(
    "evidence", [PR, "承認された", f"https://github.com/{TARGET}/pull/12"], ids=["マージ前", "URL が無い", "別のリポジトリ"]
)
def test_調べた結果が満たさない条件は残さない(ndf, world, evidence) -> None:
    world.merged[TARGET] = {12}
    _start(ndf)
    _refused(ndf("done", 5, "--condition", "1a", "--evidence", evidence), world, 1)


def test_CI_の落ちた移す先では_移す段を終えられない(ndf, world) -> None:
    _finish_until(ndf, world, "4a")
    writes, world.conclusion = world.writes, "failure"
    _refused(ndf("done", 5, "--condition", "4b", "--evidence", EVIDENCE), world, writes)


def test_履歴が見つからなければ_満たしたとは調べられない(ndf, world) -> None:
    _ready(world)
    world.move()
    world.dates[TARGET] = "2027-02-02T00:00:00Z"
    assert _results(ndf("status", "--target", TARGET, "--path", "src/tool"))["4a"] == "unknown"


def test_飛ばせるのは段_5_と段_7_だけで_飛ばした段は満たしたと数える(ndf, world) -> None:
    _finish_until(ndf, world, "4b")
    writes = world.writes
    _refused(ndf("done", 5, "--skip", 6, "--reason", "使わない"), world, writes)
    out = ndf("done", 5, "--skip", 5, "--reason", "ローカル検証環境もクラウド検証環境も無い")
    assert (out["metrics"]["stage"], _results(out)["5a"]) == (6, "met")
    assert ndf("status", 5)["metrics"]["stage"] == 6


# --- どちらで直すか ---


def test_切り替えの記録で移す先に替わり_外すと移す元と前の段へ戻る(ndf, world) -> None:
    assert _finish_until(ndf, world, "6b")["metrics"]["fix_in"] == "source"
    assert ndf("done", 5, "--condition", "6c", "--evidence", EVIDENCE)["metrics"]["fix_in"] == "target"
    ndf("done", 5, "--condition", "7a", "--evidence", EVIDENCE)
    out = ndf("undo", 5, "--condition", "6c", "--reason", "新しい側が落ちた")
    assert (out["metrics"]["fix_in"], out["metrics"]["stage"], _results(out)["7a"]) == ("source", 6, "unknown")
    assert "新しい側が落ちた" in world.body and ndf("status", 5)["metrics"]["fix_in"] == "source"


@pytest.mark.parametrize(
    ("files", "expected"),
    [(["xa.py"], "unmet"), (["xa.py", "lib/sub/b.py"], "unknown"), (["lib/a.py", "sub/b.py"], "met")],
    ids=["名前の終わりだけ同じ", "一部だけある", "別のディレクトリの下"],
)
def test_移すパスのファイルは_パスの区切りで照らす(ndf, world, files, expected) -> None:
    _ready(world)
    world.files[TARGET] += files
    assert _results(ndf("status", "--target", TARGET, "--path", "src/tool"))["4a"] == expected


# --- 公開の範囲（決定 5）---


@pytest.mark.parametrize(
    ("source", "target", "files_only", "expected"),
    [
        ("private", "private", False, "met"),
        ("public", "private", False, "met"),
        ("private", "internal", False, "unmet"),
        ("private", "public", False, "unmet"),
        ("private", "public", True, "met"),
        ("private", "secret", True, "unknown"),
    ],
)
def test_移す先の方が広ければ_今のファイルだけの記録があるときだけ満たす(ndf, world, source, target, files_only, expected) -> None:
    world.visibility = {SOURCE: source, TARGET: target}
    assert _results(_start(ndf, *(["--files-only"] if files_only else [])))["2a"] == expected


@pytest.mark.parametrize("visibility", ["public", "secret"], ids=["広がった", "調べられない"])
def test_公開の範囲が合わなくなれば_記録があっても移す段へ進めない(ndf, world, visibility) -> None:
    _finish_until(ndf, world, "3b")
    world.move()
    world.visibility[TARGET] = visibility
    writes = world.writes
    detail = _refused(ndf("done", 5, "--condition", "4a", "--evidence", EVIDENCE), world, writes)
    assert ("--files-only" in detail) == (visibility == "public")
    if visibility == "public":
        _start(ndf, "--files-only")
        assert _results(ndf("done", 5, "--condition", "4a", "--evidence", EVIDENCE))["4a"] == "met"


# --- 秘密・通信の失敗 ---


@pytest.mark.parametrize("value", ["ghp_" + "a1" * 12, "password=" + "example-value-1", "https://user:" + "pass-word@example.com/x"])
def test_秘密らしい値は_書かずに断り_結果にも出さない(ndf, world, value) -> None:
    _finish_until(ndf, world, "2c")
    writes = world.writes
    out = ndf("done", 5, "--condition", "3a", "--evidence", f"渡した {value}")
    _refused(out, world, writes)
    assert value not in world.body and value not in json.dumps(out, ensure_ascii=False)
    _refused(ndf("undo", 5, "--condition", "1a", "--reason", value), world, writes)


def test_GitHub_の上限では_調べられないと数えずに止まる(ndf, world) -> None:
    _start(ndf)
    world.failing = GitHubError("rate limit", 403, quota="rest")
    assert ndf("status", 5)["cause"]["kind"] == "github"
