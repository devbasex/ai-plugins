"""見つけた範囲外の Issue をオーガナイザーへ届ける（#7568）: 計画の事象になり、`--wait` と `--status` に出て、Issue は作られない。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from ndf import contracts
from ndf.checks import spec_model
from ndf.domains.hooks import out_of_scope
from ndf.domains.queue import events, plan, status, wait
from ndf.domains.queue import world as world_mod
from ndf.domains.run import record

from .test_queue_plan import Fake, answer

FOUND = {"what": "古い設定の読み方が残る", "where": "a.py:3", "why": "この Issue は画面だけを直す", "action": "起票する"}
LINE = "起票する: 古い設定の読み方が残る（見つけた場所: a.py:3。範囲外とした理由: この Issue は画面だけを直す）"


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture
def main(tmp_path: Path) -> Path:
    (tmp_path / "main/.ndf").mkdir(parents=True)
    return tmp_path / "main"


def _told(state: dict[str, Any]) -> list[tuple[str, str]]:
    return [(e["name"], e["reason"]) for e in events.out_of_scope_events(state)]


def _choose(main: Path, on: bool) -> None:
    (main / ".ndf/settings.json").write_text(json.dumps({"version": 1, "queue": {"judge_out_of_scope": on}}), encoding="utf-8")


@pytest.mark.parametrize("ended", [("done", None, None), ("stopped", "check", "検査が落ちた")])
def test_ワーカーが見つけたものは_実行が終わると_1_回だけ待ちの報告と状態に載る(tmp_path: Path, main: Path, ended: Any) -> None:
    world = Fake([answer(queue=[1]), answer(queue=[1]), answer()])
    world.found_outside = lambda _main, numbers: {n: [FOUND] for n in numbers}
    state = plan.turn(tmp_path, world, [str(main)])
    assert _told(state) == []  # まだ流している
    world.states[1] = ended
    state = plan.turn(tmp_path, world)
    assert _told(state) == [("#1", LINE)]
    state = plan.turn(tmp_path, world)  # 流し直しで同じ記録を読んでも重ねない
    assert _told(state) == [("#1", LINE)]
    seen = wait.Seen(state, events.events_of(state), 0, events.last_number(state), wait.TIMEOUT)
    waited = wait.wait_result("supervisor", seen)
    shown = {"kind": "issue", "name": "#1", "repo": str(main), "result": "out_of_scope", "reason": LINE}
    assert shown in waited["items"] and "範囲外の不具合か改善を見つけた" in waited["summary"]
    stated = status.state_result("supervisor", tmp_path, None)
    assert shown in stated["items"]
    for got in (waited, stated):
        spec_model.result_validator("supervisor").validate(got)
    assert not [c for c in world.calls if c[0] == "umbrella"]


@pytest.mark.parametrize("on", [True, False])
def test_計画に使う判断が見つけたものは_設定で入れると選んだときだけ届き_Issue_を作らない(tmp_path: Path, main: Path, on: bool) -> None:
    _choose(main, on)
    world = Fake([answer(out_of_scope=[FOUND])])
    state = plan.turn(tmp_path, world, [str(main)])
    assert _told(state) == ([(events.JUDGE_NAME, LINE)] if on else [])
    assert [c[0] for c in world.calls] == ["judge"]  # 起票もほかの操作もしない


def test_判断の呼び出しだけでは届かない(tmp_path: Path, main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """比べるための呼び出しは `World.judge` の回答を計画へ写さないので、挙げたものは計画の事象にならない。"""
    from types import SimpleNamespace

    _choose(main, True)
    before = plan.turn(tmp_path, Fake([answer()]), [str(main)])
    world = world_mod.World(1)
    called = SimpleNamespace(answer=answer(out_of_scope=[FOUND]), spent=None, talk=None)
    monkeypatch.setattr(world_mod, "Outside", lambda *_a: SimpleNamespace(decide_talk=lambda *_b: called))
    monkeypatch.setattr(world, "_git", lambda _main: SimpleNamespace(remote_repo=lambda: "o/r"))
    assert world.judge(str(main), {"repo": "o/r"})[0][out_of_scope.KEY] == [FOUND]
    found = plan.last_cycle(tmp_path)
    assert found is not None and _told(found.data) == _told(before) == []


def test_レフェリーの回答の形に_見つけた場所と理由を書く所がある() -> None:
    schema = contracts.load_schema("workflow/queue/judge.schema.json")
    jsonschema.validate(answer(out_of_scope=[FOUND]), schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(answer(out_of_scope=[{k: v for k, v in FOUND.items() if k != "where"}]), schema)


def test_ndf_run_の記録から_見つけたもののある_Issue_だけを読む(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda _main: tmp_path)
    kept = {1: {out_of_scope.KEY: [FOUND]}, 2: {}, 3: {out_of_scope.KEY: [FOUND]}}
    monkeypatch.setattr(record, "read_all", lambda _folder, numbers=None: {n: kept[n] for n in (kept if numbers is None else numbers)})
    assert world.found_outside("m", [1, 2]) == {1: [FOUND]}
    assert world.found_outside("m", []) == {}
