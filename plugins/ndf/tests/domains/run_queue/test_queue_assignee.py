"""`ndf supervisor` の計画の対象を担当者で絞る（設定 `queue.assignee`。#7113）: 本人が担当者に含まれる Issue だけを新しく流し、
名指し・デフォルトブランチを直す Issue・依存の相手・流している実行は担当者に関わらず扱う。決めなければ絞り、`all` で外す（#7120）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.adapters import github
from ndf.contracts import result
from ndf.domains.queue import authors, plan, shape, status
from ndf.domains.queue.world import World
from ndf.domains.run import record
from ndf.domains.settings import write
from tickets_world import joined

from .test_queue_authors import LIMITS, ME, Hub, row, world_of
from .test_queue_open_list import Hub as ListHub
from .test_queue_open_list import world_of as redmine_world_of
from .test_queue_plan import MAIN, Fake, _turn_with_wish, answer

OTHER = 77


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def issue(number: int, *assignees: int, **more: Any) -> dict[str, Any]:
    return row(number, "writer", "MEMBER", assignees=[{"id": n} for n in assignees], **more)


def pull(number: int, *assignees: int) -> dict[str, Any]:
    return issue(number, *assignees, html_url=f"https://github.com/o/r/pull/{number}")


ROWS = [issue(1, ME), issue(2), issue(3, OTHER), issue(4, OTHER, ME)]
LEFT = {"no_assignee": [2], "other_assignee": [3]}


def by_settings(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    """`world_of` が外した担当者の絞りを、本物の設定から読むように戻す。"""
    monkeypatch.delattr(world, "assignee")


def test_設定を書かなくても_GitHub_では本人が担当者に含まれる_Issue_だけが範囲に入り_外れた理由が分かれる(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = world_of(monkeypatch, Hub(ROWS, "PRIVATE"))
    by_settings(monkeypatch, world)
    assert world.in_scope(MAIN, None) == authors.Inside("all", [1, 4], LEFT)


def test_設定を書かなくても_Redmine_では_API_キーの利用者が担当者のチケットだけが範囲に入り_all_で外れる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = joined(tmp_path, monkeypatch)
    w.fake.add(1, assigned_to_id=w.fake.user)
    w.fake.add(2)
    w.fake.add(3, assigned_to_id=OTHER)
    world = redmine_world_of(monkeypatch, tmp_path, ListHub([]))
    by_settings(monkeypatch, world)
    git_sandbox.sh(w.main, "init", "-q")
    assert world.in_scope(str(w.main), None) == authors.Inside("all", [1], LEFT)
    assert write.set_value(w.main, "queue.assignee", "all", "local", None, None)["status"] == result.OK
    assert world.in_scope(str(w.main), None) == authors.Inside("all", [], {})


def test_人の決めた範囲と作成者とは_すべてを満たすものだけが入り_理由は範囲_作成者_担当者の順に採る(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        issue(1, ME, labels=("now",)),
        issue(2, ME),
        issue(3, labels=("now",)),
        row(4, "outsider", "NONE", ("now",), assignees=[{"id": ME}]),
        row(5, "outsider", "NONE", ("now",), assignees=[]),
    ]
    world = world_of(monkeypatch, Hub(rows))
    monkeypatch.setattr(world, "assignee", lambda main: "me")
    got = world.in_scope(MAIN, {"kind": "label", "name": "now"})
    assert got == authors.Inside("write", [1], {"scope": [2], "no_assignee": [3], "no_label": [4, 5]})


def test_対応する_PR_の担当者がだれでも_いなくても_Issue_の担当者で決める(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [issue(1, ME), pull(11, OTHER), issue(2, OTHER), pull(12, ME), issue(5, ME), pull(15)]  # 11 は 1 の、12 は 2 の、15 は 5 の PR
    world = world_of(monkeypatch, Hub(rows, "PRIVATE"))
    monkeypatch.setattr(world, "assignee", lambda main: "me")
    assert world.in_scope(MAIN, None) == authors.Inside("all", [1, 5], {"other_assignee": [2]})


@pytest.mark.parametrize("viewer", [github.Viewer("", 0), github.Viewer("ndf-app[bot]", ME)])
def test_本人を読めないかボットなら_絞らずにそのことを返す(monkeypatch: pytest.MonkeyPatch, viewer: github.Viewer) -> None:
    hub = Hub(ROWS, "PRIVATE")
    hub.viewer = lambda: viewer  # type: ignore[method-assign]
    world = world_of(monkeypatch, hub)
    monkeypatch.setattr(world, "assignee", lambda main: "me")
    assert world.in_scope(MAIN, None) == authors.Inside("all", [], {}, unread=True)


def test_clone_の個人設定で_all_にすると担当者で絞らず_一覧も読まない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.sh(tmp_path, "init", "-q")
    hub = Hub(ROWS, "PRIVATE")
    world = world_of(monkeypatch, hub)
    by_settings(monkeypatch, world)
    assert write.set_value(tmp_path, "queue.assignee", "all", "local", None, None)["status"] == result.OK
    assert (world.in_scope(str(tmp_path), None), hub.read) == (authors.Inside("all", [], {}), [])
    assert write.set_value(tmp_path, "queue.assignee", "me", "local", None, None)["status"] == result.OK
    assert world.in_scope(str(tmp_path), None).numbers == [1, 4]


class Assigned(Fake):
    """担当者の絞りだけ本物で読む外の口。"""

    def __init__(self, answers: list[dict[str, Any]], rows: list[dict[str, Any]], rule: str = "me", me: Optional[int] = ME):
        super().__init__(answers, concurrency=5)
        self.rows, self.rule, self.me = rows, rule, me
        self.assignee = lambda main: self.rule

    def in_scope(self, main: str, scope: Any) -> authors.Inside:
        return authors.read_inside(None, lambda: self.rows, scope, LIMITS, self.rule, lambda: self.me)

    def launched(self) -> list[int]:
        return [c[1] for c in self.calls if c[0] == "launch"]


def shown(folder: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, Any], str]:
    """`--status` の、リポジトリの値と要約。"""
    monkeypatch.setattr(status, "stopping_runs", lambda *_args: 0)
    monkeypatch.setattr(status, "running_facts", lambda *_args: {"reason": {}, "merge_phase": {}})
    got = status.state_result("queue", folder, None)
    return got["metrics"]["repos"][0], got["summary"]


def test_判断が選んでも本人の担当だけを流し_状態に外れた数と理由が出る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Assigned([answer(queue=[1, 2, 3, 4])], ROWS)
    state = plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [1, 4]
    assert authors.WHYS["no_assignee"] in state["judgments"][0]["errors"][0]
    repo, summary = shown(tmp_path, monkeypatch)
    assert (repo["assignee"], repo["outside"], repo["outside_why"], repo["assignee_note"]) == ("me", 2, LEFT, None)
    assert "担当者がいない: 1 件、ほかの人が担当している: 1 件" in summary


def test_本人の担当が_0_件なら_状態の要約に直し方が出る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Assigned([answer(queue=[2, 3])], [issue(2), issue(3, OTHER)])
    plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == []
    _repo, summary = shown(tmp_path, monkeypatch)
    assert "担当者なし 1 件・ほかの人の担当 1 件" in summary
    assert "担当者に本人を付けるか、ndf settings set queue.assignee all --scope local" in summary


def test_本人を読めなければ担当者に関わらず流し_絞っていないことを状態に出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Assigned([answer(queue=[2, 3])], ROWS, me=None)
    plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [2, 3]
    assert "担当者で絞らずに流す" in shown(tmp_path, monkeypatch)[1]


def test_絞らない設定では担当者に関わらず流し_状態の要約は変わらない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Assigned([answer(queue=[1, 2, 3])], ROWS, rule="all")
    plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [1, 2, 3]
    repo, summary = shown(tmp_path, monkeypatch)
    assert (repo["outside"], repo["assignee_note"]) == (0, None) and "担当" not in summary


def test_要望で名指しした_Issue_は担当者に関わらず流す(tmp_path: Path) -> None:
    world = Assigned([answer(), answer(queue=[2, 3])], ROWS)
    plan.turn(tmp_path, world, [MAIN])
    _turn_with_wish(tmp_path, world, "#3 を流す")
    assert world.launched() == [3]


def test_デフォルトブランチを直す_Issue_は担当者に関わらず流す(tmp_path: Path) -> None:
    world = Assigned([answer()], ROWS)
    world.red = {"branch": "main", "commit": "c9", "failed": ["pytest"], "loose": []}
    plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [900]


def test_依存の相手がほかの人の担当でも待ち_閉じたら流す(tmp_path: Path) -> None:
    world = Assigned([answer(queue=[1]), answer(queue=[1])], ROWS)
    world.waiting_for = {1: [{"repo": "o/r", "number": 3}]}
    plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == []
    world.waiting_for = {}
    plan.turn(tmp_path, world)
    assert world.launched() == [1]


def test_流している間に担当が外れても止めず_次からは選ばない(tmp_path: Path) -> None:
    world = Assigned([answer(queue=[1]), answer(queue=[4]), answer(queue=[1])], ROWS)
    plan.turn(tmp_path, world, [MAIN])
    world.rows = [issue(1, OTHER), issue(4, ME)]
    state = _turn_with_wish(tmp_path, world, "急いで進める")
    assert state["repos"][MAIN]["running"] == [1, 4]
    assert not [c for c in world.calls if c[0] in ("stop", "hold")]
    world.states[1] = ("done", None, None)
    plan.turn(tmp_path, world)
    assert (world.answers, world.launched()) == ([], [1, 4])


def test_絞る設定に変えると次の判断が回り_一覧を読めない間は何も流さない(tmp_path: Path) -> None:
    world = Assigned([answer(), answer(queue=[1, 2])], ROWS, rule="all")
    plan.turn(tmp_path, world, [MAIN])
    world.rule = "me"
    read = world.in_scope

    def broken(main: str, scope: Any) -> authors.Inside:
        raise RuntimeError("届かない")

    world.in_scope = broken  # type: ignore[method-assign]
    plan.turn(tmp_path, world)
    assert (world.answers, world.launched()) == ([], [])
    world.in_scope = read  # type: ignore[method-assign]
    world.answers = [answer(queue=[1, 2])]
    plan.turn(tmp_path, world)  # 読めると、範囲に新しく入った Issue をきっかけに判断が回る
    assert world.launched() == [1]


def test_担当者の項目の無い前の形の計画は_担当者で絞らない() -> None:
    old = {k: v for k, v in shape.new_entry().items() if k not in ("assignee", "assignee_unread")}
    assert shape.outside_scope({**old, "authors": "all"}, [1]) == set()
