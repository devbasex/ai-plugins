"""`ndf supervisor` の待機中の並び順（#6624）: 人が渡した並び順を判断の AI を通さずに当てはめ、次の判断の後も人が並べた Issue どうしの前後を保ち、
通常の Issue と確かめの Issue の並びのかたより（目安 3 : 2）を測って直す。確かめの Issue も待機中として `--status` に出る。"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from ndf.core import places, settings
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import plan, queue_order, settle, shape, start_waits, status, verify_cycle, verify_plan
from ndf.domains.queue import scope as scope_mod
from ndf.domains.run import release_checks

from .test_queue_cli import _last, repo  # noqa: F401 fixture を持ち込む
from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_verify import ENVIRONMENTS


def _status_queue(capsys: pytest.CaptureFixture[str]) -> list[tuple[str, int]]:
    assert queue_cli.main(["--status"]) == 0
    return [(i["name"], i["position"]) for i in _last(capsys)["items"] if i["result"] == "queued"]


def test_番号の並びを渡すと_AI_を呼ばずにキューの順が変わって_status_の_position_に出て_次の判断の後も人の順が残る(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1, 2, 3]), answer(queue=[1, 2, 3, 9])], concurrency=0)  # 流すスロットが無いので休む
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
    world.calls.clear()
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(folder, world)))
    resting.start()
    monkeypatch.setattr(queue_cli.record, "stop_dbos", lambda: None)  # 同じプロセスで回している計画の DB を閉じない
    assert queue_cli.main(["--order", "#3 7 1"]) == 0
    sent = _last(capsys)
    assert (sent["status"], sent["metrics"]["queue"], sent["metrics"]["ignored"]) == ("ok", [3, 2, 1], [7])  # 今の並びを返す
    deadline = time.monotonic() + 30
    while (shown := _status_queue(capsys)) != [("#3", 1), ("#2", 2), ("#1", 3)] and time.monotonic() < deadline:
        time.sleep(0.2)
    assert shown == [("#3", 1), ("#2", 2), ("#1", 3)]
    assert world.calls == []  # 判断の AI を呼ばない
    assert queue_cli.main(["--ask", "続ける"]) == 0
    resting.join(60)
    assert [c[0] for c in world.calls] == ["judge"]
    assert done[0]["repos"][str(repo)]["queue"] == [3, 2, 1, 9]  # AI は 1・3 の順で返したが、人が並べた 3・1 の前後を保つ


def test_渡す間にキューが変わっても_Issue_は消えず二重にも入らず_足された_Issue_は位置を保つ() -> None:
    entry = shape.new_entry()
    entry["queue"] = [1, 7, 3, 4]  # 人が見ていたのは 1・2・3・4。その間に 2 が始まり、7 が足された
    assert queue_order.set_order(entry, [4, 2, 3, 1, 4]) == [4, 7, 3, 1]
    assert entry[shape.ORDER] == [4, 3, 1]
    state = {**shape.initial(), "repos": {MAIN: entry}}
    plan._absorb(state, {"kind": plan.ORDER, "repo": MAIN, "issues": [3, 4]})
    assert entry["queue"] == [3, 7, 4, 1] and sorted(entry["queue"]) == [1, 3, 4, 7]
    plan._absorb(state, {"kind": plan.ORDER, "repo": "/repo/gone", "issues": [1]})  # 計画に無いリポジトリには当てはめない
    assert "/repo/gone" not in state["repos"]


def _verify_entry(queue: list[int], filed: list[int]) -> dict[str, Any]:
    entry = shape.new_entry()
    entry["queue"], entry[scope_mod.AUTHORS] = queue, scope_mod.ALL
    runs = [
        {"issue": n, "environment": "trial-session", "rows": [], "state": verify_cycle.QUEUED, "retry_at": None, "tries": 0} for n in filed
    ]
    entry[shape.VERIFY] = {**verify_cycle.new_verify(), "enabled": True, "envs": ENVIRONMENTS, "runs": runs}
    return entry


def test_人が並べた_Issue_どうしの前後は次の判断の後も変わらず_要望が挙げた_Issue_は新しい方に従う() -> None:
    entry = shape.new_entry()
    entry["queue"], entry[scope_mod.AUTHORS] = [1, 2, 3, 4], scope_mod.ALL
    queue_order.set_order(entry, [4, 3, 1])
    assert entry["queue"] == [4, 2, 3, 1]
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[1, 5, 2, 3, 4])}, [])
    assert entry["queue"] == [4, 5, 2, 3, 1]  # AI は 5 を間に入れてよいが、4・3・1 の前後は変わらない
    wish = {"kind": "request", "repo": MAIN, "text": "#1 を先に", "at": "2026-12-20T00:00:00Z"}
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[1, 4, 5, 2, 3])}, [wish])
    assert entry["queue"] == [1, 4, 5, 2, 3] and entry[shape.ORDER] == [1, 4, 3]  # 後から頼んだ #1 は要望に従う


def test_通常の_Issue_と確かめの_Issue_のかたよりを測り_AI_の並べ方が大きく外れればどちらも後回しにされ続けない() -> None:
    normal, checks = [1, 2, 3, 4, 5, 6], [201, 202, 203, 204]
    skewed = queue_order.mix([*normal, *checks], set(checks))
    assert (skewed["head_verify"], skewed["want_verify"], skewed["skewed"]) == (0, 2, True)
    assert queue_order.mix([1, 201, 2, 3, 202, 4], set(checks))["skewed"] is False  # 3 : 2 の目安どおり
    assert queue_order.mix([201, 202, 203], set(checks))["skewed"] is False  # 片方しか無ければ、ある方で埋める
    entry = _verify_entry([*normal, *checks], checks)
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[*normal, *checks])}, [])
    assert entry["queue"][:5] == [1, 201, 2, 3, 202]  # 確かめを後回しにし続けない
    entry = _verify_entry([*checks, *normal], checks)
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[*checks, *normal])}, [])
    assert entry["queue"][:5] == [1, 201, 2, 3, 202]  # 通常の Issue も後回しにし続けない
    entry = _verify_entry([*normal, *checks], checks)
    queue_order.set_order(entry, [*normal, *checks])  # 人が決めた順があれば、目安より人の順を採る
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=[*normal, *checks])}, [])
    assert entry["queue"] == [*normal, *checks]


def test_確かめの_Issue_は_queued_の行に_position_付きで出て_環境が_parallel_に達していれば_waits_に出る() -> None:
    entry = _verify_entry([5, 201, 202], [201, 202])
    entry[shape.VERIFY]["runs"].append(
        {"issue": 200, "environment": "trial-session", "rows": [], "state": shape.RUNNING, "retry_at": None, "tries": 0}
    )
    items = {i["name"]: i for i in status._repo_items(MAIN, entry, []) if i["result"] == "queued"}
    assert [(n, i["position"]) for n, i in items.items()] == [("#5", 1), ("#201", 2), ("#202", 3)]
    assert items["#201"]["waits"] == [{"kind": status.ENVIRONMENT, "environment": "trial-session"}]
    assert items["#5"]["waits"] == [{"kind": status.SLOT}]


def test_status_は形のバージョン_1_と廃止の予定の_verify_slots_を保ち_足した並び順と環境の待ちも出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """読み手（nd-factory の nd ランタイム）はバージョン 1 でない出力を読まないので、項目を足してもバージョンを上げない（#6645）。"""
    entry = _verify_entry([5, 201, 202], [201, 202])
    entry[shape.VERIFY]["runs"].append(
        {"issue": 200, "environment": "trial-session", "rows": [], "state": shape.RUNNING, "retry_at": None, "tries": 0}
    )
    state = {**shape.initial(), "repos": {MAIN: entry}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status.places, "resolve", lambda kind, main: tmp_path / kind)
    got = status.state_result("queue", tmp_path, None)
    assert queue_cli.result.emit(got) == 0  # 結果のスキーマに通る
    assert (got["metrics"]["status_version"], got["metrics"]["verify_slots"]) == (1, 0)
    queued = {i["name"]: i for i in got["items"] if i["result"] == "queued"}
    assert [(n, i["position"]) for n, i in queued.items()] == [("#5", 1), ("#201", 2), ("#202", 3)]
    assert queued["#201"]["waits"] == [{"kind": status.ENVIRONMENT, "environment": "trial-session"}]


