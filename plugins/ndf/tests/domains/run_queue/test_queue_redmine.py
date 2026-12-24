"""Issue の管理先が Redmine のリポジトリの `ndf supervisor`（#6347）: 計画の材料・流してよい範囲・人の作業待ち・着手の条件・承認の前に
マージしないマーカー・閉じる・起票を、GitHub の Issue でなく Redmine のチケットで、GitHub と同じ口のまま扱う。偽の redmine-cli で流す。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from ndf.domains.queue import authors, shape, start_waits
from tickets_world import joined

from .test_queue_open_list import Hub, world_of


def test_チケットの一覧から計画の材料を作り_範囲_人の作業待ち_着手の条件_承認_閉じる_起票を扱い_GitHub_の_Issue_を読まない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path / "main")], check=True)  # 本文の書き換えのロックはリポジトリの保存先に置く
    w = joined(tmp_path, monkeypatch)
    w.fake.add(7, subject="絞り込み", description="本文 7", fixed_version=3, fixed_version_name="今")
    w.fake.add(8, subject="並べ替え", description="本文 8")
    w.fake.add(9, subject="済み", status=5)
    hub = Hub([])
    world = world_of(monkeypatch, tmp_path, hub)
    main = str(w.main)

    world.fresh_issues()
    assert world.in_scope(main, {"kind": "milestone", "name": "今"}) == authors.Inside("all", [7], {"scope": [8]})
    entry = {**shape.new_entry(), "scope": None, "authors": "all", "in_scope": [], "last": None, shape.STOCKTAKE_AT: None}
    got = world.materials(main, entry, {"reasons": [], "metrics": None}, [])
    assert [(i["number"], i["milestone"]) for i in got["issues"]] == [(7, "今"), (8, None)]
    assert (world.blocked(main), world.parents(main)) == ([], [])

    before = world.wait_for_people(main, 8, "利用者に画面を見せる")
    waits = start_waits.refreshed_waits(world.waiting_rows(main), [])
    assert before is None and [(r["issue"], [c["text"] for c in r["awaiting"]]) for r in waits] == [(8, ["human: 利用者に画面を見せる"])]
    world.unlabel_waiting(main, 8)
    assert world.waiting_rows(main) == []

    closed, counts = world.condition_states(main, [(None, 9), (None, 7)], [])
    assert (closed, counts) == ({(None, 9): True, (None, 7): False}, {})

    world.require_approval(main, 7)
    assert world._issues(main).approval_required(7)

    world.close(main, 8, "重複", "#7 と同じ")
    assert w.fake.issues[8]["status_id"] == 5 and world.issue_closed(main, 8)
    assert world.reopen(main, 8) and w.fake.issues[8]["status_id"] == 2

    number = world.umbrella(main, "まとめ", "本文")
    assert w.fake.issues[number]["subject"] == "まとめ" and world.umbrella(main, "まとめ", "本文") == number  # 同じ題を 2 度起票しない
    assert w.fake.issues[world.umbrella(main, "別のまとめ", "本文")]["subject"] == "別のまとめ"  # 題が違えば別に起票する
    assert hub.listed == []  # GitHub の Issue の一覧は読まない
