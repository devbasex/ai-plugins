"""プランを組むときの例外を停止理由へ分ける（`ndf.progress.invoke` から分けた。呼び手は `invoke` の名前で受ける）。"""

from __future__ import annotations

from typing import Any, Optional

from ndf.adapters import github
from ndf.adapters.git import GitError
from ndf.contracts import internal, result, worker_paths
from ndf.contracts.worker_kinds import VALUES_FILE
from ndf.core import route
from ndf.core.plan import cli as plan_cli
from ndf.core.plan import runner as plan_runner
from ndf.progress import plan_runs, tickets_port
from ndf.progress.command import FactUnknown
from ndf.progress.input_errors import ApprovalRecordMissing, KindInputsMissing, TemplateValuesMissing

PLAN = plan_cli.TOOL


def _github_kind(exc: github.GitHubError) -> str:
    """GitHub の失敗の停止理由。打ち直せば通りうるもの（不達・5xx・上限）は transient、ほかは precondition。

    分け方は課題の参照の読み手（`ndf.core.refs` の `_unreadable`）と同じ。状態が 0 でも届いて断られた失敗（GraphQL の誤り・
    認証が無い）は precondition。
    """
    return exc.stop_kind


# プランを組むときに上がりうる例外（`plan_failure` が停止理由へ分ける型。`_call_plan` と `progress.run._start` が捕まえる）
PLAN_FAILURES = (
    route.RouteError,
    GitError,
    FactUnknown,
    github.GitHubError,
    OSError,
    worker_paths.EntryError,
    internal.InternalError,
    plan_runs.UnitsStopped,
    *tickets_port.FAILURES,
)


# 例外の型 → (停止理由の種類, 理由の文の形)。上から見て最初に当たった行を採る（派生の `RouteUnsupported` を `RouteError` より先に置く。`ApprovalRecordMissing` も `RouteError` の派生）
_PLAN_STOPS: tuple[tuple[type[Exception], str, str], ...] = (
    (ApprovalRecordMissing, plan_runner.APPROVAL_STALE, "プラン {name} を組めない: {exc}"),
    (route.RouteUnsupported, "precondition", "プランのテンプレート {name} を組まない: {exc}"),
    (route.RouteError, "invalid", "プランのテンプレート {name} を埋められない: {exc}"),
    (GitError, "precondition", "プランのテンプレート {name} の省いた値を決められない: {exc}"),
    (FactUnknown, "precondition", "プランのテンプレート {name} のレビューの起点を決められない: {exc}"),
    (OSError, "precondition", "プラン {name} の保存先へ書けない: {exc}"),
    (
        worker_paths.EntryError,
        "precondition",
        "プラン {name} の保存先のファイル（" + VALUES_FILE + " など）を安全に読み書きできない: {exc}",
    ),
)


def plan_failure(name: str, exc: Exception) -> Optional[dict[str, Any]]:
    """プラン `name` を組めなかった例外の `stopped` の結果 JSON。分類に無い例外は None（呼び手が上げ直す）。

    差し込みと作業の入力の欠け（`TemplateValuesMissing`・`KindInputsMissing`）は値を足して打ち直せば通るので precondition に
    し、名前と出所を `items` に並べる（決定 4）。ほかの分類は工程から呼ぶ経路（`_call_plan`）と起動の前の確かめ
    （`progress.run._start`）で同じである。
    """
    if isinstance(exc, plan_runs.UnitsStopped):
        # 工程のステートマシンは `cause` だけを残すので、理由は `detail` の文に持たせる（#4369）
        detail = f"プラン {name} を単位ごとに流せない: {exc.detail}"
        return result.stopped(PLAN, exc.kind, detail, retry_after=exc.retry_after, items=exc.items)
    if isinstance(exc, (TemplateValuesMissing, KindInputsMissing)):
        detail = f"プラン {name} の差し込み {', '.join(exc.missing)} を決められない"
        return result.stopped(PLAN, "precondition", detail, items=exc.items)
    if isinstance(exc, github.GitHubError):
        detail = f"プランのテンプレート {name} の差し込みを GitHub から読めない: {exc}"
        return result.stopped(PLAN, _github_kind(exc), detail, retry_after=exc.retry_after)
    if isinstance(exc, tickets_port.FAILURES):
        return result.stopped(PLAN, tickets_port.stop_kind(exc), f"プラン {name} の対象のチケットを読めないか、その設定が足りない: {exc}")
    found = next(((kind, form) for types, kind, form in _PLAN_STOPS if isinstance(exc, types)), None)
    if found is not None:
        return result.stopped(PLAN, found[0], found[1].format(name=name, exc=exc))
    if isinstance(exc, internal.InternalError):
        return result.stopped(PLAN, exc.kind, f"プラン {name} の前の回の結果を読めない: {exc}")
    return None
