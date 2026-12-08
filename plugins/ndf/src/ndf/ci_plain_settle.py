"""承認に結び付いた通常のマージ（#4990）の、PR の記録の読み書きと、返す値の確定（`ci_plan.plain_merge` と `ci_plan.reconcile_merged` が呼ぶ）。

返す値の SSOT は、PR に保存された突き合わせの記録（`ndf:merge-check`）である。同じ承認とマージのコミットの記録が複数あれば最初の
記録の値を返し、保存された記録を確かめられなければ、監査のキーを `pending` にしてこの実行の判定を `provisional` に載せる。記録の書式と
選び方は `ci_queue_merged` が持つ（このファイルは GitHub の読み書きと順序だけを持つ）。

- `send_record`: 送る前の送信の記録（`MergeExpect.record_send`）。同じ値の記録があれば使い回す
- `after_send`: この実行の要求がマージした後。突き合わせて記録を書き、返す値を決める
- `found_merged`: この実行の要求がマージしたと決められないマージ済み（`MergeOutcome.already`）。書くのは、要求の結果が分からず
  （`ALREADY_SETTLED`）経路の証拠の送信の記録だけがあるときの、主体を確定しない記録 1 件だけ
- `plain_reconcile`: マージ済みの PR へ同じコマンドをもう一度実行したとき。突き合わせの記録があればその値、送信の記録だけなら
  判定し直して主体を確定しない記録に保存した値
- `plain_unreconciled`: 通常のマージの経路で、突き合わせを確定できないときの `pending`
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from enum import StrEnum, auto
from typing import Any, NamedTuple, Optional

from ndf import ci_queue_merged as records_of_merge
from ndf.adapters import github_merge, github_queue, github_rules
from ndf.adapters.github import Authored, MergeOutcome, Pull, Viewer
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.publish import Publisher, SteadySecret
from ndf.contracts import result
from ndf.core import branch_strategy, merge_approval, merge_method
from ndf.domains.release.dispatch_decide import epoch_of


class Hold(StrEnum):
    """監査のキーの未確定の値（`PENDING`）と、`outputs.pending_cause` の値。"""

    PENDING = auto()
    UNVERIFIED = auto()
    WRITE_FAILED = auto()
    SAVE_UNCONFIRMED = auto()


# `metrics.merge` の値
MERGED, ALREADY = "merged", "already"
_PENDING_NOTE = (
    "マージは済んでいます。監査の結果は、PR に保存された記録を確かめられなかったため未確定です。同じコマンドをもう一度実行すると、"
    "保存された記録を探し、あればその結果を返します。記録が無ければ、その時点で取得できる情報から判定し直し、記録に保存できたときだけ"
    "確定した結果として返します"
)
_LATER_UNCONFIRMED_NOTE = (
    "後から保存された監査の記録の一部を確かめられなかったため、後から確かめた違いと、マージの主体の確認が欠けている場合があります"
)
_ATTRIBUTED_NOTE = "この承認の実行がマージしたと確かめた記録があります"
_UNATTRIBUTED_NOTE = "この承認の実行がマージしたかの主体は確定していません"
# この実行の確認の記録を保存できなかった失敗ごとの、`outputs` のキーと添える文
_UNSAVED = {
    Hold.WRITE_FAILED: (
        "check_unsaved",
        "この実行が確かめた違いは PR の記録に保存できませんでした。もう一度実行したときは、この知らせが返らないことがあります",
    ),
    Hold.SAVE_UNCONFIRMED: ("check_save_unconfirmed", "この実行が確かめた違いを PR の記録に保存できたかを確かめられませんでした"),
}


class Run(NamedTuple):
    """マージ済みの PR を承認と突き合わせる 1 回の実行。`pull` と `bound` は承認した値（`ci_queue_merged.plain_warnings` が読む）。
    `publisher` は送信の記録を書いたエントリポイントで、突き合わせの記録にも使う（公開範囲の照会を 1 回で済ませる）。"""

    hub: Any
    pull: Pull
    bound: merge_approval.BoundNow
    viewer: Viewer
    binding: records_of_merge.PlainBinding
    strict: bool
    publisher: Publisher
    merge_sha: str = ""


class _Read(NamedTuple):
    """読んだコメントの一覧と記録。`records` は編集の情報を読めなければ None（一覧は取り消しの判定に使う）。"""

    comments: list[Authored]
    records: Optional[records_of_merge.PlainRecords]


class _Judged(NamedTuple):
    """この実行の判定 `found` と、経路の証拠の送信の記録 `send`・`anchor`、マージの時刻。"""

    found: records_of_merge.PlainFound
    send: Optional[records_of_merge.PlainSend]
    anchor: int
    merged_at: Optional[str]


def records_in(
    hub: Any, comments: Sequence[Authored], viewer: Viewer, send_for: Optional[records_of_merge.PlainBinding] = None
) -> records_of_merge.PlainRecords:
    """コメントの一覧の記録。記録の候補があるときだけ、編集の情報を GraphQL で読む（読めなければ `GitHubError`）。"""
    targets = records_of_merge.edit_targets(comments, viewer, send_for)
    edits = github_rules.comment_edits_of(hub, targets) if targets else []
    return records_of_merge.plain_records(comments, viewer, records_of_merge.edit_flags(edits))


def send_record(
    publisher: Publisher,
    number: int,
    viewer: Viewer,
    binding: records_of_merge.PlainBinding,
    seen: Sequence[Authored],
    written: list[int],
) -> Callable[[], Optional[MergeOutcome]]:
    """送る直前の照会の前に呼ぶ、送信の記録を書く関数。承認の検査が読んだ一覧 `seen` に同じ値の記録があれば書かない（読み直さない）。
    使う記録のコメントの ID を `written` へ足す。書けないか、公開範囲の検査で本文が変わる（記録が承認と照らせなくなる）なら、
    送らずに `unknown` で止める結果を返す。値の欄は手元のアカウント名と照らさない（`ci_queue_merged.record_values`）。"""

    def record() -> Optional[MergeOutcome]:
        try:
            reused = records_of_merge.reusable_send(records_in(publisher.hub, seen, viewer, send_for=binding), binding)
        except GitHubError:  # 編集の有無を確かめられない記録は使い回さず、新しい記録を書いて進める
            reused = None
        if reused is not None:
            written.append(reused.comment_id)
            return None
        try:
            posted = publisher.comment_unchanged(number, records_of_merge.render_send(binding), steady=records_of_merge.record_values)
        except GitHubError as exc:
            return MergeOutcome(False, "unknown", f"#{number} を送らない: 送信の記録を書けない（{exc}）", binding.head)
        except SteadySecret:  # 値の欄に秘密の環境変数の値がある。伏せずに書かずに止める
            return MergeOutcome(False, "unknown", f"#{number} を送らない: 送信の記録の値に秘密の値がある", binding.head)
        if posted is None:
            detail = f"#{number} を送らない: 送信の記録を書けない（公開範囲の検査で本文が変わり、承認と照らせる記録を残せない）"
            return MergeOutcome(False, "unknown", detail, binding.head)
        written.append(posted.comment_id)
        return None

    return record


def _with_records(run: Run, comments: list[Authored]) -> _Read:
    """一覧 `comments` と、その記録。編集の情報を読めなければ記録だけ None（一覧は捨てない）。"""
    try:
        return _Read(comments, records_in(run.hub, comments, run.viewer))
    except GitHubError:  # 記録を選べなければ、呼び手が記録の選択を未確認として扱う
        return _Read(comments, None)


def _read(run: Run) -> Optional[_Read]:
    """PR のコメントと記録。コメントを読めなければ None。"""
    try:
        comments = run.hub.comments(run.pull.number)
    except GitHubError:  # noqa: NDF401 ネットワーク: 読めなければ呼び手が監査を未確定にする
        return None
    return _with_records(run, comments)


def _newer_since(comments: Sequence[Authored]) -> str:
    """書いた後に読むコメントの基準の時刻（読んだ一覧の作成の時刻の最大値の 1 秒前）。時刻が無ければ空。"""
    times = [at for c in comments if (at := epoch_of(c.created_at)) is not None]
    return datetime.fromtimestamp(max(times) - 1, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if times else ""


def _overlay_by_id(old: Sequence[Authored], newer: Sequence[Authored]) -> list[Authored]:
    """2 つの一覧をコメントの ID で重ねて古い順に並べる（同じ ID は `newer`。ID の無いコメントは重ねずに残す）。"""
    both = (*old, *newer)
    numbered = {c.comment_id: c for c in both if c.comment_id}
    return [*(c for c in both if not c.comment_id), *(numbered[i] for i in sorted(numbered))]


def _read_after_write(run: Run, before: Optional[_Read]) -> Optional[_Read]:
    """記録を書いた後の一覧。書く前の一覧があれば増えた分だけを読んで重ね、無ければ全ページを読む。一覧か記録を読めなければ None。"""
    since = _newer_since(before.comments) if before is not None else ""
    if before is None or not since:
        after = _read(run)
    else:
        try:
            newer = [Authored.from_rest(c) for c in github_rules.comments_since(run.hub, run.pull.number, since)]
        except GitHubError:  # noqa: NDF401 ネットワーク: 書いた後に読めなければ呼び手が監査を未確定にする
            return None
        after = _with_records(run, _overlay_by_id(before.comments, newer))
    return after if after is not None and after.records is not None else None


def _match_merge(run: Run, read: Optional[_Read]) -> _Judged:
    """マージの後の事実を 1 回読み、今の一覧で突き合わせる（一覧が無ければ、承認の取り消しは `unknown`）。記録を読めなければ、
    経路の証拠を選ばず（`anchor` 0）、読めた一覧で取り消しを判定する。"""
    basis = github_queue.merged_basis(run.hub, run.pull.number, run.merge_sha, run.binding.method)
    records = read.records if read is not None else None
    send, anchor = records_of_merge.pick_send(records, run.binding, basis.merged_at) if records is not None else (None, 0)
    seen = read.comments if read is not None else None
    found = records_of_merge.plain_warnings(run, basis, run.binding, run.strict, seen, anchor)
    return _Judged(found, send, anchor, basis.merged_at)


def _unattributed(judged: _Judged) -> _Judged:
    """この実行の要求がマージしたと決められないときの判定。取り消しを確かめられなければ `unknown` にする（無いとは言わない）。"""
    outputs = {"approval_revoked": records_of_merge.UNKNOWN, **judged.found.outputs}
    return judged._replace(found=judged.found._replace(outputs=outputs))


def _unsettled_result(
    run: Run, how: str, provisional: dict[str, Any], cause: Optional[str], records: Optional[records_of_merge.PlainRecords]
) -> dict:
    """この実行 `run` の、監査の結果が未確定の `ok`。"""
    outputs = _pending_outputs(run.strict, provisional, cause, records)
    return _pending_result(run.pull.number, run.merge_sha, how, outputs)


def _pending_outputs(
    strict: bool, provisional: dict[str, Any], cause: Optional[str], records: Optional[records_of_merge.PlainRecords]
) -> dict[str, Any]:
    """監査の結果が未確定の `outputs`。監査のキーを `pending` にし、判定は `provisional` にだけ載せる。"""
    outputs: dict[str, Any] = dict.fromkeys(records_of_merge.audit_keys(strict), Hold.PENDING.value)
    outputs["provisional"] = dict(provisional)
    if cause is not None:
        outputs["pending_cause"] = str(cause)
    if records is not None and records.edited_checks:
        outputs["record_edited"] = True
    return outputs


def _pending_result(number: int, merge_sha: str, how: str, outputs: dict[str, Any]) -> dict:
    found = records_of_merge.PlainFound(outputs, [], ())
    return records_of_merge.plain_result(number, merge_sha, found, how, _PENDING_NOTE)


def plain_unreconciled(
    number: int,
    merge_sha: str,
    strict: Optional[bool],
    cause: Optional[str] = None,
    records: Optional[records_of_merge.PlainRecords] = None,
) -> dict:
    """通常のマージの経路で、突き合わせを確定できないマージ済みの `ok`。記録は書かない（読めない間の `unknown` を保存すると、読める
    ようになった後も `unknown` が返る）。`strict` が分からなければ（None）最新化の `stale_base` も未確定にする。"""
    up_to_date = strict is not False
    provisional = dict.fromkeys(records_of_merge.audit_keys(up_to_date), records_of_merge.UNKNOWN)
    return _pending_result(number, merge_sha, ALREADY, _pending_outputs(up_to_date, provisional, cause, records))


def _recorded_result(
    run: Run, records: records_of_merge.PlainRecords, chosen: records_of_merge.PlainCheck, how: str, unsaved: Optional[str] = None
) -> dict:
    """保存された最初の記録 `chosen` の値の `ok`。後の記録が確かめた違いは `later_confirmed` で別に知らせる。`unsaved` は
    この実行の確認の記録を保存できなかった失敗で、`records` はその記録の判定も持つ（主体の確認には数えない）。"""
    outputs = dict(chosen.outputs)
    notes: list[str] = []
    later = records_of_merge.later_confirmed(records, run.binding, run.merge_sha, chosen)
    if later:
        outputs["later_confirmed"] = later
        notes.append(f"最初の記録の後に、次の違いが確かめられました: {'・'.join(records_of_merge.plain_notes(later))}")
    if records.edited_checks:
        outputs["record_edited"] = True
    if records_of_merge.later_unsettled(records, chosen):
        outputs["later_unconfirmed"] = True
        notes.append(_LATER_UNCONFIRMED_NOTE)
    saved = records
    if unsaved is not None:
        key, note = _UNSAVED[unsaved]
        outputs[key] = True
        notes.append(note)
        saved = records._replace(checks=tuple(c for c in records.checks if c.comment_id != sys.maxsize))
    attributed = records_of_merge.attributed_check(saved, run.binding, run.merge_sha)
    notes.append(_ATTRIBUTED_NOTE if attributed else _UNATTRIBUTED_NOTE)
    found = records_of_merge.PlainFound(outputs, records_of_merge.plain_notes(chosen.outputs), ())
    return records_of_merge.plain_result(run.pull.number, run.merge_sha, found, how, "。".join(notes))


def _unverified_hold(
    run: Run, read: _Read, records: records_of_merge.PlainRecords, chosen: Optional[records_of_merge.PlainCheck], judged: _Judged, how: str
) -> Optional[dict]:
    """編集の有無が分からない記録が返す値を変えうるときの `pending`（記録は書き足さない）。変えなければ None。`records` は
    `read` の記録。`provisional` は、候補の記録の値でなく、この実行の判定 `judged` を載せる。"""
    unsettled = records_of_merge.check_unsettled(records, chosen)
    if not unsettled and chosen is None:
        if judged.send is None:
            unsettled = records_of_merge.send_unsettled(records, judged.merged_at)
        else:
            now = judged.found.revocation
            unsettled = records_of_merge.anchor_unsettled(run, records, judged.merged_at, read.comments, judged.anchor, now)
    if not unsettled:
        return None
    return _unsettled_result(run, how, judged.found.outputs, Hold.UNVERIFIED, records)


def _post_check(run: Run, found: records_of_merge.PlainFound, send_id: Optional[int], attributed: bool) -> Optional[str]:
    """突き合わせの記録を書く。書けなければ `_post_record` の失敗を返す。"""
    return _post_record(run, records_of_merge.render_check(run.binding, run.merge_sha, found, send_id, attributed))


def _post_record(run: Run, body: str) -> Optional[str]:
    """記録の本文 `body` を書く。書けなければ、GitHub が拒んだ（4xx）か、保存されたかが分からないかを返す。公開範囲の検査で本文が
    変わる（記録が承認と照らせなくなる）か値の欄に秘密の環境変数の値があれば、書かずに、書けなかった（`WRITE_FAILED`）とする。
    値の欄は手元のアカウント名と照らさない（`ci_queue_merged.record_values`）。"""
    try:
        posted = run.publisher.comment_unchanged(run.pull.number, body, steady=records_of_merge.record_values)
    except GitHubError as exc:
        return Hold.WRITE_FAILED if 400 <= exc.status < 500 else Hold.SAVE_UNCONFIRMED
    except SteadySecret:  # 値の欄に秘密の環境変数の値がある。伏せずに書かない
        return Hold.WRITE_FAILED
    return Hold.WRITE_FAILED if posted is None else None


def _write_and_confirm(run: Run, before: Optional[_Read], judged: _Judged, send_id: Optional[int], how: str) -> dict:
    """同じ承認の記録がまだ無いとき: 自分の判定を書き、書いた後に読んだ最初の記録の値を返す（読めなければ `pending`）。
    主体を確定した記録かは、この実行の要求がマージした（`how` が `merged`）かで決まる。"""
    provisional = judged.found.outputs
    failed = _post_check(run, judged.found, send_id, how == MERGED)
    if failed is not None:
        return _unsettled_result(run, how, provisional, failed, before.records if before is not None else None)
    after = _read_after_write(run, before)
    if after is None or after.records is None:
        return _unsettled_result(run, how, provisional, Hold.SAVE_UNCONFIRMED, before.records if before is not None else None)
    records = after.records
    chosen = records_of_merge.pick_check(records, run.binding, run.merge_sha)
    if records_of_merge.check_unsettled(records, chosen):
        return _unsettled_result(run, how, provisional, Hold.UNVERIFIED, records)
    if chosen is None:
        return _unsettled_result(run, how, provisional, Hold.SAVE_UNCONFIRMED, records)
    return _recorded_result(run, records, chosen, how)


def _confirm_over(
    run: Run, read: records_of_merge.PlainRecords, chosen: records_of_merge.PlainCheck, judged: _Judged, send_id: Optional[int]
) -> dict:
    """先の記録 `chosen` があるとき、この実行がマージしたと示す記録を足す。返す値は先の記録のままで、この実行が確かめた違いは、
    保存できなくても `later_confirmed` で知らせる（読み直さない）。"""
    unsaved = _post_check(run, judged.found, send_id, True)
    mine = records_of_merge.PlainCheck(
        sys.maxsize, run.binding, run.merge_sha, judged.found.outputs, judged.found.revoked_by, send_id, True
    )
    records = read._replace(checks=(*read.checks, mine))
    return _recorded_result(run, records, chosen, MERGED, unsaved)


def _anchor_may_change(run: Run, read: _Read, judged: _Judged) -> bool:
    """編集の情報を読めず経路の証拠を選べなかった（`anchor` 0）判定が、一覧にある送信の記録のどれかを `anchor` に採ると変わるか。
    真なら判定を最初の記録として保存しない（確かめていない値を確定値にしない）。"""
    blind = records_of_merge.plain_records(read.comments, run.viewer, {})
    return records_of_merge.anchor_unsettled(run, blind, judged.merged_at, read.comments, judged.anchor, judged.found.revocation)


def _held_merge(run: Run, judged: _Judged, send_id: Optional[int]) -> dict:
    """判定を確定できないマージした実行の `pending`。判定は `provisional` に留め、この実行がマージした事実だけを、判定の値を持たない
    保留の記録（`ndf:merge-held`）で残す（返す値には使わず、主体の確認にだけ数える）。保留の記録を書けなければ、そのことも知らせる。"""
    failed = _post_record(run, records_of_merge.render_held(run.binding, run.merge_sha, send_id))
    found = _unsettled_result(run, MERGED, judged.found.outputs, Hold.UNVERIFIED, None)
    if failed is not None:
        found["outputs"][_UNSAVED[failed][0]] = True
    return found


def after_send(run: Run, send_id: Optional[int]) -> dict:
    """この実行の要求がマージした後の結果。`send_id` はこの実行が書いたか使い回した送信の記録のコメントの ID。"""
    read = _read(run)
    judged = _match_merge(run, read)
    sent = judged.send.comment_id if judged.send is not None else send_id
    if read is not None and read.records is None and _anchor_may_change(run, read, judged):
        return _held_merge(run, judged, sent)
    if read is None or read.records is None:  # 先の記録を選べないので書いて読み直す（取り消しは読めた一覧で判定済み）
        return _write_and_confirm(run, read, judged, sent, MERGED)
    chosen = records_of_merge.pick_check(read.records, run.binding, run.merge_sha)
    held = _unverified_hold(run, read, read.records, chosen, judged, MERGED)
    if held is not None:
        return held
    if chosen is not None:
        return _confirm_over(run, read.records, chosen, judged, sent)
    return _write_and_confirm(run, read, judged, sent, MERGED)


def found_merged(run: Run, route: str) -> dict:
    """この実行の要求がマージしたと決められないマージ済みの結果。`route` は見つけた経路（`MergeOutcome.already`）。

    経路の証拠の送信の記録が無ければ（別の操作で先にマージされた）、突き合わせずにこれまでの `ok` を返す。順番の中で見つけたか
    要求を断られた実行は記録を書かない（マージした実行が書く。判定を保留したマージの記録があっても書かない）。"""
    read = _read(run)
    if read is None or read.records is None:
        return _unsettled_result(run, ALREADY, _unattributed(_match_merge(run, read)).found.outputs, None, None)
    chosen = records_of_merge.pick_check(read.records, run.binding, run.merge_sha)
    if chosen is not None and not records_of_merge.check_unsettled(read.records, chosen):
        return _recorded_result(run, read.records, chosen, ALREADY)
    judged = _unattributed(_match_merge(run, read))
    held = _unverified_hold(run, read, read.records, chosen, judged, ALREADY)
    if held is not None:
        return held
    number = run.pull.number
    if judged.send is None:
        items = records_of_merge.pr_items(number, run.merge_sha)
        detail = github_merge.already_merged(number)
        return result.result(records_of_merge.TOOL, result.OK, detail, items=items, metrics={"merge": ALREADY})
    if route != github_merge.ALREADY_SETTLED:
        return _unsettled_result(run, ALREADY, judged.found.outputs, None, read.records)
    return _write_and_confirm(run, read, judged, judged.send.comment_id, ALREADY)


def _as_recorded(run: Run, recorded: records_of_merge.PlainBinding) -> Run:
    """選んだ記録の承認したマージ先と HEAD（完全な SHA）で、`run` の承認の値を補ったもの。PR の今の値からは補わない。"""
    binding = run.binding._replace(base=recorded.base, head=recorded.head)
    return run._replace(binding=binding, bound=run.bound._replace(base=recorded.base, head=recorded.head))


def plain_reconcile(
    w: Any,
    records: records_of_merge.PlainRecords,
    b: records_of_merge.PlainBinding,
    seen: Sequence[Authored],
    merge_sha: str,
    approved: Callable[[], Optional[branch_strategy.Strategy]],
) -> Optional[dict]:
    """マージ済みの PR へもう一度実行したときの結果。通常のマージの経路と決まらなければ None（呼び手がこれまでの `ok` を返す）。

    `w` は PR と、承認した値の `bound`（PR の今の値でなく引数の値）を持つ。`records` は一覧 `seen` の記録、`b` は引数の承認の値
    （方式は空。方式は引数でなく記録から取る。省いたマージ先と HEAD も空）、`approved` は承認したバージョンの設定を読む関数（読めなければ None）。
    記録は空の欄を照らさずに選び（突き合わせの記録はマージのコミット、送信の記録はマージの時刻で）、選んだ記録のマージ先と HEAD の
    完全な値を判定と保存に使う（`_as_recorded`）。送信の記録だけのときに組を先に決めないので、マージの後に書かれた別の組の記録が、
    マージより前の記録を隠さない。

    突き合わせの記録があれば、ほかを読まずにその値を返す。送信の記録だけなら、経路の証拠の記録があるときだけ承認した設定を読み、
    判定し直した値を主体を確定しない記録に保存して、保存された最初の記録の値を返す。"""
    number = w.pull.number

    def unverified() -> dict:  # 編集の有無が分からない記録が、返す値を変えうる
        return plain_unreconciled(number, merge_sha, None, Hold.UNVERIFIED, records)

    chosen = records_of_merge.pick_check(records, b, merge_sha)
    if records_of_merge.check_unsettled(records, chosen):
        return unverified()
    run = Run(w.hub, w.pull, w.bound, w.viewer, b, True, Publisher(w.hub), merge_sha)
    if chosen is not None:
        return _recorded_result(_as_recorded(run, chosen.binding), records, chosen, ALREADY)
    sends = records_of_merge.same_sends(records, b)
    if not sends and not records.unconfirmed_sends:
        return None
    # 履歴の照会の方式は、最も新しい送信の記録の値。送信の記録を確かめられないときは、時刻だけを使うので空
    method = max(sends, key=lambda s: s.comment_id).binding.method if sends else ""
    run = run._replace(binding=b._replace(method=method))
    basis = github_queue.merged_basis(w.hub, number, merge_sha, method)
    send, anchor = records_of_merge.pick_send(records, run.binding, basis.merged_at)
    if send is None:
        return unverified() if records_of_merge.send_unsettled(records, basis.merged_at) else None
    run = _as_recorded(run, send.binding)
    strategy = approved()
    if strategy is None:
        return plain_unreconciled(number, merge_sha, None, records=records)
    if strategy.merge_commit != method:  # 承認した方式と違う記録は、経路の証拠に数えない
        return None
    run = run._replace(strict=strategy.merge_method == merge_method.STRICT)
    found = records_of_merge.plain_warnings(run, basis, run.binding, run.strict, seen, anchor)
    judged = _unattributed(_Judged(found, send, anchor, basis.merged_at))
    if records_of_merge.anchor_unsettled(run, records, basis.merged_at, seen, anchor, found.revocation):
        return _unsettled_result(run, ALREADY, judged.found.outputs, Hold.UNVERIFIED, records)
    return _write_and_confirm(run, _Read(list(seen), records), judged, send.comment_id, ALREADY)
