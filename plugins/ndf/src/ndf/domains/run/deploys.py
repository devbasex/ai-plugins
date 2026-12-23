"""`ndf run` の本番へのデプロイの見届け: 本番ブランチへ入れた後、設定の届け先（`release.deliveries`・`release.cd`）の結果を待つ（#6014）。

Issue の PR を本番ブランチへ直接マージする設定では工程 `deploy`（`steps`）が、版上げの PR を出す設定ではリリース（`release`）が使う。
検証ブランチのデプロイの結果を `command` で読む設定では、工程 `verify` も使う（`await_verified`。#7046）。
1 つの届け先の結果の読み方と待ちの上限は、リリース記録と同じ `delivery_confirm` に任せる。
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from typing import Any, Optional

from ndf.adapters.git import Git
from ndf.adapters.github import GitHub, Pull
from ndf.contracts import limits
from ndf.core import branch_strategy
from ndf.domains.release import delivery_confirm, gather, record_decide, record_unversioned
from ndf.domains.run import destination
from ndf.domains.run.ai import Failed


def awaited(strategy: branch_strategy.Strategy, bumped: bool) -> list[Mapping[str, Any]]:
    """本番ブランチへのマージの後に結果を待つ届け先。`bumped` は版上げの PR のマージか。

    手で届ける行・結果の読み方（`result`）の無い行・ほかのブランチで動く行は待たない。バージョンを持つ行（`versioned`）は版上げで届くので、
    Issue の PR のマージでは待たない。GitHub Release を作る CD は、リリースが Release のできたことで確かめるので待たない。"""
    release = strategy.section["release"]
    rows = record_decide.declared_deliveries(release)
    if rows is None:
        cd = release.get("cd")
        rows = [{"target": "CD", "publishes_release": True, "result": cd}] if cd else []
    return [
        r
        for r in record_decide.production_deliveries(rows)
        if r.get("kind") != "manual"
        and r.get("branch") in (None, strategy.production)
        and _result_source(r)
        and not (r.get("publishes_release") and release.get("github_release"))
        and (bumped or not r.get("versioned"))
    ]


def undelivered(hub: GitHub, git: Git, remote: str, pull: Pull, rows: Sequence[Mapping[str, Any]], wait: bool = True) -> list[str]:
    """マージ済みの PR `pull` を本番ブランチへ入れた push のデプロイを届け先 `rows` ごとに待ち、通らなかったものの理由を返す。すべて通れば空。
    `wait` が偽なら CD の完了を待たず、まだ動いているものも通らなかったものに数える（`release.remaining`。#6384）。"""
    push = _landing_push(hub, git, remote, pull)
    if any(r.get("paths") for r in rows):  # 変えたファイルが届け先の paths に当たらなければ、CD は動かない
        base, _ = record_unversioned.pull_base(hub, git, pull.number, pull.merge_sha)
        targets = record_decide.targets_of(rows, *record_unversioned.scope_paths(git, base, pull.merge_sha, push))
        rows = [r for r in rows if r["target"] in targets]
    return _unconfirmed(delivery_confirm.Reach(hub, pull.base_ref), git, push.after, rows, wait)


def await_verified(hub: GitHub, git: Git, remote: str, pr: int, branch: str, result: Mapping[str, Any]) -> str:
    """検証ブランチ `branch` へマージした PR `pr` のデプロイを、`result` の `command` で終わるまで読み、通ったことの記録の文を返す。

    読み方・渡す環境変数・上限の秒は本番の届け先の `result` と同じ。落ちたか上限に当たれば `Failed`（実行し直すと待ちから続く）。"""
    commit = hub.pull(pr).merge_sha
    with destination.SHARED:
        gather.fetch(git, remote, branch)
    left = _unconfirmed(delivery_confirm.Reach(hub, branch), git, commit, [{"target": branch, "result": result}], wait=True)
    if left:
        raise Failed(f"#{pr} は {branch} へマージしたが、デプロイを確かめられない: {' / '.join(left)}")
    return f"結果を読むコマンドが成功を返した（コミット {commit[:12]}）"


def _unconfirmed(reach: delivery_confirm.Reach, git: Git, after: str, rows: Sequence[Mapping[str, Any]], wait: bool) -> list[str]:
    """コミット `after` の届け先 `rows` の結果を読み、通らなかったものの理由を返す。`command` は `after` を取り出した作業場所で実行する。"""
    commands = any(r["result"].get("command") for r in rows)
    with delivery_confirm.after_tree(reach, git, after) if commands else nullcontext() as tree:
        reach = reach._replace(workdir=tree)
        found = [(r, delivery_confirm.confirm_delivery(reach, r, after, observed=False, wait=wait, runnable=True)) for r in rows]
    return [f"{r['target']}（{_result_source(r)}。コミット {after[:12]}）: {got.reason}" for r, got in found if got.state != "ok"]


def _result_source(row: Mapping[str, Any]) -> Optional[str]:
    """届け先の結果を読む workflow かコマンド。無ければ None。"""
    result = row.get("result")
    return None if result is None else result.get("workflow") or result.get("command")


def _landing_push(hub: GitHub, git: Git, remote: str, pull: Pull) -> record_decide.Push:
    """PR を本番ブランチへ入れた push。マージキューは複数の PR を 1 回の push で入れ、CD はその先頭のコミットで動く。

    push の直後は更新の記録に載っていないことがあり、待つ間に本番ブランチも進むので、見つかるまで取得から読み直す。"""
    until = time.monotonic() + limits.seconds(delivery_confirm.WAIT_LIMIT)
    while True:  # noqa: NDF201 上限: リリース記録の CD の待ちの秒（WAIT_LIMIT）まで
        with destination.SHARED:
            gather.fetch(git, remote, pull.base_ref)
        later = git.run("rev-list", "--first-parent", f"{pull.merge_sha}..{remote}/{pull.base_ref}").split()
        push = record_decide.push_of(hub.branch_activity(pull.base_ref), frozenset((pull.merge_sha, *later)))
        if push is not None:
            return push
        if time.monotonic() >= until:
            raise record_unversioned.RecordError(f"#{pull.number} を {pull.base_ref} へ入れた push が更新の記録に見つからない")
        time.sleep(limits.value(delivery_confirm.WAIT_LIMIT, "interval"))
