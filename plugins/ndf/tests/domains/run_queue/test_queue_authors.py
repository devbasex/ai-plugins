"""`ndf supervisor` は作成した人やラベルで流す範囲を絞らず、起票の代わりに使い回すのは本人が作成した Issue だけにする（#7752）。
本人のほかの人が書いた Issue を計画に入れる前に確かめることは、`test_queue_admission.py` が見る。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import git_sandbox
import httpx
import pytest
from ndf.adapters import github
from ndf.domains.queue import authors, plan, shape, status, ticket_target, verify_plan
from ndf.domains.queue import world as world_mod
from ndf.domains.queue.scope import AUTHORS
from ndf.domains.release import ndf_settings
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, _turn_with_wish, answer

ME = 42  # ndf supervisor の GitHub の token の利用者
T1 = "2026-12-14T01:00:00Z"


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def row(number: int, login: str, association: str, labels: tuple[str, ...] = (), user_id: int = 1, **more: Any) -> dict[str, Any]:
    return {
        "number": number,
        "title": f"題 {number}",
        "body": "本文",
        "html_url": f"https://github.com/o/r/issues/{number}",
        "user": {"login": login, "id": user_id},
        "author_association": association,
        "labels": [{"name": name} for name in labels],
        "milestone": None,
        "created_at": T1,
        "updated_at": T1,
        **more,
    }


class Hub(github.GitHub):
    """信用の判定（`trusts`・`permission`）は本物を使い、通信だけを差し替える。"""

    __setattr__ = object.__setattr__  # frozen の本物に、テストの値を持たせる

    def __init__(self, rows: list[dict[str, Any]], visibility: str = "PUBLIC"):
        super().__init__("o/r", github.client("t", transport=httpx.MockTransport(lambda _request: httpx.Response(500))))
        self.rows, self.visibility = rows, visibility
        self.read: list[str] = []

    def visibilities(self, repos: Any) -> dict[str, str]:
        return {r: self.visibility for r in repos}

    def viewer(self) -> github.Viewer:
        return github.Viewer("me", ME)

    def pages(self, path: str, query: Any = None) -> list[dict[str, Any]]:
        self.read.append(path)
        return self.rows

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None, headers: Any = None) -> Any:
        if method == "POST":
            return {"number": 900, "html_url": "https://github.com/o/r/issues/900", "assignees": [{"login": "me"}]}
        login = path.split("/")[-2]
        return {"permission": {"owner": "admin", "repo-admin": "admin", "writer": "write", "reader": "read"}.get(login, "none")}


def world_of(monkeypatch: pytest.MonkeyPatch, hub: Hub) -> world_mod.World:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    monkeypatch.setattr(world, "assignee", lambda main: "all")  # 担当者の絞り（既定）は test_queue_assignee.py が見る
    return world


@pytest.mark.parametrize("visibility", ["PUBLIC", "PRIVATE"])
def test_範囲を読めたら_作成した人で絞らず_計画に_all_が入る(monkeypatch: pytest.MonkeyPatch, visibility: str) -> None:
    hub = Hub([row(1, "writer", "MEMBER"), row(4, "outsider", "NONE", ("ndf: go",))], visibility)
    entry = shape.new_entry()
    assert (entry[AUTHORS], shape.outside_scope(entry, [1, 4])) == (None, {1, 4})  # まだ読めていない間は何も流さない
    ticket_target.copy_scope(entry, world_of(monkeypatch, hub).in_scope(MAIN, None))
    assert (entry[AUTHORS], shape.outside_scope(entry, [1, 4])) == ("all", set())
    assert hub.read == []


def test_人が決めた範囲は_作成した人によらず当てる(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [row(1, "writer", "MEMBER", ("now",)), row(2, "writer", "MEMBER"), row(3, "outsider", "NONE", ("now",))]
    got = world_of(monkeypatch, Hub(rows)).in_scope(MAIN, {"kind": "label", "name": "now"})
    assert got == authors.Inside([1, 3], {"scope": [2]})


class Public(Fake):
    """範囲の読み取りだけ本物を使う、公開リポジトリの外の口。人が決めた範囲は、ラベル `now` である。"""

    def __init__(self, answers: list[dict[str, Any]], hub: Hub):
        super().__init__(answers, concurrency=5)
        self.hub = hub
        self.scopes[MAIN] = {"kind": "label", "name": "now"}
        self.named: list[list[int]] = []  # 判断の材料に載った、人が名指しした Issue

    def in_scope(self, main: str, scope: Any) -> authors.Inside:
        return authors.read_inside(lambda: self.hub.rows, scope)

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        self.named.append(entry["named"])
        self.outside_why = {k: entry.get(k) for k in world_mod.PLAN_KEYS}["outside_why"]  # 本物の材料と同じ写し方
        return super().materials(main, entry, looked, wishes)

    def launched(self) -> list[int]:
        return [c[1] for c in self.calls if c[0] == "launch"]


def test_範囲の外の_Issue_は判断の_AI_が選んでも流さず閉じず_状態に件数と理由が出る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(status, "stopping_runs", lambda *_args: 0)
    monkeypatch.setattr(status, "running_facts", lambda *_args: {"reason": {}, "merge_phase": {}})
    hub = Hub([row(1, "writer", "MEMBER", ("now",)), row(4, "writer", "MEMBER")])
    world = Public([answer(queue=[4, 1], close=[{"issue": 4, "why": "done", "evidence": "e"}])], hub)
    state = plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [1]
    assert not any(c[0] == "close" for c in world.calls)
    assert "#4" in state["judgments"][0]["errors"][0]
    assert world.outside_why == {"scope": [4]}
    assert authors.WHYS["scope"] in state["judgments"][0]["errors"][0]
    shown = status.state_result("queue", tmp_path, None)
    assert (shown["metrics"]["repos"][0]["authors"], shown["metrics"]["repos"][0]["outside"]) == ("all", 1)
    assert shown["metrics"]["repos"][0]["outside_why"] == {"scope": [4]}
    assert f"{authors.WHYS['scope']}: 1 件" in shown["summary"]
    assert "流さない Issue が 1 件" in shown["summary"]


def test_要望で名指しした範囲の外の_Issue_は次の判断でキューに入り_本文が変わっても止まっても流れる(tmp_path: Path) -> None:
    hub = Hub([row(1, "writer", "MEMBER", ("now",)), row(4, "writer", "MEMBER"), row(5, "writer", "MEMBER")])
    world = Public([answer(queue=[1]), answer(queue=[4, 5]), answer(queue=[4])], hub)
    plan.turn(tmp_path, world, [MAIN])
    world.concurrency = 1  # スロットが埋まっている
    entry = _turn_with_wish(tmp_path, world, "#4 を計画へ加えて流す")["repos"][MAIN]
    assert (entry["queue"], entry["named"]) == ([4], [4])  # 名指ししていない 5 は入らない
    assert world.launched() == [1]
    hub.rows[1]["body"] = "書き直した"
    world.states[1] = ("done", None, None)  # 要望の無い次の周で、空いたスロットに流れる
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (world.launched(), entry["outside_why"]) == ([1, 4], {"scope": [5]})
    world.states[4] = ("stopped", "implement", "落ちた")
    plan.turn(tmp_path, world)
    assert world.launched() == [1, 4, 4]
    assert world.named == [[], [4], [4]]


def test_要望に挙がっても流すと決めなかった範囲の外の_Issue_は_次の判断では範囲の外に戻る(tmp_path: Path) -> None:
    world = Public([answer(), answer(), answer(queue=[4])], Hub([row(4, "outsider", "NONE")]))
    plan.turn(tmp_path, world, [MAIN])
    assert _turn_with_wish(tmp_path, world, "#4 はやらない")["repos"][MAIN]["named"] == []
    state = _turn_with_wish(tmp_path, world, "急いで進める")
    assert world.launched() == []
    assert "#4" in state["judgments"][-1]["errors"][0]


def test_判断の間に範囲から外れた_Issue_は起動の直前の読み直しで流さない(tmp_path: Path) -> None:
    hub = Hub([row(4, "writer", "MEMBER", ("now",))])

    class Edited(Public):
        def judge(self, main: str, materials: Any, prior: Any = None) -> tuple[dict[str, Any], Any]:
            hub.rows = [row(4, "writer", "MEMBER")]
            return super().judge(main, materials)

    world = Edited([answer(queue=[4])], hub)
    plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == []


def test_範囲を一度も読めていなければ流さない() -> None:
    assert shape.outside_scope(shape.new_entry(), [1]) == {1}


@pytest.mark.parametrize("visibility", ["PUBLIC", "PRIVATE"])
def test_まとめ用の_Issue_は_本人が作成したものだけを使い_ほかの人の同じ題では新しく作成する(
    monkeypatch: pytest.MonkeyPatch, visibility: str
) -> None:
    others = [
        row(3, "owner", "OWNER", title="t"),  # 本人でなければ、書き込み権限のあるメンバーでも使わない
        row(4, "outsider", "NONE", ("ndf: go",), title="t"),
        row(5, "ghost", "NONE", title="t", user=None),  # 作成した人が退会していて読めない
    ]
    own = row(6, "ndf-app[bot]", "NONE", user_id=ME, title="t")
    assert world_of(monkeypatch, Hub(others, visibility)).umbrella(MAIN, "t", "b") == 900
    assert world_of(monkeypatch, Hub([*others, own], visibility)).umbrella(MAIN, "t", "b") == 6


def test_本人を読めなければ使い回さない(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = Hub([row(4, "someone", "NONE", user_id=0, title="t")])
    monkeypatch.setattr(hub, "viewer", lambda: github.Viewer("", 0))
    assert world_of(monkeypatch, hub).umbrella(MAIN, "t", "b") == 900


@pytest.mark.parametrize(
    ("login", "title", "used"),
    [("github-actions[bot]", "t", 4), ("outsider", "t", 900), ("writer", "t", 900), ("github-actions[bot]", "別の題", 900)],
)
def test_落ちた定期の回の_Issue_は_ワークフローが同じ題で作成したものがあれば重ねて起票しない(
    monkeypatch: pytest.MonkeyPatch, login: str, title: str, used: int
) -> None:
    hub = Hub([row(4, login, "NONE", title=title)])
    assert world_of(monkeypatch, hub).notice(MAIN, "t", "b") == used


def test_起票の前に開いた一覧から探すものも_本人が作成した_Issue_だけを数える(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [row(4, "writer", "MEMBER", title="見出し a"), row(6, "me", "OWNER", user_id=ME, title="見出し b")]
    assert world_of(monkeypatch, Hub(rows)).titled_all(MAIN, "見出し") == {6: "見出し b"}


def test_判断の材料に作成者とリポジトリとの関係が載る() -> None:
    (item,), _verifying, _foreign = world_mod.judge_materials.open_issues([row(4, "outsider", "NONE")], [])
    assert (item["author"], item["author_association"]) == ("outsider", "NONE")


def _written(folder: Path, queue: dict[str, Any]) -> str:
    git_sandbox.sh(folder, "init", "-q")
    path = folder / ".ndf" / "release.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"version": ndf_settings.READABLE_VERSION, "queue": queue}), encoding="utf-8")
    return str(folder)


@pytest.mark.parametrize("left", [{"authors": "all"}, {"go_label": "ndf: go"}, {"authors": "だれか", "go_label": 1}])
def test_無くした設定が残っていても止まらず_名前を_1_度だけ知らせて_ほかの値を使う(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    left: dict[str, Any],
) -> None:
    main = _written(tmp_path, {**left, "changed_lines": 7})
    world = world_mod.World(1)
    assert [world.limits(main), world.limits(main)] == [{**ndf_settings.QUEUE_DEFAULTS, "changed_lines": 7}] * 2
    said = capsys.readouterr().err
    assert all(said.count(f"queue.{key}") == 1 for key in left) and said.count("使わない設定") == 1
    assert not set(left) & set(ndf_settings.QUEUE_DEFAULTS)


def test_無くした設定が無ければ何も知らせない(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    world_mod.World(1).limits(_written(tmp_path, {"changed_lines": 7}))
    assert capsys.readouterr().err == ""


def test_設定の起点の値は正の数だけを受ける(tmp_path: Path) -> None:
    raw = {"version": ndf_settings.READABLE_VERSION, "queue": {"changed_lines": "1"}}
    with pytest.raises(ndf_settings.NdfSettingsError):
        ndf_settings._parse(raw, tmp_path)


def test_やめた設定_trusted_authors_は知らないキーとして断る(tmp_path: Path) -> None:
    raw = {"version": ndf_settings.READABLE_VERSION, "queue": {"trusted_authors": ["github-actions[bot]"]}}
    with pytest.raises(ndf_settings.NdfSettingsError, match="unknown_key.*trusted_authors"):
        ndf_settings._parse(raw, tmp_path)


def test_確かめの_Issue_は同じ題の閉じた_Issue_を使わず新しく起票し_開いていれば使う(monkeypatch: pytest.MonkeyPatch) -> None:
    title = verify_plan.verify_issue_title("ci")
    rows = [{"issue": 1, "text": "check: ci: 通る", "environment": "ci", "what": "通る"}]
    closed, opened = (
        row(1313, "ndf-app[bot]", "NONE", user_id=ME, title=title, state="closed"),
        row(7, "ndf-app[bot]", "NONE", user_id=ME, title=title, state="open"),
    )
    assert world_of(monkeypatch, Hub([closed])).file_verify(MAIN, "ci", rows) == 900
    assert world_of(monkeypatch, Hub([{**opened, "user": {"login": "writer", "id": 1}}])).file_verify(MAIN, "ci", rows) == 900
    assert world_of(monkeypatch, Hub([closed, opened])).file_verify(MAIN, "ci", rows) == 7


class Patching(Hub):
    """書き換えた Issue の番号と送った値を記録する。"""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        super().__init__(rows)
        self.patched: list[tuple[str, Any]] = []

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None, headers: Any = None) -> Any:
        if method == "PATCH":
            self.patched.append((path, payload))
            return {}
        return super().rest(method, path, payload, params, headers)


def test_確かめの_Issue_は計画の記録にある番号を使い回さず_使い回すときは本文の確かめる行を書き直す(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    title = verify_plan.verify_issue_title("ci")
    rows = [{"issue": 1, "text": "check: ci: 通る", "environment": "ci", "what": "通る"}]
    opened = row(7, "ndf-app[bot]", "NONE", user_id=ME, title=title, state="open", body=verify_plan.verify_issue_text("ci", []))
    hub = Patching([opened])
    assert world_of(monkeypatch, hub).file_verify(MAIN, "ci", rows, {7}) == 900  # 流している #7 は使い回さない（#6923）
    assert hub.patched == []
    assert world_of(monkeypatch, hub).file_verify(MAIN, "ci", rows) == 7
    ((path, payload),) = hub.patched
    assert path.endswith("/issues/7") and verify_plan.verify_issue_rows(payload["body"]) == (
        "ci",
        [{"issue": 1, "text": "check: ci: 通る"}],
    )
