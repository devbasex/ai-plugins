"""`ndf supervisor` の判断と観測の取りこぼし（#6235）: 判断が閉じた必須でないチェックの Issue を開き直さない・承認と回答を待つ Issue を閉じない・
流している Issue をまとめない・新しい周の始まりに古い事象を返さない・周の終わり際のメッセージを捨てない。外の口は `test_queue_plan` の偽物を使う。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.core import durable
from ndf.domains.queue import base_guard, plan, settle, shape, wait
from ndf.domains.run import record

from .test_queue_plan import MAIN, MATERIAL, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture(autouse=True)
def _quick_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 0.05 if name == plan.LIMIT else real(name, key))


def _entry(**over: Any) -> dict[str, Any]:
    return {**shape.new_entry(), "authors": "all", **over}  # 範囲でも作成者でも絞らないリポジトリ


def _opened(world: Fake) -> list[tuple[Any, ...]]:
    return [c for c in world.calls if c[0] in ("umbrella", "reopen")]


def test_判断が閉じた必須でないチェックの_Issue_は_同じコミットの失敗が消えてまた見えても開き直さず_新しいコミットでは開き直す() -> None:
    world = Fake([])
    flaky = {"branch": "main", "commit": "c9", "failed": [], "loose": ["issues-stale"]}
    entry = _entry()
    world.red = flaky
    base_guard.guard_repo(world, MAIN, entry)
    assert _opened(world) == [("umbrella", "デフォルトブランチ main の必須でないチェックが落ちている")]
    world.closed.add(900)  # 判断が「直っている」と閉じた
    world.calls.clear()
    for red in (None, flaky, {**flaky, "loose": []}, flaky):  # 定期実行の成否が同じコミットで行き来する
        world.red = red
        base_guard.guard_repo(world, MAIN, entry)
    assert _opened(world) == [] and 900 in world.closed
    world.red = {**flaky, "commit": "c10"}
    base_guard.guard_repo(world, MAIN, entry)
    assert ("reopen", 900) in world.calls  # 新しいコミットでまだ落ちていれば、開き直す（#6094）


def _settle(entry: dict[str, Any], **over: Any) -> tuple[Fake, list[str]]:
    world = Fake([])
    errors = settle.settle_answer(world, MAIN, entry, {"answer": answer(**over)}, [])
    return world, errors


def test_承認と回答を待つ_Issue_は判断が閉じると回答しても閉じない() -> None:
    close = [{"issue": n, "why": "wont_do", "evidence": "必要ない"} for n in (7, 8, 9)]
    entry = _entry(
        approvals=[{"issue": 7, "step": "approve_merge", "question": "q", "approval": dict(MATERIAL)}],
        answers=[{"issue": 8, "approved": True, "reason": None}],
    )
    world, errors = _settle(entry, close=close)
    assert [c[1] for c in world.calls if c[0] == "close"] == [9]
    assert [e for e in errors if "#7" in e or "#8" in e]  # 閉じなかった理由が判断の記録に残る
    assert [a["issue"] for a in entry["approvals"]] == [7] and [a["issue"] for a in entry["answers"]] == [8]


def test_流している_Issue_を含む組はまとめず_ほかの組はまとめる() -> None:
    merge = [
        {"issues": [3, 4], "title": "流しているものを含む", "body": "b", "evidence": "e"},
        {"issues": [5, 6], "title": "まとめ", "body": "b", "evidence": "e"},
    ]
    world, errors = _settle(_entry(running=[3]), queue=[4, 5, 6], merge=merge)
    assert [c for c in world.calls if c[0] == "umbrella"] == [("umbrella", "まとめ")]
    assert [e for e in errors if "#3" in e]


class _Reader:
    """記録の DB の偽物: 周の ID と状態、周ごとに書いた計画（無ければ最初の計画を書く前）。"""

    def __init__(self, cycles: dict[str, tuple[str, Optional[dict[str, Any]]]]):
        self.cycles = cycles

    def __enter__(self) -> _Reader:
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def list_workflows(self, **_kw: Any) -> list[Any]:
        return [type("Row", (), {"workflow_id": w, "status": s}) for w, (s, _d) in self.cycles.items()]

    def get_event(self, workflow_id: str, key: str, timeout_seconds: float) -> Optional[dict[str, Any]]:
        return self.cycles[workflow_id][1]


def test_新しい周が最初の計画を書くまでは_前の周の計画を読み_事象の番号を戻さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = {**shape.initial(), "events": [{"seq": 41, "kind": "done", "name": "#1", "repo": MAIN, "reason": None, "usd": 0}]}
    reader = _Reader({"queue-cycle-1": ("SUCCESS", before), "queue-cycle-2": ("PENDING", None)})
    monkeypatch.setattr(plan.durable, "schema_of", lambda _path: 1)
    monkeypatch.setattr(plan.durable, "records_reader", lambda _url: reader)
    assert plan.last_cycle(tmp_path).workflow_id == "queue-cycle-2"
    assert wait.first_unread(tmp_path) == 41
    seen = wait.wait_events(tmp_path, 41, lambda: False)
    assert (seen.after, seen.found) == (41, [])  # 持ち越した事象を新しいものとして返さない


def test_周が最後に読んだ後に届いた要望は_次の周が読む(tmp_path: Path) -> None:
    world = Fake([answer(), answer()])
    plan.turn(tmp_path, world, [MAIN])
    ended = plan.last_cycle(tmp_path)
    assert ended is not None and ended.status not in durable.WAITING
    with durable.records_reader(record.database_url(tmp_path)) as client:  # 終わり際に届いた（周はもう読まない）
        client.send(ended.workflow_id, {"kind": "request", "repo": MAIN, "text": "#3 を早めに流す", "at": "t"}, plan.TOPIC)
    world.calls.clear()
    plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "judge"]  # 次の周が要望を読んで判断した


def test_前のキューにあり回答の_queue_にも外す理由にも無い_Issue_は判断の後も残る() -> None:
    entry = _entry(queue=[6229, 5779, 6129])  # 07:38 の判断のキュー（#6255 の実例）
    drop = [{"issue": 5779, "why": "人の要望でやらない"}]
    _, errors = _settle(entry, queue=[6234, 6235, 6236], drop=drop)  # 07:41 の判断は要望の 3 件だけを返した
    assert entry["queue"] == [6234, 6235, 6236, 6229, 6129] and errors == []