def test_確かめの_Issue_は待機中も流している間も待つステップも_確かめる元の_Issue_と環境を持ち_普通の_Issue_は持たない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """nd-factory の進捗パネルが、元の Issue から確かめの Issue へたどれるようにする（#6667）。"""
    entry = _verify_entry([5, 201], [201])
    rows = [{"issue": n, "text": f"check: trial-session: {n}", "environment": "trial-session", "what": "x"} for n in (1581, 1223, 1581)]
    entry[shape.VERIFY]["runs"][0]["rows"] = rows
    entry[shape.VERIFY]["runs"] += [
        {"issue": 200, "environment": "ci", "rows": rows[:1], "state": shape.RUNNING, "retry_at": None, "tries": 0},
        {"issue": 199, "environment": "ci", "rows": rows[1:2], "state": shape.WAITING, "retry_at": "2026-12-20T01:00:00+00:00", "tries": 0},
    ]
    entry["running"] = [7]
    state = {**shape.initial(), "repos": {MAIN: entry}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status, "running_facts", lambda _main, _entry: {"reason": {}, "merge_phase": {}})
    monkeypatch.setattr(status.places, "resolve", lambda kind, main: tmp_path / kind)
    got = status.state_result("queue", tmp_path, None)
    assert queue_cli.result.emit(got) == 0  # 足した項目も結果のスキーマに通り、形のバージョンは 1 のまま
    assert got["metrics"]["status_version"] == 1
    items = {i["name"]: i for i in got["items"] if i["kind"] == "issue"}
    shown = {n: (i["result"], i.get("verifies"), i.get("environment")) for n, i in items.items()}
    assert shown["#201"] == ("queued", [1223, 1581], "trial-session")  # 2 つの Issue の行をまとめ、重ねず小さい順
    assert shown["#200"] == ("running", [1581], "ci")
    assert shown["#199"] == ("verifying", [1223], "ci")
    assert {k: v for k, v in shown.items() if k in ("#5", "#7")} == {"#5": ("queued", None, None), "#7": ("running", None, None)}


