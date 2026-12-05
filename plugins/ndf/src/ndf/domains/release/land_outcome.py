"""`land`（`ndf release-steps merge`）のマージの送り方（`How`）と結果（`Landed`）、戻す PR の GitHub の失敗の分け方（`sync_stop`）、
チェックの見張りの止まり（`stalled`）とキューの待ちの結果（`queue_landed`・`dequeue_note`）、キューの待ちで止めた項目の外し方（`leave_queue`）。

`land` が 1000 行の上限を超えないよう分けた。`land` はここの `How`・`Landed`・`REAPPROVE` を同じ名前で出し直す。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple, Optional

from ndf.adapters import ci, github_merge, github_queue
from ndf.adapters.github import GitHub, GitHubError, MergeOutcome, Pull
from ndf.adapters.github_merge import Dequeued
from ndf.core import merge_approval


# 承認が失効したときに利用者へ求めること
REAPPROVE = "承認を取り直してください"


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


def sync_stop(number: Optional[int], exc: GitHubError) -> Landed:
    """戻す PR `number`（探す・作る前の失敗なら None）を読めない・マージできない GitHub の失敗を、停止の種類へ分ける（`github_queue.failure_kind`）。

    上限は解除までの秒を添えて `infra_wait`、ほかの打ち直せば通る失敗は `transient`、権限の不足（401・403・
    `INSUFFICIENT_SCOPES`）は打ち直しを促さずに `precondition`、それ以外は `github`。"""
    label = f"#{number}" if number is not None else "戻す PR"
    cause = github_queue.failure_kind(exc)
    if cause == github_merge.PERMISSION:
        return Landed(
            False, "precondition", f"{label} を読めない・マージできない（権限が足りない。トークンの権限を直してから打ち直す）: {exc}"
        )
    if cause == github_merge.TRANSIENT:
        kind = "infra_wait" if exc.retry_after is not None else "transient"
        return Landed(False, kind, f"{label} を読めない（一時的な失敗。打ち直す）: {exc}", retry_after=exc.retry_after)
    return Landed(False, "github", f"{label} を読めない（GitHub の誤り）: {exc}")


def queue_landed(pull: Pull, now: Pull, production: str) -> Landed:
    """キューの待ちで、マージ済みと読んだ PR `now` の結果。マージ先か HEAD が入れた PR `pull`（承認した HEAD）のものでなければ、
    承認したマージは済んでいないので `refused` で止める（別のブランチか別の HEAD のマージを、承認したマージの完了と記録しない）。
    本番ブランチ `production` 宛ての PR なら、読んだマージのコミットを `production_sha` に残す（後続が PR を読み直さずに使う）。"""
    if now.base_ref != pull.base_ref:
        detail = f"#{pull.number} はマージキューの待ちの間に {pull.base_ref} でなく {now.base_ref} へマージされた。{pull.base_ref} へは入っていない"
        return Landed(False, "refused", detail)
    if now.head_sha.lower() != pull.head_sha.lower():
        detail = (
            f"#{pull.number} はマージキューの待ちの間に、承認した HEAD {pull.head_sha[:12]} でなく {now.head_sha[:12]} でマージされた。"
            "承認した HEAD のマージとしては記録しない"
        )
        return Landed(False, "refused", detail)
    sha = (now.merge_sha or None) if pull.base_ref == production else None  # noqa: NDF501 ネットワーク: マージの sha を返さない応答は未着として扱う
    return Landed(True, None, f"#{pull.number} をマージキューがマージした", production_sha=sha)


# キューに残っているかを利用者が確かめる手順（GitHub CLI の `gh pr view --json` はキューの状態の欄を持たない）
CHECK_QUEUE = "GitHub の PR の画面で、マージキューに入っているかとマージ先を確かめ、残っていれば同じ画面でキューから外す"
# 既にキューにあった項目を、今の承認が裏付けるので外さなかったとき
KEPT_BY_CURRENT = (
    "キューの項目はこの実行より前から入っていて、今の承認が同じ HEAD を承認しているので外していない（その承認で動く実行がマージを進める）"
)


def dequeue_note(number: int, got: Dequeued | None, entry_at: str | None = None, written: bool = False) -> str:
    """キューから外した結果 `got`（`GitHub.dequeue`）を報告の文にする。`entry_at` は外そうとした項目の追加時刻、`written` は外した
    結果の記録を PR のコメントに書けたか（`merge_approval.Recorded.result_recorded`）。実際に外れた項目の追加時刻が `entry_at` と
    違えば別の項目を外したと書き、応答に追加時刻が無ければ外れた項目を特定できなかったと書く。入れた項目の追加時刻が分からず
    外さなかった（`got` が None）ときと、外せなかったときは、キューに残っている見込みと確かめ方を書く（外せたと報告しない）。"""
    if got is None:
        return f"入れた項目を特定できない（追加時刻が分からない）ので、マージキューから外していない。キューに残っている見込みがある。{CHECK_QUEUE}"
    if got.result == github_merge.REMOVED:
        if entry_at is None or got.entry_at == entry_at:
            return "マージキューから外した"
        record = f"外した結果を PR #{number} のコメントに残した。" if written else "外した結果の記録は PR に書けなかった。"
        if got.entry_at is None:
            return (
                f"マージキューから外したが、応答に外れた項目の追加時刻が無く、外そうとした項目（追加時刻 {entry_at}）が外れたかを特定できない。"
                f"{record}別の実行が入れた項目だった場合は、その実行を打ち直してキューへ入れ直す"
            )
        return (
            f"マージキューから外す間に項目が入れ替わり、外そうとした項目（追加時刻 {entry_at}）でなく、追加時刻 {got.entry_at} の項目が外れた。"
            f"{record}その項目を入れた実行を打ち直してキューへ入れ直す"
        )
    if got.result == github_merge.NOT_QUEUED:
        return "マージキューには既に無い"
    if got.result == github_merge.DEQUEUE_MERGED:
        return "外す前にマージされていた。マージ先とマージのコミットを確かめる"
    if got.result in (github_merge.ENTRY_CHANGED, github_merge.SUPERSEDED):
        return "キューの項目は、この実行が入れたものでない（入れ直されたか、マージ先が戻った）ので外していない"
    return f"マージキューから外せなかった（{got.cause}）。キューに残り、そのままマージされる見込みがある。{CHECK_QUEUE}"


def unconfirmed_note(exc: GitHubError) -> str:
    """この実行より前からあった項目（か投入元の分からない項目）について、今の承認を読めずに外さなかったときの文。"""
    return (
        f"キューの項目はこの実行が入れたものと確かめられず、今の承認も読めなかった（{exc}）ので外していない。"
        f"キューに残り、そのままマージされる見込みがある。{CHECK_QUEUE}"
    )


# キューから外す記録の「根拠の回答」に、承認の ID を持たない判定（証跡・レビューの承認）で書く値（記録の読み手が承認と結び付けない）
NO_BASIS = 0


class Leave(NamedTuple):
    """キューの待ちで止めた PR の項目の外し方（`leave_queue`）。`moved` はマージ先が動いて止めたか、`approval` はこの実行の承認の
    ID（無ければ None）、`holds` は今の承認が今のマージ先と HEAD を承認しているかを返す（この実行の前からあった項目と、投入元の
    分からない項目だけ問う。マージ先が動いたときは、動いた先のマージ先で問う）。"""

    moved: bool
    approval: int | None
    holds: Callable[[], bool]


def leave_queue(hub: GitHub, pull: Pull, refused: Landed, queued: MergeOutcome, how: Leave) -> Landed:
    """キューの待ちで止めた PR `pull` の項目を外し、外した結果を `refused` の文に足す（`dequeue_note`）。

    外すのは追加時刻 `queued.entry_at` の項目が今もキューにあるときだけで、マージ先が動いた（`how.moved`）ときは決めたマージ先へ
    戻っていれば外さない。この実行の前からキューにあった項目か、投入元の分からない項目（`queued.queued_before`）は、承認の失効や
    マージ先の変更で止めても、今の承認が今のマージ先と HEAD を承認していれば外さない（マージ先を変えた後に新しい承認で動く実行の
    項目を、古い承認で外さない）。今の承認を読めなければ（`GitHubError`）外さず、キューに残りうることと確かめ方を返す。外す意図と結果は
    PR のコメントに記録し、外す間に項目が入れ替わったときも、実際に外れた項目を記録から入れ直せるようにする
    （`merge_approval.dequeue_recorded`）。"""
    number, entry_at = pull.number, queued.entry_at
    if entry_at is None:
        return refused._replace(detail=f"{refused.detail}。{dequeue_note(number, None)}")
    if queued.queued_before:
        try:
            holds = how.holds()
        except GitHubError as exc:  # 今の承認を確かめられなければ外さず、キューに残りうることと確かめ方を返す
            return refused._replace(detail=f"{refused.detail}。{unconfirmed_note(exc)}")
        if holds:
            return refused._replace(detail=f"{refused.detail}。{KEPT_BY_CURRENT}")
    keep = lambda base, _h: how.moved and base == pull.base_ref  # noqa: E731
    why = "release-steps merge のキューの待ちで止めた"
    basis = how.approval if how.approval is not None else NO_BASIS
    got = merge_approval.dequeue_recorded(hub, number, basis, why, entry_at, keep)
    return refused._replace(detail=f"{refused.detail}。{dequeue_note(number, got.dequeued, entry_at, got.result_recorded)}")


def stalled(pull: Pull, stall: ci.NoChecks, sync_base: str | None, production: str) -> str | Landed:
    """チェックの見張りが止めたときの結果。`ndf ci merge --required` と同じ順で、読み直した PR の HEAD かマージ先がチェックを読んだ PR
    `pull` から動いていれば断り、マージされずに閉じていれば断り、どちらでもなければ見張りの種類を返す。動いたときの次の手は、
    本番ブランチ `production` 宛ての PR は承認の取り直し、リリース後の戻す PR（`sync_base` は設定した戻し先）は打ち直し、ほかの PR は
    動いた後の PR の確かめ。"""
    now = stall.pull
    if now.head_sha != pull.head_sha or now.base_ref != pull.base_ref:
        moved = f"{now.head_sha[:12]}（{now.base_ref}）"
        detail = f"#{pull.number} の HEAD かマージ先が、チェックを待つ間に {pull.head_sha[:12]}（{pull.base_ref}）から {moved} へ動いた"
        if sync_base is not None:
            # 本番へのマージを終えた後の、ベースブランチへ戻す PR。承認は要らない。打ち直すと設定した戻し先への PR で続ける
            return Landed(False, "refused", f"{detail}。同じリリースの PR で merge を打ち直すと、{sync_base} へ戻す PR で続ける")
        if pull.base_ref != production:
            return Landed(False, "refused", f"{detail}。動いた後の PR を確かめてから merge を打ち直す")
        return Landed(False, "refused", f"{detail}。{REAPPROVE}")
    if now.state != "open" and not now.merged:
        return Landed(False, "refused", f"#{pull.number} はチェックを待つ間にマージされないまま閉じた")
    assert stall.kind is not None
    return stall.kind
