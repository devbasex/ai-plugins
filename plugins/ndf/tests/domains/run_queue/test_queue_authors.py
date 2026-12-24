"""`ndf supervisor` の流してよい範囲のうち、Issue の作成者で決まる分: 公開リポジトリでは書き込み権限の無い人の Issue を流さず、
オーナーグループのメンバーが流してよいラベルを付けると流れ、付けた後に本文か題が変わると流れない（#6000・#6134）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import httpx
import pytest
from ndf.adapters import github
from ndf.domains.queue import authors, plan, shape, status, verify_plan
from ndf.domains.queue import world as world_mod
from ndf.domains.release import ndf_settings
from ndf.domains.run import issues, record

from .test_queue_plan import MAIN, Fake, _turn_with_wish, answer

ME = 42  # ndf supervisor の GitHub の token の利用者
T1, T2, T3 = "2026-12-14T01:00:00Z", "2026-12-14T02:00:00Z", "2026-12-14T03:00:00Z"
LIMITS = {"authors": "auto", "go_label": "ndf: go"}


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


def mark(at: str, who: Optional[str] = "owner", label: str = "ndf: go") -> dict[str, Any]:
    return {"at": at, "label": {"name": label}, "actor": who and {"login": who}}


def node(*events: dict[str, Any], edited: Optional[str] = None, renamed: Optional[str] = None) -> dict[str, Any]:
    return {"edited": edited, "labeled": {"nodes": list(events)}, "renamed": {"nodes": [{"at": renamed}] if renamed else []}}


class Hub(github.GitHub):
    """信用の判定（`trusts`・`permission`）は本物を使い、通信だけを差し替える。"""

    __setattr__ = object.__setattr__  # frozen の本物に、テストの値を持たせる

    def __init__(self, rows: list[dict[str, Any]], visibility: str = "PUBLIC", marks: Optional[dict[int, dict[str, Any]]] = None):
        super().__init__("o/r", github.client("t", transport=httpx.MockTransport(lambda _request: httpx.Response(500))))
        self.rows, self.visibility, self.marks = rows, visibility, marks or {}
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
        if path == "/repos/o/r":
            return {"owner": {"login": "o", "type": "Organization"}}
        if path.startswith("/orgs/o/memberships/"):
            return {"role": "admin" if path.endswith("/owner") else "member", "state": "active"}
        login = path.split("/")[-2]
        return {"permission": {"owner": "admin", "repo-admin": "admin", "writer": "write", "reader": "read"}.get(login, "none")}

    def nodes(self, numbers: Any, node: str, fields: str, batch: str = "") -> dict[int, dict]:
        return {n: self.marks[n] for n in numbers}


ROWS = [
    row(1, "owner", "OWNER"),
    row(2, "writer", "MEMBER"),
    row(3, "reader", "COLLABORATOR"),  # 共同作業者でも read だけ
    row(4, "outsider", "NONE"),
    row(5, "past", "CONTRIBUTOR"),
    row(6, "ndf-app[bot]", "NONE", user_id=ME),  # ndf supervisor 自身が GitHub App の token で作成した
    row(7, "dependabot[bot]", "NONE"),
    row(8, "owner", "OWNER", html_url="https://github.com/o/r/pull/8"),
]


def world_of(monkeypatch: pytest.MonkeyPatch, hub: Hub, **limits: Any) -> world_mod.World:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    monkeypatch.setattr(world, "limits", lambda main: {**LIMITS, **limits})
    monkeypatch.setattr(world, "assignee", lambda main: "all")  # 担当者の絞り（既定）は test_queue_assignee.py が見る
    return world


@pytest.mark.parametrize("visibility", ["PUBLIC", "UNKNOWN"])
def test_公開リポジトリでは書き込み権限のある人と_ndf_queue_自身の_Issue_だけが範囲に入り_ほかの_bot_は入らない(
    monkeypatch: pytest.MonkeyPatch, visibility: str
) -> None:
    assert world_of(monkeypatch, Hub(ROWS, visibility)).in_scope(MAIN, None) == authors.Inside(
        "write", [1, 2, 6], {"no_label": [3, 4, 5, 7]}
    )


def test_非公開リポジトリは作成者で絞らず_一覧も読まない(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = Hub(ROWS, "PRIVATE")
    assert world_of(monkeypatch, hub).in_scope(MAIN, None) == authors.Inside("all", [], {})
    assert hub.read == []


def test_設定で公開リポジトリをだれでもに_非公開リポジトリを書き込み権限のある人に変えられる(monkeypatch: pytest.MonkeyPatch) -> None:
    assert world_of(monkeypatch, Hub(ROWS), authors="all").in_scope(MAIN, None) == authors.Inside("all", [], {})
    assert world_of(monkeypatch, Hub(ROWS, "PRIVATE"), authors="write").in_scope(MAIN, None).numbers == [1, 2, 6]


def test_人が決めた範囲と作成者の両方を満たす_Issue_だけが範囲に入る(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [row(1, "writer", "MEMBER", ("now",)), row(2, "writer", "MEMBER"), row(3, "outsider", "NONE", ("now",))]
    got = world_of(monkeypatch, Hub(rows)).in_scope(MAIN, {"kind": "label", "name": "now"})
    assert got == authors.Inside("write", [1], {"scope": [2], "no_label": [3]})


@pytest.mark.parametrize(
    ("found", "why"),
    [
        (node(mark(T2)), None),
        (node(mark(T2), edited=T1), None),  # ラベルより前の変更
        (node(mark(T2), edited=T3), "changed"),
        (node(mark(T2), edited=T2), "changed"),  # 同じ秒は後とみなす
        (node(mark(T1), mark(T3), edited=T2), None),  # 変わった後に付け直した
        (node(mark(T2), renamed=T3), "changed"),
        (node(mark(T2), renamed=T1), None),
        (node(mark(T2, "outsider")), "not_owner"),
        (node(mark(T2, "writer")), "not_owner"),  # 書き込み権限だけの人
        (node(mark(T2, "repo-admin")), "not_owner"),  # リポジトリの admin でも、組織の owner でない
        (node(mark(T1), mark(T2, "writer")), "not_owner"),  # オーナーグループでない人が付け直した
        (node(mark(T2, None)), "not_owner"),
        (node(mark(T2, label="別")), "no_label"),
        ({}, "no_label"),
    ],
)
def test_ラベルはオーナーグループのメンバーが付け_その後に本文も題も変わっていないときだけ効き_効かない理由が残る(
    monkeypatch: pytest.MonkeyPatch, found: dict[str, Any], why: Optional[str]
) -> None:
    hub = Hub([row(4, "github-actions[bot]", "NONE", ("ndf: go",))], marks={4: found})
    assert world_of(monkeypatch, hub).in_scope(MAIN, None) == authors.Inside("write", [] if why else [4], {why: [4]} if why else {})


class Public(Fake):
    """範囲の読み取りだけ本物を使う、公開リポジトリの外の口。"""

    def __init__(self, answers: list[dict[str, Any]], hub: Hub):
        super().__init__(answers, concurrency=5)
        self.hub = hub
        self.named: list[list[int]] = []  # 判断の材料に載った、人が名指しした Issue

    def in_scope(self, main: str, scope: Any) -> authors.Inside:
        return authors.read_inside(self.hub, lambda: self.hub.rows, scope, LIMITS)

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        self.named.append(entry["named"])
        self.outside_why = {k: entry.get(k) for k in world_mod.PLAN_KEYS}["outside_why"]  # 本物の材料と同じ写し方
        return super().materials(main, entry, looked, wishes)

    def launched(self) -> list[int]:
        return [c[1] for c in self.calls if c[0] == "launch"]


def test_外の人の_Issue_は判断の_AI_が選んでも流さず閉じず_状態に件数が出て_ラベルを付けると流れる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(status, "stopping_runs", lambda *_args: 0)
    monkeypatch.setattr(status, "running_facts", lambda *_args: {"reason": {}, "merge_phase": {}})
    hub = Hub([row(1, "writer", "MEMBER"), row(4, "outsider", "NONE")])
    world = Public([answer(queue=[4, 1], close=[{"issue": 4, "why": "done", "evidence": "e"}]), answer(queue=[4])], hub)
    state = plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [1]
    assert not any(c[0] == "close" for c in world.calls)
    assert "#4" in state["judgments"][0]["errors"][0]
    assert world.outside_why == {"no_label": [4]}
    assert authors.WHYS["no_label"] in state["judgments"][0]["errors"][0]
    shown = status.state_result("queue", tmp_path, None)
    assert (shown["metrics"]["repos"][0]["authors"], shown["metrics"]["repos"][0]["outside"]) == ("write", 1)
    assert shown["metrics"]["repos"][0]["outside_why"] == {"no_label": [4]}
    assert f"{authors.WHYS['no_label']}: 1 件" in shown["summary"]
    assert "流さない Issue が 1 件" in shown["summary"]
    hub.rows, hub.marks = [row(1, "writer", "MEMBER"), row(4, "outsider", "NONE", ("ndf: go",))], {4: node(mark(T2))}
    world.states[1] = ("done", None, None)
    plan.turn(tmp_path, world)
    assert world.launched() == [1, 4]


def test_要望で名指しした範囲の外の_Issue_は次の判断でキューに入り_本文が変わっても止まっても流れる(tmp_path: Path) -> None:
    hub = Hub([row(1, "writer", "MEMBER"), row(4, "github-actions[bot]", "NONE"), row(5, "outsider", "NONE")])
    world = Public([answer(queue=[1]), answer(queue=[4, 5]), answer(queue=[4])], hub)
    plan.turn(tmp_path, world, [MAIN])
    world.concurrency = 1  # スロットが埋まっている
    entry = _turn_with_wish(tmp_path, world, "#4 を計画へ加えて流す")["repos"][MAIN]
    assert (entry["queue"], entry["named"]) == ([4], [4])  # 名指ししていない 5 は入らない
    assert world.launched() == [1]
    hub.rows[1]["body"] = "書き直した"
    world.states[1] = ("done", None, None)  # 要望の無い次の周で、空いたスロットに流れる
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (world.launched(), entry["outside_why"]) == ([1, 4], {"no_label": [5]})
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


def test_判断の間に本文が変わった_Issue_は起動の直前の読み直しで流さない(tmp_path: Path) -> None:
    hub = Hub([row(4, "outsider", "NONE", ("ndf: go",))], marks={4: node(mark(T2))})

    class Edited(Public):
        def judge(self, main: str, materials: Any, prior: Any = None) -> tuple[dict[str, Any], Any]:
            hub.marks = {4: node(mark(T2), edited=T3)}
            return super().judge(main, materials)

    world = Edited([answer(queue=[4])], hub)
    plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == []


def test_範囲を一度も読めていなければ流さない() -> None:
    assert shape.outside_scope(shape.new_entry(), [1]) == {1}


def test_まとめ用の_Issue_は外の人が同じ題で作成したものを使わず新しく作成する(monkeypatch: pytest.MonkeyPatch) -> None:
    outside, own = row(4, "outsider", "NONE", title="t"), row(6, "ndf-app[bot]", "NONE", user_id=ME, title="t")
    assert world_of(monkeypatch, Hub([outside])).umbrella(MAIN, "t", "b") == 900
    assert world_of(monkeypatch, Hub([outside, own])).umbrella(MAIN, "t", "b") == 6
    assert world_of(monkeypatch, Hub([outside], "PRIVATE")).umbrella(MAIN, "t", "b") == 4


@pytest.mark.parametrize(
    ("login", "title", "used"),
    [("github-actions[bot]", "t", 4), ("outsider", "t", 900), ("github-actions[bot]", "別の題", 900)],
)
def test_落ちた定期の回の_Issue_は_ワークフローが同じ題で作成したものがあれば重ねて起票しない(
    monkeypatch: pytest.MonkeyPatch, login: str, title: str, used: int
) -> None:
    hub = Hub([row(4, login, "NONE", title=title)])
    assert world_of(monkeypatch, hub).notice(MAIN, "t", "b") == used
    assert world_of(monkeypatch, hub).in_scope(MAIN, None).numbers == []  # 使い回しても、流してよい範囲には入れない


def test_起票は使い回せるかを渡さなければ同じ題の_Issue_を使う() -> None:
    assert issues.GitHubIssues.of(Hub([row(4, "outsider", "NONE", title="t")])).file("t", "b", "").endswith("/4")


def test_判断の材料に作成者とリポジトリとの関係が載る() -> None:
    (item,), _verifying, _foreign = world_mod.judge_materials.open_issues([row(4, "outsider", "NONE")], [])
    assert (item["author"], item["author_association"]) == ("outsider", "NONE")


@pytest.mark.parametrize(
    "bad",
    [
        {"authors": "だれか"},
        {"authors": []},
        {"go_label": ""},
        {"go_label": 1},
        {"changed_lines": "1"},
    ],
)
def test_設定は作成者の絞り方とラベルの名前を読み_違う値を断る(tmp_path: Path, bad: dict[str, Any]) -> None:
    good = ndf_settings._parse({"version": ndf_settings.READABLE_VERSION, "queue": {"authors": "all"}}, tmp_path).queue
    assert (good["authors"], good["go_label"]) == ("all", "ndf: go")
    with pytest.raises(ndf_settings.NdfSettingsError):
        ndf_settings._parse(json.loads(json.dumps({"version": ndf_settings.READABLE_VERSION, "queue": bad})), tmp_path)


def test_やめた設定_trusted_authors_は知らないキーとして断る(tmp_path: Path) -> None:
    raw = {"version": ndf_settings.READABLE_VERSION, "queue": {"trusted_authors": ["github-actions[bot]"]}}
    with pytest.raises(ndf_settings.NdfSettingsError, match="unknown_key.*trusted_authors"):
        ndf_settings._parse(raw, tmp_path)


def test_確かめの_Issue_は同じ題の閉じた_Issue_を使わず新しく起票し_開いていれば使う(monkeypatch: pytest.MonkeyPatch) -> None:
    title = verify_plan.verify_issue_title("ci")
    rows = [{"issue": 1, "text": "check: ci: 通る", "environment": "ci", "what": "通る"}]
    closed, opened = (
        row(1313, "ndf-app[bot]", "NONE", title=title, state="closed"),
        row(7, "ndf-app[bot]", "NONE", title=title, state="open"),
    )
    assert world_of(monkeypatch, Hub([closed])).file_verify(MAIN, "ci", rows) == 900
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
    opened = row(7, "ndf-app[bot]", "NONE", title=title, state="open", body=verify_plan.verify_issue_text("ci", []))
    hub = Patching([opened])
    assert world_of(monkeypatch, hub).file_verify(MAIN, "ci", rows, {7}) == 900  # 流している #7 は使い回さない（#6923）
    assert hub.patched == []
    assert world_of(monkeypatch, hub).file_verify(MAIN, "ci", rows) == 7
    ((path, payload),) = hub.patched
    assert path.endswith("/issues/7") and verify_plan.verify_issue_rows(payload["body"]) == (
        "ci",
        [{"issue": 1, "text": "check: ci: 通る"}],
    )
