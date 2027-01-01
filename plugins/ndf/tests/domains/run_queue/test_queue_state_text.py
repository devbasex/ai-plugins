"""`status._state_text`: `--status` の計画の状態の要約（#6991 のリファクタリングの前に取った現状固定テスト）。

NOTE: 現状固定。期待値は仕様からでなく、#6991 の時点のコードの出力から取った。
"""

from __future__ import annotations

from typing import Any

from ndf.domains.queue import authors, concurrency, discover, open_pulls, scope, status, stocktake, verify_cycle
from ndf.domains.queue.account_usage import LIMITED, RESETS
from ndf.domains.queue.shape import CI_WAITING

_BASE = (
    "計画の状態は running。3 件の Issue が計画にある。スロットを使っている ndf run は 2 件"
    "（上限は 4）。スロットを使わずに CI とマージを待つ ndf run は 1 件"
    "。スロットの内訳は ndf run 1・ndf verify 0・棚卸し 1・課題発見 0"
)


def _metrics(**extra: Any) -> dict[str, Any]:
    repo = {
        "repo": "o/r",
        "outside": 0,
        status.ASSIGNEE_NOTE: None,
        scope.OUTSIDE_WHY: {},
        "running": [],
        "debts": [],
        "sub_patrols": None,
        "dependencies": None,
        "members_fault": None,
        "comments_left": [],
        open_pulls.KEY: None,
        "setting_patrol": None,
    }
    return {
        "state": "running",
        "running": 2,
        concurrency.LIMIT: 4,
        CI_WAITING: 1,
        "running_by": {"run": 1, verify_cycle.KIND: 0, stocktake.KIND: 1, discover.KIND: 0},
        "repos": [repo],
        "usage": None,
        "window": None,
        status.NEWER_VERSION: None,
        "runner": None,
        status.LAUNCH_WAIT: None,
        status.DECISIONS_FAULT: None,
        **extra,
    }


def test_何も無ければスロットの数と内訳だけを言う() -> None:
    assert status._state_text(_metrics(), 3) == _BASE


def test_上限が未定なら未定と言う() -> None:
    assert "（上限は 未定）" in status._state_text(_metrics(**{concurrency.LIMIT: None}), 3)


def test_範囲の外_PR_の上限_アカウントの上限_見張り無し_新しいバージョンをこの順に足す() -> None:
    repos = [
        {
            "repo": "o/a",
            "debts": [],
            "sub_patrols": None,
            "dependencies": None,
            "members_fault": None,
            "comments_left": [],
            "outside": 3,
            status.ASSIGNEE_NOTE: None,
            scope.OUTSIDE_WHY: {authors.NO_ASSIGNEE: [5, 6], authors.OTHER_SCOPE: [7]},
            "running": [9],
            open_pulls.KEY: {"limit": 2, "pulls": [{"pr": 11, "issue": 1}]},
            "setting_patrol": None,
        },
        {
            "repo": "o/b",
            "debts": [],
            "sub_patrols": None,
            "dependencies": None,
            "members_fault": None,
            "comments_left": [],
            "outside": 0,
            status.ASSIGNEE_NOTE: None,
            scope.OUTSIDE_WHY: {},
            "running": [],
            open_pulls.KEY: {"limit": 0, "pulls": []},
            "setting_patrol": None,
        },
        {
            "repo": "o/c",
            "debts": [],
            "sub_patrols": None,
            "dependencies": None,
            "members_fault": None,
            "comments_left": [],
            "outside": 0,
            status.ASSIGNEE_NOTE: None,
            scope.OUTSIDE_WHY: {},
            "running": [],
            open_pulls.KEY: {"limit": 5, "pulls": []},
            "setting_patrol": None,
        },
    ]
    metrics = _metrics(
        repos=repos,
        usage={"state": LIMITED, RESETS: None},
        window={"session": "s1", "watched": False},
        **{status.NEWER_VERSION: {"from": "1.0", "to": "1.1", "entrypoint": "ndf"}},
    )
    assert status._state_text(metrics, 3) == _BASE + (
        "。流してよい範囲の外なので流さない Issue が 3 件ある（担当者がいない: 2 件、人が決めた範囲に合わない: 1 件）"
        "。o/a は ndf run が作った開いている PR（#11）と PR を出す前の ndf run が上限 2 件に達したので、新しい Issue を始めない"
        "。o/b は ndf run が作った開いている PR（なし）と PR を出す前の ndf run が上限 0 件に達したので、新しい Issue を始めない"
        "。すべてのアカウントが上限なので、リセット（分からない時刻）まで新しい ndf run を始めない"
        "。窓口の会話（s1）には起床の hook の登録が無いので、会話が止まっても計画の見張り（ndf supervisor --wait）は付かない"
        "。NDF の新しいバージョン 1.1 で起動し直すために止まっている（動いていたのは 1.0）。"
        "動き出さなければ ndf queue --detach で続ける。実行できなければ NDF を入れ直す"
    )


def test_見張りが分からない窓口_上限でない使用率_動いている新しいバージョンは足さない() -> None:
    metrics = _metrics(
        usage={"state": "near", RESETS: "2026-12-22T00:00:00Z"},
        window={"session": "s1", "watched": None},
        runner={"pid": 1},
        **{status.NEWER_VERSION: {"from": "1.0", "to": "1.1", "entrypoint": "ndf"}},
    )
    assert status._state_text(metrics, 3) == _BASE


def test_アカウントの上限のリセットが分かればその時刻を言う() -> None:
    said = status._state_text(_metrics(usage={"state": LIMITED, RESETS: "2026-12-22T00:00:00Z"}), 3)
    assert said == _BASE + "。すべてのアカウントが上限なので、リセット（2026-12-22T00:00:00Z）まで新しい ndf run を始めない"
