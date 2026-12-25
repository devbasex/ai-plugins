"""抽出条件（`issues.redmine.filter`。#7178）での読み取り・検索・起票。偽の redmine-cli で確かめる。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import fake_redmine
import pytest
from tickets_world import World, project

from ndf.core.tracker import ConfigError, WriteError
from ndf.domains import tickets
from ndf.domains.backlog import issues_redmine as ir
from ndf.domains.tickets import TicketsContext, cli, read, write

BUG = {"trackers": {"include": [{"id": 1}]}}


def _ctx(world: World, rule: Any) -> TicketsContext:
    project(world.main, filter=rule)
    return world.context()


def _numbers(found: Any) -> list[int]:
    return sorted(int(t.number) for t in found)


def test_対象の一覧は_プロジェクトごとに子を含めるかを決め_ほかの条件で絞る(world: World) -> None:
    world.fake.parents = {21: 20, 31: 30}
    for number, at in ((1, 20), (2, 21), (3, 30), (4, 31), (5, 9)):
        world.fake.add(number, project_id=at, tracker_id=1)
    world.fake.add(6, project_id=20, tracker_id=2)
    rule = {"projects": [{"id": 20, "include_subprojects": True}, {"id": 30, "include_subprojects": False}], **BUG}
    assert _numbers(read.open_targets(_ctx(world, rule))) == [1, 2, 3]


def test_棚卸しの一覧と閉じたチケットは条件に当たるものだけになる(world: World) -> None:
    world.fake.add(1, category_id=3)
    world.fake.add(2, category_id=4)
    world.fake.add(3, category_id=3, status=5, closed_on=fake_redmine.STAMP)
    world.fake.add(4, category_id=4, status=5, closed_on=fake_redmine.STAMP)
    ctx = _ctx(world, {"categories": {"include": [{"id": 3}]}})
    assert [i["number"] for i in ir.open_issues(ctx)] == [1]
    assert [i["number"] for i in ir.closed_since(ctx, "2026-12-01T00:00:00Z")] == [3]


def test_語の条件は_NDF_が書くまとまりを見ない(world: World) -> None:
    world.fake.add(1, "画面を直す", "本文\n" + ir.issue_body.encode_block("## 進行\n- api の見積"))
    ctx = _ctx(world, {"words": {"include": ["画面"], "exclude": ["見積"]}})
    assert _numbers(read.open_targets(ctx)) == [1]


def test_当たるチケットが_1_件も無ければ全部に広げずに止まり_閉じたものだけなら空を返す(world: World) -> None:
    world.fake.add(1, tracker_id=2)
    ctx = _ctx(world, BUG)
    with pytest.raises(ConfigError, match=r"issues\.redmine\.filter に当たるチケットが 1 件も無い"):
        read.open_targets(ctx)
    world.fake.add(2, tracker_id=1, status=5)
    assert read.open_targets(ctx) == []


def test_重複の検索は条件で絞らず_条件のプロジェクトも探す(world: World) -> None:
    world.fake.add(1, "同じ題", tracker_id=2)
    world.fake.add(2, "同じ題", project_id=20)
    found = read.search_all(_ctx(world, {"projects": [{"id": 20, "include_subprojects": False}], **BUG}), "同じ題")
    assert ([r["number"] for r in found.results], found.complete) == ([1, 2], True)


@pytest.mark.parametrize(
    "rule",
    [
        BUG,
        {"categories": {"include": [{"id": 3}, {"id": 4}]}, "versions": {"include": [{"id": 5}]}},
        {"custom_fields": [{"id": 7, "include": [{"value": "web"}]}, {"id": 8, "exclude": [{"value": "x"}]}]},
        {"parents": {"include": [{"id": 100}]}},
        {"projects": [{"id": 9, "include_subprojects": False}], "words": {"include": ["画面"]}},
    ],
)
def test_起票したチケットは条件に当たる(world: World, rule: Any, capsys: pytest.CaptureFixture[str]) -> None:
    ctx = _ctx(world, rule)
    made = ir.create_issue(ctx, "題", "本文\n\n" + ir.issue_body.encode_block("## 進行\n"))
    assert _numbers(read.open_targets(ctx)) == [made.number]
    assert capsys.readouterr().err == ""


def test_値を複数持つカスタムフィールドへの起票も_反映を確かめられる(world: World) -> None:
    ctx = _ctx(world, {"custom_fields": [{"id": 7, "include": [{"value": "web"}]}]})
    render = world.fake.render

    def listed(issue: dict[str, Any]) -> dict[str, Any]:
        out = render(issue)
        return {**out, "custom_fields": [{**f, "value": [f["value"]]} for f in out.get("custom_fields", [])]}

    world.fake.render = listed  # type: ignore[method-assign]
    assert write.create(ctx, {"subject": "題"}, "k").sent


def test_渡された値のために条件に当たらない起票は_送らずに条件の名前を出す(world: World) -> None:
    ctx = _ctx(world, {**BUG, "projects": [{"id": 20, "include_subprojects": False}]})
    with pytest.raises(WriteError) as caught:
        write.create(ctx, {"subject": "題"}, "k", extra={"tracker_id": "2"})
    assert (caught.value.kind, caught.value.fields) == ("filter", ("projects", "trackers"))
    assert world.fake.issues == {}


def test_Redmine_が決めた値で条件から外れた起票は_番号を失わずに知らせる(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    ctx = _ctx(world, {"trackers": {"exclude": [{"id": 2}]}})
    made, create = [], world.fake._create

    def with_default(fields: dict[str, Any]) -> Any:
        made.append(fields)
        return create({"tracker_id": 2, **fields})

    world.fake._create = with_default  # type: ignore[method-assign]
    done = write.create(ctx, {"subject": "題"}, "k")
    assert done.sent and "tracker_id" not in made[0]
    assert f"#R{done.number} は issues.redmine.filter に当たらず" in capsys.readouterr().err


def test_list_は対象だけを出し_親を名指しすれば条件の外の子も出す(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world.fake.add(1, tracker_id=1)
    world.fake.add(2, tracker_id=2, parent=1)
    ctx = _ctx(world, BUG)
    monkeypatch.setattr(cli, "open_context", lambda: ctx)

    def listed(*args: str) -> list[int]:
        assert cli.main(["list", *args]) == 0
        return [i["number"] for i in json.loads(capsys.readouterr().out)["items"]]

    assert listed() == [1] and listed("--parent", "1") == [2]


def test_条件の無い設定は_今までと同じ要求だけを送る(world: World) -> None:
    world.fake.add(1)
    assert [i["number"] for i in ir.open_issues(world.ctx)] == [1]
    made = write.create(world.ctx, {"subject": "題"}, "k")
    lists = [query for method, path, query, _ in world.fake.requests if (method, path) == ("GET", "/issues.json")]
    assert lists == [{"project_id": ["sample"], "status_id": ["open"], "subproject_id": ["!*"], "limit": ["100"], "offset": ["0"]}]
    (body,) = [body for method, _, _, body in world.fake.requests if method == "POST"]
    assert set(body["issue"]) == {"project_id", "subject", "description"} and made.sent


def test_誤った条件では文脈を作らずに止まる(world: World, tmp_path: Path) -> None:
    project(world.main, filter={"trackers": {"include": [{"id": "バグ"}]}})
    with pytest.raises(ConfigError, match=r"issues\.redmine\.filter\.trackers\.include\[0\]\.id"):
        tickets.context_of(world.main)
