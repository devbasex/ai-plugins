"""後処理の完了の記録（`ndf:release-merge-done`）を、記録を書いた実行と成果物まで確かめて読む（#4795）。

`release-steps dispatch-merge`（起動の前と `--wait-run` の後）と、`--approval` を受けた `release-steps merge` の最初の確かめが、
同じ関数で同じ記録を読む。条件は `approval_decide.merge_done_candidates`・`merge_done` だけが持ち、ここは読んだ値を渡すだけである。
"""

from __future__ import annotations

from typing import Optional

from ndf.adapters.github import Authored, GitHub, GitHubError
from ndf.core import release_approval, release_config
from ndf.domains.release import approval_decide
from ndf.domains.release.approval_decide import RunFacts


def _done_run_of(hub: GitHub, run_id: int, known: Optional[RunFacts]) -> Optional[RunFacts]:
    """完了の記録が指す実行の値と成果物の名前（読めなければ None で、その記録は数えない）。"""
    try:
        run = known if known is not None else RunFacts.of(hub.workflow_run(run_id))
        names = tuple(str(a.get("name")) for a in hub.run_artifacts(run_id) if isinstance(a, dict))
    except (GitHubError, KeyError, TypeError, ValueError):  # noqa: NDF401 ネットワーク: 読めない実行の記録は数えない（設計の「読む値」）
        return None
    return run._replace(artifacts=names)


def read_done(hub: GitHub, comments: tuple[Authored, ...], pull: release_config.PullState, approval: int,
              where: tuple[str, str, frozenset[int]], runs: tuple[RunFacts, ...] = ()) -> Optional[release_approval.DoneRecord]:  # fmt: skip
    """同じ承認の後処理の完了の記録（`approval_decide.merge_done`）。`where` は (workflow のファイル名, 既定のブランチ, 有効な意図の記録の
    ID)。(a)〜(c) を満たす記録があるときだけ、記録の実行（一覧 `runs` に無ければ 1 回）と成果物の一覧を読む。"""
    candidates = approval_decide.merge_done_candidates(comments, pull.number, pull.head_sha, approval)
    if not candidates:
        return None
    workflow, default, intents = where
    known = {r.run_id: r for r in runs}
    facts = {c.run_id: _done_run_of(hub, c.run_id, known.get(c.run_id)) for c in candidates}
    return approval_decide.merge_done(candidates, facts, f".github/workflows/{workflow}", default, intents)
