"""`ndf supervisor` の流してよい範囲: 範囲の外の Issue を流さず閉じず、判断の繰り返しと起動し直しの後も残り、変えると次の判断から効く（#5958）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.core import places
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import authors, plan, shape, starts
from ndf.domains.queue import world as world_mod
from ndf.domains.run import issues, record, trackers

from .test_queue_plan import MAIN, Fake, answer

NOW, LATER = {"kind": "milestone", "name": "03 今"}, {"kind": "milestone", "name": "04 後"}


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


class Scoped(Fake):
    """開いている Issue のマイルストーンを持つ偽の外の口。"""

    def __init__(self, answers: list[dict[str, Any]], titles: dict[int, Optional[str]], concurrency: int = 5):
        super().__init__(answers, concurrency)
        self.titles = titles

    def in_scope(self, main: str, wanted: Any) -> authors.Inside:
        rows = [{"number": n, "milestone": None if t is None else {"title": t}, "labels": []} for n, t in self.titles.items()]
        return authors.Inside("all", [r["number"] for r in rows if wanted is None or trackers.scope_covers(wanted, r)], {})

    def put_in_scope(self, main: str, number: int, wanted: Any) -> None:
        self.titles[number] = wanted["name"]

    def launched(self) -> list[int]:
        return [c[1] for c in self.calls if c[0] == "launch"]


def _closing(*numbers: int) -> list[dict[str, Any]]:
    return [{"issue": n, "why": "done", "evidence": "PR 9"} for n in numbers]


def test_範囲をマイルストーンに決めると_ほかのマイルストーンと無い_Issue_を流さず閉じずまとめない(tmp_path: Path) -> None:
    merge = {"title": "まとめ", "body": "b", "evidence": "e"}
    got = answer(
        queue=[2, 3, 1, 7, 8], close=_closing(4, 5, 6), merge=[{**merge, "issues": [7, 8]}, {**merge, "title": "外", "issues": [1, 2]}]
    )
    titles = {1: "03 今", 2: "04 後", 3: None, 4: "03 今", 5: "04 後", 6: None, 7: "03 今", 8: "03 今"}
    world = Scoped([got], titles)
    world.scopes[MAIN] = NOW
    state = plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [1, 900]  # まとめ用の Issue は範囲へ入れて流す
    assert [c[1] for c in world.calls if c[0] == "close"] == [4]
    assert [c[1] for c in world.calls if c[0] == "umbrella"] == ["まとめ"]
    assert state["repos"][MAIN]["queue"] == []
    assert len(state["judgments"][0]["errors"]) == 4


def test_範囲は判断を繰り返しても起動し直しても残る(tmp_path: Path) -> None:
    world = Scoped([answer(queue=[1, 2]), answer(queue=[2, 3]), answer(queue=[2, 4])], {1: "03 今", 2: "04 後", 3: "03 今", 4: "03 今"})
    world.scopes[MAIN] = NOW
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("done", None, None)
    plan.turn(tmp_path, world)
    record.stop_dbos()  # プロセスを起動し直す
    world.states[3] = ("done", None, None)
    state = plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [1, 3, 4]
    assert state["repos"][MAIN]["scope"] == NOW


def test_範囲を変えると流している_Issue_を止めずに次の判断から効く(tmp_path: Path) -> None:
    world = Scoped([answer(queue=[1, 2, 3]), answer(queue=[3, 2])], {1: "03 今", 2: "04 後", 3: "03 今"}, concurrency=1)
    world.scopes[MAIN] = NOW
    plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [1]
    world.concurrency = 3
    world.scopes[MAIN] = LATER
    state = plan.turn(tmp_path, world)
    assert world.calls[-2:] == [("judge", ("出来事: 流してよい範囲が変わった",)), ("launch", 2)]
    assert state["repos"][MAIN]["running"] == [1, 2]
    assert not any(c[0] in ("stop", "hold") for c in world.calls)


def test_範囲を変えて_Issue_を読めない間は流さず_デフォルトブランチを直す_Issue_だけは流す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: Any) -> Any:
        raise RuntimeError("届かない")

    world = Scoped([answer(queue=[1])], {1: "03 今"})
    monkeypatch.setattr(world, "in_scope", broken)
    world.red = {"branch": "main", "commit": "c", "failed": ["lint"], "loose": []}
    world.scopes[MAIN] = NOW
    plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [900]


def test_範囲の外の_Issue_がキューに残っていても起動しない() -> None:
    entry = {**shape.new_entry(), "queue": [2, 1], "scope": NOW, "in_scope": [1]}
    assert starts.plan_starts({**shape.initial(), "repos": {MAIN: entry}}, Fake([]), False) == [(MAIN, 1, "start")]


def test_状態にリポジトリごとの範囲が出て_別の値と_all_で変わり_起動し直しでは戻らない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    main, other = tmp_path / "main", tmp_path / "other"
    for made in (main, other):
        made.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=made, check=True)
    monkeypatch.chdir(main)
    folder = places.prepare("ndf-queue", main)
    with capsys.disabled():
        plan.turn(folder, Fake([answer(), answer()]), [str(main), str(other)])
    monkeypatch.setattr(queue_cli, "_serve", lambda *_args: 0)

    def shown(*argv: str) -> dict[str, Any]:
        assert queue_cli.main(list(argv)) == 0
        capsys.readouterr()
        assert queue_cli.main(["--status"]) == 0
        return {r["repo"]: r["scope"] for r in json.loads(capsys.readouterr().out.strip().splitlines()[-1])["metrics"]["repos"]}

    assert shown("--scope", "milestone:03 今") == {str(main): NOW, str(other): None}
    label = {"kind": "label", "name": "ndf: go"}
    assert shown("--scope", "label:ndf: go")[str(main)] == label
    assert shown("--scope", "milestone:03 今", "--detached", "m.json")[str(main)] == label
    assert shown()[str(main)] == label
    assert shown("--scope", "all")[str(main)] is None


@pytest.mark.parametrize("argv", [["--scope", "03"], ["--scope", "milestone:"], ["--scope", "all", "--status"]])
def test_範囲は決まった形で_計画へ加えるときだけ受け取る(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        queue_cli.main(argv)


def test_範囲の中の_Issue_は一覧のマイルストーンとラベルで見分け_まとめ用の_Issue_を範囲へ入れる(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[Any, ...]] = []

    class Hub:
        repo = "o/r"

        def pages(self, path: str, query: Any = None) -> list[dict[str, Any]]:
            return [
                {"number": 1, "html_url": "https://github.com/o/r/issues/1", "milestone": {"title": "03 今"}, "labels": []},
                {"number": 2, "html_url": "https://github.com/o/r/issues/2", "milestone": {"title": "04 後"}, "labels": [{"name": "go"}]},
                {"number": 3, "html_url": "https://github.com/o/r/issues/3", "milestone": None, "labels": []},
            ]

        def rest(self, *args: Any) -> None:
            sent.append(args)

    world, label = world_mod.World(1), {"kind": "label", "name": "go"}
    monkeypatch.setattr(world, "_hub", lambda main: Hub())
    monkeypatch.setattr(issues.issues_gh, "milestones", lambda hub: {"03 今": 7})
    monkeypatch.setattr(world, "limits", lambda main: {"authors": "all", "go_label": "ndf: go"})
    monkeypatch.setattr(world, "assignee", lambda main: "all")  # 担当者の絞り（既定）は test_queue_assignee.py が見る
    assert (world.in_scope("/repo", NOW), world.in_scope("/repo", label)) == (
        authors.Inside("all", [1], {"scope": [2, 3]}),
        authors.Inside("all", [2], {"scope": [1, 3]}),
    )
    world.put_in_scope("/repo", 9, NOW)
    world.put_in_scope("/repo", 9, label)
    assert sent == [("PATCH", "/repos/o/r/issues/9", {"milestone": 7}), ("POST", "/repos/o/r/issues/9/labels", {"labels": ["go"]})]
