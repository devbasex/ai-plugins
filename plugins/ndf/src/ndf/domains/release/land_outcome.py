"""`land`（`ndf release-steps merge`）のマージの送り方（`How`）と結果（`Landed`）、戻す PR の GitHub の失敗の分け方（`sync_stop`）。

`land` が 1000 行の上限を超えないよう分けた。`land` はここの `How`・`Landed` を同じ名前で出し直す。
"""

from __future__ import annotations

from typing import NamedTuple

from ndf.adapters import github_merge, github_queue
from ndf.adapters.github import GitHubError, Pull
from ndf.adapters.github_merge import Dequeued


class How(NamedTuple):
    """`Lander._merge` の送り方。`bypass` は管理者の迂回、`jump` はキューの先頭、`queue_only` はキューへの追加だけ、`sync` は
    リリース後の戻す PR（マージ先を設定した戻し先と照らし、動いたときは打ち直しの手順を返す）。"""

    bypass: bool = False
    jump: bool = False
    queue_only: bool = False
    sync: bool = False


class Landed(NamedTuple):
    """マージの結果。止まったら `kind` に停止理由の種類。"""

    merged: bool
    kind: str | None
    detail: str
    sync_pr: int | None = None
    # 本番ブランチへ入ったコミット（タグと GitHub Release を作るバージョン。本番ブランチへ入れていなければ None）
    production_sha: str | None = None
    # 本番の PR を管理者の迂回でマージしたか・迂回の記録の URL・記録を書けなかった理由（#3506）
    admin: bool = False
    admin_record: str | None = None
    record_error: str | None = None
    # CD の判定で古いと決めた回答の担い手（`approval_decide.STALE_USER`・`STALE_MVV`）と、書いた後処理の完了の記録のコメントの ID
    stale: str | None = None
    done_comment: int | None = None
    # 停止理由が GitHub の API の上限のときの、解除までの秒（結果の `cause.retry_after` へ渡す）
    retry_after: float | None = None


def sync_stop(number: int, exc: GitHubError) -> Landed:
    """戻す PR `number` を読めない・マージできない GitHub の失敗を、停止の種類へ分ける（`github_queue.failure_kind`）。

    上限は解除までの秒を添えて `infra_wait`、ほかの打ち直せば通る失敗は `transient`、権限の不足（401・403・
    `INSUFFICIENT_SCOPES`）は打ち直しを促さずに `precondition`、それ以外は `github`。"""
    cause = github_queue.failure_kind(exc)
    if cause == github_merge.PERMISSION:
        return Landed(
            False, "precondition", f"#{number} を読めない・マージできない（権限が足りない。トークンの権限を直してから打ち直す）: {exc}"
        )
    if cause == github_merge.TRANSIENT:
        kind = "infra_wait" if exc.retry_after is not None else "transient"
        return Landed(False, kind, f"#{number} を読めない（一時的な失敗。打ち直す）: {exc}", retry_after=exc.retry_after)
    return Landed(False, "github", f"#{number} を読めない（GitHub の誤り）: {exc}")


def queue_landed(pull: Pull, now: Pull) -> Landed:
    """キューの待ちで、マージ済みと読んだ PR `now` の結果。マージ先が入れた PR `pull` のマージ先でなければ、決めたマージ先へは
    入っていないので `refused` で止める（別のブランチへのマージを、決めたマージ先への完了と報告しない）。"""
    if now.base_ref != pull.base_ref:
        detail = f"#{pull.number} はマージキューの待ちの間に {pull.base_ref} でなく {now.base_ref} へマージされた。{pull.base_ref} へは入っていない"
        return Landed(False, "refused", detail)
    return Landed(True, None, f"#{pull.number} をマージキューがマージした")


def dequeue_note(number: int, got: Dequeued | None) -> str:
    """キューから外した結果 `got`（`GitHub.dequeue`）を報告の文にする。入れた項目の追加時刻が分からず外さなかった
    （`got` が None）ときと、外せなかったときは、キューに残っている見込みと確かめ方を書く（外せたと報告しない）。"""
    check = f"`gh pr view {number} --json isInMergeQueue,baseRefName` で確かめ、残っていれば GitHub の PR の画面でキューから外す"
    if got is None:
        return (
            f"入れた項目を特定できない（追加時刻が分からない）ので、マージキューから外していない。キューに残っている見込みがある。{check}"
        )
    if got.result == github_merge.REMOVED:
        return "マージキューから外した"
    if got.result == github_merge.NOT_QUEUED:
        return "マージキューには既に無い"
    if got.result == github_merge.DEQUEUE_MERGED:
        return "外す前にマージされていた。マージ先とマージのコミットを確かめる"
    if got.result in (github_merge.ENTRY_CHANGED, github_merge.SUPERSEDED):
        return "キューの項目は、この実行が入れたものでない（入れ直されたか、マージ先が戻った）ので外していない"
    return f"マージキューから外せなかった（{got.cause}）。キューに残り、そのままマージされる見込みがある。{check}"
