"""Issue の管理先が Redmine のリポジトリの、課題発見（`ndf discover`）とバージョンの確認のまとめ（`release_checks`）（#6871）: 目印の付いたチケットを
Redmine で探して起票し、GitHub の Issue は読み書きしない。偽の redmine-cli で流す。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import httpx
import pytest
from ndf.adapters import github
from ndf.core import tracker
from ndf.domains.queue import discover_run
from ndf.domains.run import discovered, gate, issues_redmine, leftover, release_checks, start_conditions, trackers
from tickets_world import World, joined

GATE = "is:pr is:merged head:release/v1.2.4"
REJECTED = 6


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    subprocess.run(["git", "init", "-q", str(tmp_path / "main")], check=True)  # 本文の書き換えのロックはリポジトリの保存先に置く
    return joined(tmp_path, monkeypatch)


def _hub() -> github.GitHub:
    """どの要求でも落ちる GitHub（Issue を読み書きしないことを確かめる）。"""

    def refuse(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"GitHub へ送った: {request.method} {request.url}")

    return github.GitHub("o/r", github.client(auth="t", transport=httpx.MockTransport(refuse)))


def _tracker(world: World) -> trackers.Tracker:
    return trackers.open_tracker(world.main, _hub, "o/r")


def _discover(world: World) -> discover_run.RealOutside:
    outside = discover_run.RealOutside(world.main)
    outside._hub = _hub()
    return outside


def _found(key: str, aspect: str = "不具合") -> str:
    return f"本文\n\n{discovered.HEADING.format(name=aspect)}\n\n- 根拠\n\n{discover_run.MARK.format(key=key)}\n"


def test_課題発見は_Redmine_に起票し_開いたものとやらないで閉じたものを重複の照らしに出し_観点ごとに数える(world: World) -> None:
    outside = _discover(world)
    assert outside.ref(5) == "#R5"
    opened = outside.file("課題発見: 開いた", _found("k1"), ["human: 作るなら開発者が選ぶ"])
    refused = outside.file("課題発見: やらない", _found("k2"), [])
    done = outside.file("課題発見: 直した", _found("k3"), [])
    world.fake.add(7, description=_found("k4"))  # 目印の無いチケットは数えない
    world.fake.issues[refused]["status_id"] = REJECTED
    _tracker(world).close(done, "直した")

    got = {(m["number"], m["key"], m["state"]) for m in _discover(world).marked()}
    assert got == {(opened, "k1", discover_run.OPEN), (refused, "k2", discover_run.NOT_PLANNED)}
    bug = next(r for r in outside.counts() if r["aspect"] == "bug")
    assert (bug["completed"], bug["not_planned"], bug["open"], bug["total"]) == (1, 1, 1, 3)
    assert [r["number"] for r in _tracker(world).waiting_rows()] == [opened]


def test_Redmine_を読めない課題発見の回は_AI_を呼ばずに理由を残して終える(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = _discover(world)
    monkeypatch.setattr(issues_redmine.read.redmine, "available", lambda: False)
    monkeypatch.setattr(outside, "look", lambda *_a: pytest.fail("AI を呼んだ"))
    got = discover_run.discover(tmp_path / "log", outside, ["bug"], None, "human", discover_run.discover_budget())
    assert "RedmineError" in got["metrics"]["discover"]["errors"][0]


def _waiting(world: World, number: int, *rows: str) -> None:
    world.fake.add(number, description="人の文")
    _tracker(world).wait_on(number, rows)


def test_バージョンの確認は_チケットから分けて_Redmine_に起票し_リリースで元のチケットだけを閉じる(world: World) -> None:
    issues = _tracker(world)
    _waiting(world, 3, "human: 画面を見る")
    _waiting(world, 4, "check: device: 実機で起動する", "human: 起動を見る")
    pulls = {5: "変更\n\nRefs #R3\n", 6: "変更\n\nRefs #4\n"}  # `#4` は GitHub の番号で、チケットではない
    (old,) = release_checks.gather_into(issues, "1.2.3", GATE, pulls)
    assert release_checks.gather_into(issues, "1.2.3", GATE, pulls) == []
    assert [r["number"] for r in issues.waiting_rows()] == [3, 4, old]
    rows = [c["text"] for c in start_conditions.read_conditions(issues.body(old))]
    assert rows == [f"count: `{GATE}` >= 1", "human: 画面を見る（#R3・PR #5）"]
    assert "残り 1 件" in release_checks.confirmations_note(issues, "1.2.3")
    release_checks.move_on_release(issues, "1.2.3")

    pulls = {6: "変更\n\nRefs redmine#4\n"}
    device, human = release_checks.gather_into(issues, "1.2.4", GATE, pulls)
    assert release_checks.gather_into(issues, "1.2.4", GATE, pulls) == []
    for _ in range(2):  # もう一度実行しても 1 回と同じ
        release_checks.move_on_release(issues, "1.2.4")
    assert [issues.is_closed(n) for n in (3, 4, old, device, human)] == [True, True, False, False, False]
    assert f"#R{device}" in "".join(j["notes"] for j in world.fake.issues[4]["journals"])
    body = issues.body(device)
    rows = [c["text"] for c in start_conditions.read_conditions(body)]
    assert "check: device: 実機で起動する（#R4・PR #6）" in rows and release_checks.row_origins(rows) == [4]
    assert release_checks.MARK in body and release_checks.origin_numbers(body) == [4]


def test_同じ起票を送り直しても増えず_同じ題で本文の違う再発は新しいチケットになる(world: World) -> None:
    issues = _tracker(world)
    first = issues.create("課題発見: 遅い", "1 回目", [discovered.LABEL])["number"]
    assert issues.create("課題発見: 遅い", "1 回目", [discovered.LABEL])["number"] == first
    assert issues.create("課題発見: 遅い", "再発", [discovered.LABEL])["number"] != first


@pytest.mark.parametrize("ref", ["#R3", "redmine#3", "R#3"])
def test_PR_が閉じるチケットは_Redmine_の参照で読み_満たせなかった条件を残す_PR_は閉じるとしない(world: World, ref: str) -> None:
    issues = _tracker(world)
    assert issues.closing_numbers(f"Closes #9\n\nRefs {ref}\n") == [3]
    note = leftover.pull_note({"unmet": ["human: 見る"], "unmet_code": False})
    assert issues.closing_numbers(f"{note}\n\nRefs {ref}\n") == []


def test_待つ相手がこのリポジトリのチケットなら_開閉を_Redmine_で読む(world: World) -> None:
    world.fake.add(3)
    world.fake.add(4, status=5)
    got = _tracker(world).hold_states([("o/r", 3), ("o/r", 4)])
    assert got == {("o/r", 3): {"closed": False, "started": False}, ("o/r", 4): {"closed": True, "started": True}}


def test_前に_番号だけで書いたまとめの行からも_元のチケットを拾う() -> None:
    assert release_checks.origin_numbers(f"{release_checks.ORIGINS}\n\n- #3（PR #5）\n- #R4（PR #6）\n") == [3, 4]
    assert release_checks.row_origins(["human: 見る（#3・PR #5）", "human: 見る（redmine#4・PR #6）"]) == [3, 4]


@pytest.mark.parametrize(("primary", "shown"), [("redmine", "#R3"), ("github", "#3")])
def test_クラウド検証環境の証跡は_管理先の書き方の番号で出る(world: World, primary: str, shown: str) -> None:
    ref = _tracker(world).ref if primary == "redmine" else tracker.issue_ref
    rows = gate.staging_rows([{"number": 3, "body": "## 着手の条件\n\n- check: qa: 一覧を見る\n"}], ref)
    assert rows.left == [f"{shown}: check: qa: 一覧を見る"]
