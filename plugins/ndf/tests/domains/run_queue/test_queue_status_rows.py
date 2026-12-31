"""`issue_rows.issue_rows` と `status.state_result`: `--status` の Issue の行の順と、計画の全体にかかる待つ理由（#6809 のリファクタリングの前に取った現状固定テスト）。

NOTE: 現状固定。期待値は仕様からでなく、#6809 の時点のコードの出力から取った。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import debt_first, holds, issue_rows, open_pulls, plan, referee, shape, status, verify_cycle
from ndf.domains.queue.scope import ALL, AUTHORS


def _entry() -> dict[str, Any]:
    return {
        **shape.new_entry(),
        AUTHORS: ALL,
        "running": [1],
        "queue": [2],
        "blocked": [3, 4, 2],
        shape.UNBLOCK: [4],
        "stuck": [{"issue": 5, "reason": "止まった"}, {"issue": 13, "reason": "繰り返し"}],
        "asks": [{"issue": 6, "question": "問う"}],
        shape.VERIFYING: [{"issue": 7, "reason": "残り 1"}],
        shape.CONTINUES: [{"issue": 8, "reason": "残り 2"}, {"issue": 1, "reason": "重ねない"}],
        shape.WAITS: [
            {"issue": 21, "awaiting": [{"kind": "after", "text": "#1 が閉じる", "met": False}]},
            {"issue": 22, "awaiting": [{"kind": "decide", "text": "どちらか", "met": False}]},
        ],
        holds.HOLDS: [{"issue": 19, "repo": None, "number": 20, "until": holds.CLOSES}],
        shape.ESCALATED: [
            {"issue": 9, "kind": referee.WORKTREE_KIND, "what": "run/9", "reason": "未保存"},
            {"issue": 10, "kind": referee.STUCK_KIND, "what": "check", "reason": "落ちる"},
            {"issue": 14, "kind": referee.DECIDE_KIND, "what": "d", "reason": "r"},
        ],
        "locked": [{"issue": 11, "machine": "m"}],
        shape.REPEATED: [{"kind": "check: 落ちた", "issues": [13, 12]}],
        shape.ANSWERS: [{"issue": 15, "approved": True}, {"issue": 16, "approved": False, "reason": "対象の外"}],
        shape.VERIFY: {
            "runs": [{"issue": 17, "state": verify_cycle.RUNNING}, {"issue": 18, "state": verify_cycle.WAITING, "retry_at": "T"}]
        },
    }


def test_現状固定_Issue_の行を項目の種類の決まった順に並べる() -> None:
    assert issue_rows.issue_rows(_entry(), {}) == [
        ("running", 1, None),
        ("running", 17, None),
        ("queued", 2, None),
        ("blocked", 4, "開いた blocked by が閉じたら、判断を待たずにキューの先頭へ戻す"),
        ("blocked", 3, None),
        ("stuck", 5, "止まった"),
        ("asking", 6, "問う"),
        ("verifying", 7, "残り 1"),
        ("verifying", 18, "ndf verify の待つステップで、T まで待つ"),
        ("continues", 8, "残り 2"),
        ("waiting_on", 21, "着手の条件が揃うのを待つ: #1 が閉じる"),
        ("waiting_on", 22, "レフェリーが決めるのを待つ: どちらか"),
        ("waiting_on", 19, "このリポジトリの #20 が閉じるまで、人の要望で待たせる"),
        ("escalated", 10, "止まりが直らない（check）: 落ちる"),
        ("escalated", 9, "作業場所を消せない（run/9）: 未保存"),
        ("locked", 11, "他のマシン m が流している（工程: 不明・最後に進んだ時刻: 不明）"),
        ("repeated", 13, "同じ失敗: check: 落ちた"),
        ("repeated", 12, "同じ失敗: check: 落ちた"),
        ("answered", 15, "承認した"),
        ("answered", 16, "却下した: 対象の外"),
    ]


def test_現状固定_blocked_は流し直すものを全部出し_残りを件数で切る() -> None:
    entry = {**shape.new_entry(), AUTHORS: ALL, "blocked": list(range(100, 125)), shape.UNBLOCK: [124]}
    rows = issue_rows.issue_rows(entry, {})
    assert rows[0] == ("blocked", 124, issue_rows.REQUEUE_WHY)
    assert rows[1:] == [("blocked", n, None) for n in range(100, 120)]


def test_現状固定_キューの_Issue_の理由は_範囲の外_計画で流す_PR_起票からの日数_止めている不具合の順に採る() -> None:
    """NOTE: 現状固定。期待値は仕様からでなく、#7925 の時点のコードの出力から取った。"""
    entry = {
        **shape.new_entry(),
        AUTHORS: ALL,
        "queue": [5, 4, 3, 2, 1],
        debt_first.STOPPING_BUGS: [{"issue": n, "why": "落ちる"} for n in (2, 3, 4, 5)],
        debt_first.DEBTS: [
            {"issue": n, "filed_at": "2026-01-01T00:00:00+00:00", "begun_at": "2026-01-03T00:00:00+00:00"} for n in (3, 4, 5)
        ],
        open_pulls.PLANNED: [{"pr": n, "why": "先に入れる"} for n in (4, 5)],
        shape.ADMISSION: [{"issue": 5, "why": "却下"}],
    }
    assert issue_rows.issue_rows(entry, {}) == [
        ("queued", 5, '流してよい範囲の外なので始まらない。流すなら ndf supervisor --ask "#5 を流す"'),
        ("queued", 4, "先に入れる"),
        ("queued", 3, "起票から 2 日で始まった"),
        ("queued", 2, "動作を止めている不具合なので、リファクタリングより前に流す: 落ちる"),
        ("queued", 1, None),
    ]


@pytest.mark.parametrize(
    ("pause", "usage", "stopping", "want"),
    [
        (None, None, 0, ("running", 0, ["merge_full"])),
        ({"at": None, "until": None}, None, 2, ("pausing", 2, ["paused", "merge_full"])),
        ({"at": None, "until": None}, None, 0, ("paused", 0, ["paused", "merge_full"])),
        (None, {"state": "limited", "slots": 0, "reset_at": None}, 0, ("running", 0, ["account_limit"])),
        (None, {"state": "near", "slots": 3, "reset_at": None}, 0, ("running", 0, [])),
    ],
)
def test_現状固定_計画の全体にかかる待つ理由と中断の段階(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pause: Any, usage: Any, stopping: int, want: tuple[str, int, list[str]]
) -> None:
    main = str(tmp_path)
    entry = {**shape.new_entry(), "queue": [1], "running": [5, 6], shape.CI_WAITING: [5, 6], AUTHORS: ALL}
    state = {**shape.initial(), "concurrency": 1, "usage": usage, "repos": {main: entry}}
    if pause is not None:
        (tmp_path / "pause.json").write_text(json.dumps(pause), encoding="utf-8")
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: stopping)
    monkeypatch.setattr(status.places, "resolve", lambda kind, _main: tmp_path / kind)  # `tmp_path` は git のリポジトリでない
    got = status.state_result("queue", tmp_path, None)
    (item,) = [i for i in got["items"] if i["name"] == "#1" and i["result"] == "queued"]
    common = [w["kind"] for w in item["waits"] if w["kind"] in ("paused", "account_limit", "merge_full")]
    assert (got["metrics"]["state"], got["metrics"]["stopping"], common) == want
