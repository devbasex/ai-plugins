"""`ndf supervisor` が空きスロットとキューを持つのに Issue を始めないときは、いつも `--status` の `waits` に理由を出す（#6795）。
版上げ（`ndf run --release`）が CI・承認・デプロイを待つ間も、空きがあればキューの Issue を始める。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import plan, shape, starts, status
from ndf.domains.queue.scope import ALL, AUTHORS, SCOPE

from .test_queue_plan import Fake, answer


def test_版上げが動いている間も_空きスロットがあればキューの_Issue_を始める(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Fake([answer(queue=[1761, 1762, 1760], release="patch")], concurrency=7)
    monkeypatch.setattr(world, "releasing", lambda main: True)
    plan.turn(tmp_path, world, ["/repo/a"])
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 1761), ("launch", 1762), ("launch", 1760)]
    assert not any(c[0] == "release" for c in world.calls)  # 動いている版上げの 2 本目は起動しない


NOW = datetime.now(timezone.utc).isoformat()


@pytest.mark.parametrize(
    ("over", "kinds"),
    [
        ({"leaving": True}, ["leaving"]),
        ({shape.DISK: "作業場所の空きが 1 GB を下回った"}, ["disk"]),
        ({shape.CHECKS_BUSY: "検査の待ちが 12 分続いている"}, ["checks_busy"]),
        ({"running": [5, 6], shape.CI_WAITING: [5, 6]}, ["merge_full"]),  # 上限 1 の 2 倍がマージを待つ
        ({SCOPE: "mine", "queue": [1]}, ["outside_scope"]),
        ({"queue": [2, 1], "foreign": [{"issue": 1, "from": "o/other", "at": NOW}]}, ["foreign"]),  # 先に流す #2 が空きを使う
    ],
)
def test_空きスロットとキューがあるのに始めない_Issue_は_waits_に始めない理由を出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, over: dict[str, Any], kinds: list[str]
) -> None:
    main = str(tmp_path)
    state = {**shape.initial(), "concurrency": 1, "repos": {main: {**shape.new_entry(), "queue": [1], AUTHORS: ALL, **over}}}
    assert shape.slots_used(state) < 1  # 空きスロットがある
    assert (main, 1, starts.START) not in starts.plan_starts(state, Fake([], concurrency=1), False)  # それでも #1 は始まらない
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status.places, "resolve", lambda kind, _main: tmp_path / kind)  # `tmp_path` は git のリポジトリでない
    got = status.state_result("queue", tmp_path, None)
    assert queue_cli.result.emit(got) == 0  # 結果のスキーマに通る
    (item,) = [i for i in got["items"] if i["name"] == "#1" and i["result"] == "queued"]
    assert [w["kind"] for w in item["waits"]] == kinds  # スロットの待ち（slot）とは出さない


def test_空きスロットがあり始める_Issue_は_ほかの理由を出さない(tmp_path: Path) -> None:
    main = str(tmp_path)
    state = {**shape.initial(), "concurrency": 1, "repos": {main: {**shape.new_entry(), "queue": [1], AUTHORS: ALL}}}
    assert starts.plan_starts(state, Fake([], concurrency=1), False) == [(main, 1, starts.START)]
    assert status._waiting_reasons(state["repos"][main], 1, []) == [{"kind": "slot"}]