def _summary_wait(*lines: str) -> dict[str, Any]:
    """バージョンの確認のまとめ #300（元の Issue は #30・#4・#12）の、`lines` を着手の条件に持つ条件待ちの行。"""
    origins = [release_checks.Origin(n, n + 50, [{"kind": "human", "text": f"human: {n} を見る"}]) for n in (30, 4, 12)]
    body = release_checks.checks_body("1.2.4", "is:pr", origins, 1)
    body = body.replace(f"\n\n{release_checks.ORIGINS}", "".join(f"\n- {line}" for line in lines) + f"\n\n{release_checks.ORIGINS}")
    body = body.replace("- human: 12 を見る", "- [x] human: 12 を見る")  # #12 の確認は済んだ
    return start_waits.refreshed_waits([{"number": 300, "updated_at": "t", "body": body}], [])[0]


@pytest.mark.parametrize("state", [verify_cycle.QUEUED, shape.RUNNING, shape.WAITING])
def test_バージョンの確認のまとめは_確認が残る元の_Issue_だけを_verifies_に小さい順で持ち_environment_は持たない(
    state: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """まとめの `check:` の行を確かめの Issue #201 が待つ・流す・待つステップで止める間も、まとめの行に残る（#6720）。"""
    check = "check: ci: 一覧を見る（#2・PR #9）"  # 前のバージョンのまとめから移した行
    entry = _verify_entry([201] if state == verify_cycle.QUEUED else [], [201])
    row = {"issue": 300, "text": check, "environment": "ci", "what": "一覧を見る"}
    entry[shape.VERIFY]["runs"][0] |= {"environment": "ci", "rows": [row], "state": state, "retry_at": "2026-12-20T01:00:00+00:00"}
    entry[shape.WAITS] = [_summary_wait(check, "human: もう一度 30 を見る（#30・PR #80）")]
    current = {**shape.initial(), "repos": {MAIN: entry}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("c", "SUCCESS", 1, current))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status.places, "resolve", lambda kind, main: tmp_path / kind)
    got = status.state_result("queue", tmp_path, None)
    assert queue_cli.result.emit(got) == 0  # 結果のスキーマに通る
    items = {i["name"]: i for i in got["items"]}
    assert items["#300"]["verifies"] == [2, 4, 30]
    assert "environment" not in items["#300"]
    assert (items["#201"]["verifies"], items["#201"]["environment"]) == ([300], "ci")  # 確かめの Issue は今のまま


def test_確かめの_Issue_は起票するとキューの後ろに入り_判断の_AI_が返しても閉じない() -> None:
    entry = _verify_entry([1, 2], [201])
    verify_cycle._sync_queue(entry, entry[shape.VERIFY])
    assert entry["queue"] == [1, 2, 201]
    close = [{"issue": 201, "why": "done", "evidence": "値"}]
    world = Fake([])
    settle.settle_answer(world, MAIN, entry, {"answer": answer(close=close, queue=[201, 1, 2])}, [])
    assert not [c for c in world.calls if c[0] == "close"] and entry["queue"] == [201, 1, 2]


def test_verify_slots_の設定が残っていても_確かめの設定を読めて計画が止まらない(tmp_path: Path) -> None:
    folder = tmp_path / "config" / "ndf" / "settings"
    folder.mkdir(parents=True)
    (folder / "pc.json").write_text(json.dumps({"version": 1, "verify": {"slots": 0}}), encoding="utf-8")
    found = settings.Settings(tmp_path, tmp_path, {"XDG_CONFIG_HOME": str(tmp_path / "config")})
    assert verify_plan.configured(found) == (True, {})
    assert [u.written.value for u in found.unknown()] == ["verify.slots"]  # 知らないキーとして ndf settings に出る
    entry = shape.new_entry()
    entry[shape.VERIFY] = {**verify_cycle.new_verify(), "slots": 2}  # 前の形の計画の値も捨てる
    assert "slots" not in verify_cycle.verify_of(entry)
