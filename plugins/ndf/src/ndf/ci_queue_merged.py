"""マージ済みの PR の、設定のバージョンと承認の突き合わせ（NDF だけで照らす経路。#5099）。`ci_queue` から分けた。

マージの後に、承認した条件のとおりにマージされたかを読む。マージは済んでいるので、読めない・特定できないことで成功を失敗にせず、
警告の値（`outputs.config_drift`・`outputs.approval_revoked`）で知らせる。方式・承認・設定は、マージされた項目に結び付いた記録
（投入時の追加の記録と、投入の応答の追加時刻で書いた結び付け）の値を使う（規則・設定はマージの後に変わり得るため）。マージされた項目を
記録から特定できなければ、どちらの警告も `unknown` にする（別の経路で成立したマージを、古い承認で照らし済みと報告しない）。

承認に結び付いた通常のマージ（キューを通さない。#4990）の突き合わせも持つ（`plain_warnings`・`plain_result`）。マージ先
（`base_drift`）・直前の設定（`config_drift`）・承認（`approval_revoked`）・最新化（`stale_base`）の 4 つを照らす。設定の突き合わせ
（`config_drift_at`）と承認の判定（`revoked_before`）は、キューの経路と同じものを使う。

通常のマージが PR へ書く 2 つの記録（送信の記録・突き合わせの記録）の書式と読み方、もう一度実行したときに使う記録の選び方も持つ。文字列と
コメントの一覧と、呼び手が GraphQL で読んだ編集の情報（`github_rules.comment_edits_of`）だけを扱い、GitHub を呼ばない。数えるのは、
実行アカウントが書き、編集されていないと確かめた記録だけ。
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf import cli
from ndf.adapters import git_parse, github_merge, github_queue
from ndf.adapters.github import Authored, Viewer
from ndf.adapters.github_limits import GitHubError
from ndf.contracts import result
from ndf.core import merge_approval, merge_method, release_approval, release_config
from ndf.core.production_merge import PROJECT_FILE
from ndf.domains.release.dispatch_decide import epoch_of

TOOL = cli.tool_of("ndf.ci_cli")
SAME, DRIFT, UNKNOWN = "ok", "drift", "unknown"
# `STALE` は最新化していないときの判定の値。1 つずつ代入すると、検査 const-fact が環境変数の真の値の集まりと同じ事実に数える
YES, NO, STALE = "yes", "no", "true"


def pr_items(number: int, merge_sha: str = "") -> list[dict]:
    """PR の項目。マージした・マージ済みだった PR は、GitHub が返したマージコミットを持つ（単位を流す処理が、スプリントの作業場所を最後の単位のマージ結果まで進めるのに使う。#4369）。"""
    return [{"kind": "pr", "number": number, **({"merge_sha": merge_sha} if merge_sha else {})}]


def self_enqueues(records: merge_approval.QueueRecords, approval: int) -> list[merge_approval.QueueEnqueue]:
    """承認 `approval` の、経路が `self` の有効な追加の記録（古い順）。"""
    return [e for e in _enqueues(records, approval) if e.route == merge_method.SELF]


def _enqueues(records: merge_approval.QueueRecords, approval: int) -> list[merge_approval.QueueEnqueue]:
    """承認 `approval` の、経路によらない有効な追加の記録（古い順）。"""
    return sorted(merge_approval.valid_enqueues(records, approval), key=lambda e: e.comment_id)


def recorded_method(records: merge_approval.QueueRecords, approval: int) -> Optional[str]:
    """承認 `approval` の、経路が `self` の最新の追加の記録が書いたキューの方式（方式を書いていなければ空）。経路が `self` の記録が無ければ None。"""
    mine = self_enqueues(records, approval)
    return mine[-1].merge_method if mine else None


class Link(NamedTuple):
    """マージされた項目に結び付いた記録。`enqueue` は投入の直前に書いた追加の記録（経路によらない）、`entry` は投入の応答の追加時刻で
    書いた結び付け（書けていなければ None。そのときは承認・設定を記録から特定できない）。"""

    enqueue: merge_approval.QueueEnqueue
    entry: Optional[merge_approval.QueueEntry]


def _entry_removed(records: merge_approval.QueueRecords, entry_at: str) -> bool:
    """追加時刻 `entry_at` の項目を外せたと結果の記録が示すか（その項目はマージされた項目と言えない）。外す意図・外す前の記録だけでは
    数えない（外す前にキューがマージしたときも残る）。"""
    return any(r.entry_at == entry_at and r.result == github_merge.REMOVED for r in records.results)


def merged_link(records: merge_approval.QueueRecords, approval: int) -> Optional[Link]:
    """マージされた項目の候補の、承認 `approval` の記録。特定できなければ None。

    初回（キューを出たのを見届けた）と打ち直し（既にマージ済み）で同じ結果になるよう、記録だけから決める（監視していた項目の追加時刻は
    使わない。監視の間に外れて別の項目が入ってもマージされ得るため）。記録の最新の結び付けが、承認 `approval` の最新の追加の記録
    （経路によらない）より後にあれば、その結び付けと、結び付けが指す追加の記録（投入を送った記録のコメントの ID）の組。最新の追加の
    記録の後に結び付けが無ければ（結び付けを書けなかった・投入の要求が届かなかった）、追加の記録だけ（`entry` は None）。結び付けが
    別の承認のもの・外された項目のもの・追加の記録を指さないもの・指す記録が有効な追加の記録に無いもの（編集された・別の承認）は特定しない。
    組の項目が本当にマージされた項目かは、呼び手が GitHub の除外の出来事で確かめる（`_entry_merged`）。"""
    mine = _enqueues(records, approval)
    if not mine:
        return None
    entry = max(records.entries, key=lambda e: e.comment_id) if records.entries else None
    if entry is None or entry.comment_id < mine[-1].comment_id:
        return Link(mine[-1], None)
    if entry.approval != approval or entry.enqueue is None or _entry_removed(records, entry.entry_at):
        return None
    paired = [e for e in mine if e.comment_id == entry.enqueue and e.comment_id < entry.comment_id]
    return Link(paired[0], entry) if paired else None


def _entry_merged(removals: Optional[Sequence[tuple[str, str]]], entry_at: str) -> bool:
    """追加時刻 `entry_at` の項目がキューでマージされたと、PR がキューから外れた出来事 `removals`（`github_queue.queue_removals`）から
    確かめられるか。その時刻以後に理由 `merged` の出来事があり、`merged` 以外の出来事（GitHub・利用者・NDF が外した）が無いときだけ真
    （PR のキューの項目は同時に 1 つなので、外れずにマージまで残った項目と言える）。時刻が同じ・読めない出来事は確かめられないので偽。"""
    start = epoch_of(entry_at)
    if removals is None or start is None:
        return False
    merged = False
    for at, why in removals:
        when = epoch_of(at)
        if when is None:
            return False
        if why == github_queue.MERGED_REASON:
            merged = merged or when >= start
        elif when >= start:
            return False
    return merged


def config_drift(w: Any, number: int, method: Optional[str], merge_sha: Optional[str] = None, config: Optional[str] = None) -> str:
    """マージ直前のマージ先の設定のバージョンが承認時の値 `config`（結び付けの記録の値。無ければ `w.bound.config`）と同じなら `ok`、
    違えば `drift`、特定できなければ `unknown`。

    マージ後の設定は読まない。PR を適用する前のコミット（`github_queue.pre_merge_commit`）の設定を読むので、対象の PR 自身が設定を
    変えても `drift` にならず、後から設定が承認時の値に戻っても、マージの時点で違えば `drift` になる。`method` は投入時に追加の記録へ
    書いた方式（読めなければ None）で、マージ後の規則からは読まない。`merge_sha` は呼び手が読み済みのマージのコミット（無ければ PR を読む）。"""
    if method is None:
        return UNKNOWN
    approved = config if config is not None else w.bound.config
    sha, base_ref = merge_sha, w.pull.base_ref
    if not sha:
        try:
            pull = w.hub.pulls([number])[number]
        except GitHubError:  # 読めなければ突き合わせ不能
            return UNKNOWN
        if pull is None:
            return UNKNOWN
        sha, base_ref = pull.merge_sha, pull.base_ref
    return config_drift_at(w.hub, base_ref, github_queue.pre_merge_commit(w.hub, number, sha, method), approved)


def config_drift_at(hub: Any, base_ref: str, before: Optional[str], approved: Optional[str]) -> str:
    """適用前のコミット `before` の設定のバージョンが承認した値 `approved` と同じなら `ok`、違えば `drift`、どちらかの値が無い・
    設定を読めなければ `unknown`。"""
    if before is None or approved is None:
        return UNKNOWN
    try:
        oid = github_queue.config_oid_at(hub, base_ref, PROJECT_FILE, before)
    except GitHubError:  # 読めなければ突き合わせ不能
        return UNKNOWN
    return SAME if oid == approved else DRIFT


def stale_base_of(hub: Any, before: Optional[str], head: str) -> str:
    """適用前のコミット `before` を PR の HEAD `head` が含めば `ok`、含まなければ `true`（最新化していないままマージされた）、
    確かめられなければ `unknown`。比較の GET を 1 回打つ。"""
    if before is None:
        return UNKNOWN
    try:
        contains, compared = hub.compare_tip(before, head)
    except GitHubError:  # 読めなければ突き合わせ不能
        return UNKNOWN
    if contains:
        return SAME
    return STALE if compared else UNKNOWN  # 比べたコミットの無い応答は、含まないと言えない


def _rejection_at(w: Any, comments: Sequence[Authored]) -> Optional[release_approval.Trail]:
    """コメント `comments` だけがあった時点で、承認した提示への有効な最新の回答が却下なら、その回答。ほか（提示の更新・記録の欠落も）は None。"""
    shown, trails = merge_approval.release_records(comments, w.viewer, w.bound.head, w.hub.trusts)
    latest = release_approval.latest_presentation(shown, w.bound.head)
    if latest is None or latest.comment_id != w.bound.presentation:
        return None
    answered = release_approval.answer_chain(trails, latest).latest
    return answered if answered is not None and answered.answer == merge_approval.REJECTED else None


def _state_at(w: Any, comments: Sequence[Authored], held: bool) -> tuple[str, tuple[int, ...]]:
    """コメント `comments` だけがあった時点の承認の状態と、`yes` のときに判定に使った却下のコメントの ID: 有効なら `no`、承認した
    提示への有効な最新の回答が却下で、投入の時点（`held`）で承認が有効だったなら `yes`、ほか（提示の更新・書き手の違い・記録の欠落・
    投入の時点で承認が有効だったと言えない）は `unknown`。

    同じ提示への承認と却下が同じ前の回答で並んで書かれると、回答の連なりは却下を採り、承認を連なりから外す。そのため、承認が連なりに
    残るかでなく、投入の時点で有効だったか（`held`）と、この時点の有効な回答が却下かで判定する。"""
    if merge_approval.bound_void(comments, w.viewer, w.hub.trusts, w.bound) is None:
        return NO, ()
    rejection = _rejection_at(w, comments) if held else None
    return (YES, (rejection.comment_id,)) if rejection is not None else (UNKNOWN, ())


def _split_at_merge(found: Sequence[Authored], merged_at: Optional[str], floor: int) -> tuple[list[Authored], list[Authored]]:
    """コメントの一覧 `found` から、マージの時点にあったとみなすもの（ID が `floor` 以下か、作成がマージより前）と、それに時点を
    決められないもの（時刻がマージと同じ・読めない）を足した一覧。"""
    merged = epoch_of(merged_at)
    sure: list[Authored] = []
    possible: list[Authored] = []
    for c in found:
        at = epoch_of(c.created_at)
        if c.comment_id <= floor or (at is not None and merged is not None and at < merged):
            sure.append(c)
            possible.append(c)
        elif at is None or merged is None or at == merged:
            possible.append(c)
    return sure, possible


class Revocation(NamedTuple):
    """承認の取り消しの判定。`verdict` は `yes`・`no`・`unknown`、`rejected_by` は `yes` のときに判定に使った却下のコメントの ID（ほかは空）。"""

    verdict: str
    rejected_by: tuple[int, ...]


def revocation(w: Any, merged_at: Optional[str], seen: Optional[Sequence[Authored]] = None, anchor: int = 0) -> Revocation:
    """マージされた時刻 `merged_at` の時点で承認が取り消されていたかを、その時点までのコメントから判定し、根拠の却下の ID と一緒に返す。

    マージの後の回答（再承認・却下）は判定に入れない。コメントの ID が `anchor`（マージより前に書いた投入の追加の記録）か承認以下のものと、
    作成の時刻がマージより前のものを、マージの時点にあったとみなす。承認を書いた時点（承認以下のコメント）か `anchor` の時点の
    どちらかで承認が有効だったなら、承認が有効だったとする（投入の直前の確かめから追加の記録までの間に却下が入っても、
    取り消しを `unknown` にしない）。時刻がマージと同じ・読めないコメントは、入れても入れなくても結果が同じときだけその結果を返し、違えば `unknown`。
    根拠の却下は、マージの時点にあったとみなすコメントから取る。
    `seen` は呼び手が読み済みのコメントの一覧（無ければ読む。読めなければ `GitHubError`）。"""
    found = list(seen) if seen is not None else w.hub.comments(w.pull.number)
    floor = max(anchor, w.bound.approval)
    held = any(
        merge_approval.bound_void([c for c in found if c.comment_id <= cut], w.viewer, w.hub.trusts, w.bound) is None
        for cut in sorted({w.bound.approval, floor})
    )
    sure, possible = _split_at_merge(found, merged_at, floor)
    without, rejected_by = _state_at(w, sure, held)
    if len(possible) == len(sure) or _state_at(w, possible, held)[0] == without:
        return Revocation(without, rejected_by)
    return Revocation(UNKNOWN, ())


def revoked_before(w: Any, merged_at: Optional[str], seen: Optional[Sequence[Authored]] = None, anchor: int = 0) -> str:
    """`revocation` の判定の値（`yes`・`no`・`unknown`）だけを返す。"""
    return revocation(w, merged_at, seen, anchor).verdict


class PlainBinding(NamedTuple):
    """承認に結び付いた通常のマージで、承認と引数を照らす値。`approval`・`presentation` は回答と提示のコメントの ID、`config` は承認した
    設定のバージョン、`method` はマージの方式、`base`・`head` は承認したマージ先と HEAD。"""

    approval: int
    presentation: int
    config: str
    method: str
    base: str
    head: str


class PlainFound(NamedTuple):
    """通常のマージの突き合わせの結果。`outputs` は違いか `unknown` の項目だけ、`notes` は `summary` に添える注意の文、
    `revoked_by` は取り消しの判定に使った却下のコメントの ID。`revocation` は一覧を読んで判定した取り消しの値（読まなければ None。
    `anchor_unsettled` が判定し直さずに使う）。"""

    outputs: dict[str, Any]
    notes: list[str]
    revoked_by: tuple[int, ...]
    revocation: Optional[Revocation] = None


# 突き合わせの項目 → （違うときの注意の文, 確かめられないときの注意の文）
_PLAIN_NOTES = {
    "base_drift": ("マージされた先が承認したマージ先と違う", "マージされた先が承認したマージ先と同じか確かめられなかった"),
    "config_drift": ("マージ直前の設定が承認時と違う", "マージ直前の設定が承認時と同じか確かめられなかった"),
    "approval_revoked": ("マージより前に承認が取り消されていた", "承認の取り消しがマージより前かを確かめられなかった"),
    "stale_base": ("PR がマージ直前のマージ先の最新を含んでいなかった", "PR がマージ直前のマージ先の最新を含んでいたか確かめられなかった"),
}
# 判定の値 → `outputs` の値（違いの無い `ok`・`no` は載せない）
_PLAIN_SHOWN: dict[str, Any] = {DRIFT: DRIFT, UNKNOWN: UNKNOWN, YES: True, STALE: True}


def audit_keys(strict: bool) -> tuple[str, ...]:
    """通常のマージが突き合わせる項目のキー（最新化の `stale_base` は `strict` だけ）。"""
    return tuple(key for key in _PLAIN_NOTES if strict or key != "stale_base")


def plain_notes(outputs: Mapping[str, Any]) -> list[str]:
    """突き合わせの項目の違いと `unknown` の注意の文（`outputs` の並びの順）。"""
    return [_PLAIN_NOTES[key][value == UNKNOWN] for key, value in outputs.items() if key in _PLAIN_NOTES]


def _base_drift(merged_to: Optional[str], approved: str) -> str:
    if merged_to is None:
        return UNKNOWN
    return SAME if merged_to == approved else DRIFT


def plain_warnings(
    w: Any,
    basis: github_queue.MergedBasis,
    bound: PlainBinding,
    strict: bool,
    seen: Optional[Sequence[Authored]],
    anchor: int,
) -> PlainFound:
    """通常のマージの後に、マージ先・直前の設定・承認・（`strict` のときだけ）最新化を承認と突き合わせる。読めない項目は `unknown` で、
    マージの成否は変えない。

    `w.bound` は PR の今の値でなく承認した値で組んだ `merge_approval.BoundNow`。`basis` は呼び手が 1 回だけ読んだ値で、設定と最新化で
    共有する。`seen` はマージの後に読んだコメントの一覧（読めなければ None で、読み直さない）、`anchor` は `revocation` の `anchor`。"""
    revoked = Revocation(UNKNOWN, ()) if seen is None else revocation(w, basis.merged_at, seen, anchor)
    judged = {
        "base_drift": _base_drift(basis.base_ref, bound.base),
        "config_drift": config_drift_at(w.hub, basis.base_ref or bound.base, basis.before, bound.config),
        "approval_revoked": revoked.verdict,
        "stale_base": stale_base_of(w.hub, basis.before, bound.head) if strict else SAME,
    }
    outputs = {key: _PLAIN_SHOWN[verdict] for key, verdict in judged.items() if verdict in _PLAIN_SHOWN}
    return PlainFound(outputs, plain_notes(outputs), revoked.rejected_by, revoked if seen is not None else None)


def plain_result(number: int, merge_sha: str, found: PlainFound, how: str, note: str = "") -> dict:
    """通常のマージの `ok` の結果。違いは `outputs` に載せ（無ければ置かない）、`summary` の末尾に注意の文と添え書き `note` を足す。
    `how` は `metrics.merge`（`merged`・`already`）。"""
    done = github_merge.already_merged(number) if how == "already" else f"#{number} をマージした"
    summary = done + (f"（{'・'.join(found.notes)}）" if found.notes else "") + (f"。{note}" if note else "")
    done_result = result.result(TOOL, result.OK, summary, items=pr_items(number, merge_sha), metrics={"merge": how})
    if found.outputs:
        done_result["outputs"] = found.outputs
    return done_result


# --- 通常のマージの送信と突き合わせの記録（#4990） ------------------------------------------------------------------
#
# どちらの記録も `ndf:release-approval` を含まないので、CD の workflow の承認の検査は起動しない。マーカーがキューの記録と違うので、
# キューの記録の読み手（`merge_approval.queue_records_of`）はこの記録を数えない。

_BASE_LINE, _HEAD_LINE, _COMMIT_LINE = "承認したマージ先:", "承認した先頭:", "マージのコミット:"
_OUTPUTS_LINE, _REVOKED_LINE, _SEND_LINE, _ACTOR_LINE = "違い:", "根拠の却下:", "送信の記録:", "主体:"
_NO_DIFFERENCE, _UNATTRIBUTED = "違い無し", "確定していない"
# 突き合わせの項目 → 違いを確かめたときの `outputs` の値（ほかに載る値は `unknown` だけ）
_CONFIRMED: dict[str, Any] = {"base_drift": DRIFT, "config_drift": DRIFT, "approval_revoked": True, "stale_base": True}


class PlainSend(NamedTuple):
    """送信の記録（`ndf:merge-send`）1 件。"""

    comment_id: int
    created_at: Optional[str]
    binding: PlainBinding


class PlainCheck(NamedTuple):
    """突き合わせの記録（`ndf:merge-check`）1 件。`attributed` が偽なら、自分のマージの要求でマージしたと確かめずに書いた記録。"""

    comment_id: int
    binding: PlainBinding
    merge_sha: str
    outputs: dict[str, Any]
    revoked_by: tuple[int, ...]
    send_id: Optional[int]
    attributed: bool


class PlainHeld(NamedTuple):
    """判定を保留したマージの記録（`ndf:merge-held`）1 件。この承認の実行の要求がマージした事実だけを持ち、判定の値は持たない
    （返す値の選択に使わず、主体の確認にだけ数える）。"""

    comment_id: int
    binding: PlainBinding
    merge_sha: str


class Unconfirmed(NamedTuple):
    """編集の有無を確かめられず値に使わない記録 1 件。本文は書き換えられているかもしれないので、承認の値は持たず、コメントの ID と作成の
    時刻（REST の `created_at`。本文によらない）だけを持つ。"""

    comment_id: int
    created_at: str


class PlainRecords(NamedTuple):
    """PR の通常のマージの記録。`edited_checks` は、実行アカウントが書いた突き合わせの記録のうち、編集されたと分かり値に使わないものの数。
    `unconfirmed_checks`・`unconfirmed_sends` は、突き合わせ・送信の記録のうち、編集の有無を確かめられず値に使わないもの
    （編集されたとは言えないので `edited_checks` に混ぜない）。返す値を保留するかは `check_unsettled`・`send_unsettled` で決める。"""

    sends: tuple[PlainSend, ...]
    checks: tuple[PlainCheck, ...]
    edited_checks: int
    unconfirmed_checks: tuple[Unconfirmed, ...] = ()
    unconfirmed_sends: tuple[Unconfirmed, ...] = ()
    # 編集されていないと確かめた、判定を保留したマージの記録
    held: tuple[PlainHeld, ...] = ()


def _binding_lines(b: PlainBinding) -> str:
    heads = (merge_approval.APPROVAL_LINE, merge_approval.PRESENTED_LINE, merge_approval.CONFIG_LINE, merge_approval.METHOD_LINE)
    return "".join(f"{head} {value}\n" for head, value in zip((*heads, _BASE_LINE, _HEAD_LINE), b))


def render_send(b: PlainBinding) -> str:
    """送信の記録の本文。"""
    return f"{merge_approval.PLAIN_SEND_MARK}\n## 通常のマージの送信の記録\n\n{_binding_lines(b)}"


def render_check(b: PlainBinding, merge_sha: str, found: PlainFound, send_id: Optional[int], attributed: bool = True) -> str:
    """突き合わせの記録の本文。もう一度実行したときに記録を選ぶ値をすべて写すので、送信の記録が失われても読める。"""
    outputs = json.dumps(found.outputs, ensure_ascii=False) if found.outputs else _NO_DIFFERENCE
    revoked = f"{_REVOKED_LINE} {', '.join(str(i) for i in found.revoked_by)}\n" if found.revoked_by else ""
    sent = f"{_SEND_LINE} {int(send_id)}\n" if send_id is not None else ""
    actor = "" if attributed else f"{_ACTOR_LINE} {_UNATTRIBUTED}\n"
    return (
        f"{merge_approval.PLAIN_CHECK_MARK}\n## 通常のマージの突き合わせの記録\n\n{_binding_lines(b)}{_COMMIT_LINE} {merge_sha}\n"
        f"{_OUTPUTS_LINE} {outputs}\n{revoked}{sent}{actor}"
    )


def render_held(b: PlainBinding, merge_sha: str, send_id: Optional[int]) -> str:
    """判定を保留したマージの記録の本文。この実行の要求がマージした事実（承認の値・マージのコミット・送信の記録）だけを書き、
    判定の値（「違い:」）は書かない。"""
    sent = f"{_SEND_LINE} {int(send_id)}\n" if send_id is not None else ""
    return f"{merge_approval.PLAIN_HELD_MARK}\n## 通常のマージの記録（判定は保留）\n\n{_binding_lines(b)}{_COMMIT_LINE} {merge_sha}\n{sent}"


# 記録の値の欄の見出し。値は承認・GitHub から写した構造化した値（コメントの ID・設定のバージョン・方式・ブランチ名・コミット・
# 決まった語の違い）で、自由記述を含まない
_VALUE_HEADS = frozenset(
    {
        merge_approval.APPROVAL_LINE,
        merge_approval.PRESENTED_LINE,
        merge_approval.CONFIG_LINE,
        merge_approval.METHOD_LINE,
        _BASE_LINE,
        _HEAD_LINE,
        _COMMIT_LINE,
        _OUTPUTS_LINE,
        _REVOKED_LINE,
        _SEND_LINE,
        _ACTOR_LINE,
    }
)


def record_values(body: str) -> list[tuple[int, int]]:
    """記録の本文（`render_send`・`render_check`）のうち、値の欄（見出しの後ろから行末まで）の範囲。`Publisher.comment_unchanged` の
    `steady` に渡し、書き先のリポジトリで公開済みのブランチ名などの値を手元のアカウント名と照らさない（秘密の形・秘密の環境変数の値・
    メールなどは検査する）。"""
    spans: list[tuple[int, int]] = []
    at = 0
    for line in body.splitlines(keepends=True):
        head, colon, _ = line.partition(":")
        if colon and head + colon in _VALUE_HEADS:
            spans.append((at + len(head) + 1, at + len(line.rstrip("\n"))))
        at += len(line)
    return spans


def _fields(body: str) -> dict[str, str]:
    """本文の「見出し: 値」の行を、見出し（`:` まで）ごとに読む。同じ見出しは最初の行を採る。"""
    out: dict[str, str] = {}
    for line in body.splitlines():
        head, colon, value = line.partition(":")
        if colon:
            out.setdefault(head + colon, value.strip())
    return out


def _number(value: Optional[str]) -> Optional[int]:
    return int(value) if value is not None and value.isdigit() else None


def _binding_of(fields: dict[str, str]) -> Optional[PlainBinding]:
    approval = _number(fields.get(merge_approval.APPROVAL_LINE))
    presentation = _number(fields.get(merge_approval.PRESENTED_LINE))
    heads = (merge_approval.CONFIG_LINE, merge_approval.METHOD_LINE, _BASE_LINE, _HEAD_LINE)
    texts = [fields[head] for head in heads if head in fields and fields[head]]
    if approval is None or presentation is None or len(texts) != len(heads):
        return None
    return PlainBinding(approval, presentation, *texts)


def _differences_of(value: Optional[str]) -> Optional[dict[str, Any]]:
    """「違い:」の値。突き合わせの記録が書かない項目・値を持てば None（壊れた記録は数えない）。"""
    if value is None:
        return None
    if value == _NO_DIFFERENCE:
        return {}
    try:
        got = json.loads(value)
    except ValueError:
        got = None
    if not isinstance(got, dict) or not got:
        return None
    known = all(
        key in _CONFIRMED and (v == UNKNOWN or (type(v) is type(_CONFIRMED[key]) and v == _CONFIRMED[key])) for key, v in got.items()
    )
    return got if known else None


def _plain_send_of(c: Authored) -> Optional[PlainSend]:
    binding = _binding_of(_fields(c.body))
    return PlainSend(c.comment_id, c.created_at, binding) if binding is not None else None


def _plain_check_of(c: Authored) -> Optional[PlainCheck]:
    fields = _fields(c.body)
    binding, merge_sha = _binding_of(fields), fields.get(_COMMIT_LINE)
    outputs = _differences_of(fields.get(_OUTPUTS_LINE))
    if binding is None or not merge_sha or outputs is None:
        return None
    listed = fields[_REVOKED_LINE].split(",") if _REVOKED_LINE in fields else []
    revoked = tuple(int(i) for i in (v.strip() for v in listed) if i.isdigit())
    attributed = fields.get(_ACTOR_LINE) != _UNATTRIBUTED
    return PlainCheck(c.comment_id, binding, merge_sha, outputs, revoked, _number(fields.get(_SEND_LINE)), attributed)


def _plain_held_of(c: Authored) -> Optional[PlainHeld]:
    fields = _fields(c.body)
    binding, merge_sha = _binding_of(fields), fields.get(_COMMIT_LINE)
    return PlainHeld(c.comment_id, binding, merge_sha) if binding is not None and merge_sha else None


def _by_viewer(c: Authored, viewer: Viewer) -> bool:
    return viewer.account_id > 0 and c.author_id == viewer.account_id and c.comment_id > 0


def _record_candidate(c: Authored, viewer: Viewer) -> bool:
    """値に使うかを編集の情報で確かめる必要があるコメント（実行アカウントが書き、REST で編集されておらず、記録のマーカーを含む）。"""
    marks = (merge_approval.PLAIN_SEND_MARK, merge_approval.PLAIN_CHECK_MARK, merge_approval.PLAIN_HELD_MARK)
    marked = any(mark in c.body for mark in marks)
    return _by_viewer(c, viewer) and not c.edited and marked and release_approval.TRAIL_MARK not in c.body


def edit_targets(comments: Sequence[Authored], viewer: Viewer, send_for: Optional[PlainBinding] = None) -> list[dict]:
    """`github_rules.comment_edits_of` へ渡す、記録の候補のコメント（`node_id` だけの dict）。候補が無ければ空で、呼び手は照会しない。

    照会を記録の候補に絞るので、普通は PR 1 件の読み取りにつき GraphQL が 1 回（候補 100 件ごとに 1 回）、記録が無ければ 0 回で済む。
    送る前（`reusable_send` の検索）は `send_for` に今回の 6 つの値を渡し、その値の送信の記録だけを候補にする。使わない突き合わせの記録や
    別の承認の記録を照会しないためである。`node_id` を持たない候補は渡さず、`plain_records` では編集の有無が分からない記録として数える。"""
    out = []
    for c in comments:
        if not (_record_candidate(c, viewer) and c.node_id):
            continue
        sent = _plain_send_of(c) if send_for is not None and merge_approval.PLAIN_SEND_MARK in c.body else None
        if send_for is None or (sent is not None and sent.binding == send_for):
            out.append({"node_id": c.node_id})
    return out


def edit_flags(edits: Iterable[dict]) -> dict[int, bool]:
    """`github_rules.comment_edits_of` が返した編集の情報を、コメントの ID から「編集されたか」への対応にする。
    `lastEditedAt` があるか `includesCreatedEdit` が真なら編集された。"""
    out: dict[int, bool] = {}
    for e in edits:
        cid = e.get("comment_id")
        if isinstance(cid, int) and not isinstance(cid, bool):
            out[cid] = e.get("last_edited_at") is not None or e.get("includes_created_edit") is not False
    return out


def plain_records(comments: Sequence[Authored], viewer: Viewer, edited: Mapping[int, bool]) -> PlainRecords:
    """コメントの一覧から、実行アカウント `viewer` が書き、編集されていないと確かめた記録を読む（アカウント ID が 0 なら何も数えない）。

    `edited` は `edit_targets` の候補を `comment_edits_of` で読み、`edit_flags` で直した対応。REST の時刻は秒までなので、作成と同じ
    秒の編集は GraphQL の編集の情報でしか分からない（#4990）。REST か GraphQL で編集されたと分かった突き合わせの記録は `edited_checks`
    に、編集の情報が無い（照会で返らなかった・`node_id` が無い）記録は `unconfirmed_checks`・`unconfirmed_sends` に数え、どれも値に
    使わない。
    編集された記録は本文が書き換えられているかもしれないので、承認とマージのコミットを確かめずに数だけを持つ。"""
    sends: list[PlainSend] = []
    checks: list[PlainCheck] = []
    edited_checks = 0
    unconfirmed_checks: list[Unconfirmed] = []
    unconfirmed_sends: list[Unconfirmed] = []
    held: list[PlainHeld] = []
    for c in comments:
        if not _by_viewer(c, viewer):
            continue
        is_check = merge_approval.PLAIN_CHECK_MARK in c.body
        if c.edited or edited.get(c.comment_id) is True:
            edited_checks += is_check
            continue
        if release_approval.TRAIL_MARK in c.body:
            continue
        if c.comment_id not in edited:
            unknown = Unconfirmed(c.comment_id, c.created_at)
            unconfirmed_checks += [unknown] if is_check else []
            unconfirmed_sends += [unknown] if not is_check and merge_approval.PLAIN_SEND_MARK in c.body else []
            continue
        if merge_approval.PLAIN_HELD_MARK in c.body:
            found = _plain_held_of(c)
            held += [found] if found is not None else []
            continue
        value = _plain_send_of(c) if merge_approval.PLAIN_SEND_MARK in c.body else _plain_check_of(c) if is_check else None
        sends += [value] if isinstance(value, PlainSend) else []
        checks += [value] if isinstance(value, PlainCheck) else []
    return PlainRecords(tuple(sends), tuple(checks), edited_checks, tuple(unconfirmed_checks), tuple(unconfirmed_sends), tuple(held))


def _same_approval(recorded: PlainBinding, b: PlainBinding) -> bool:
    """記録の値が `b` と同じか。`b.method` が空（もう一度の実行。方式は引数でなく記録から取る）なら、方式を除く 5 つで照らす。"""
    return (recorded if b.method else recorded._replace(method="")) == b


def _points_to(given: str, recorded: str) -> bool:
    """引数の HEAD `given`（短い SHA・大文字を含む）が記録の完全な SHA `recorded` を指すか。初回の照らし合わせ（`git.sha_matches`）と同じ規則。
    SHA の形でない値は、どの記録も指さない。"""
    if git_parse.SHORT_SHA.match(given.strip().lower()) is None or git_parse.FULL_SHA.match(recorded.strip().lower()) is None:
        return False
    return git_parse.sha_matches(given, recorded)


def recorded_binding(records: PlainRecords, b: PlainBinding, merge_sha: str) -> PlainBinding:
    """引数の承認 `b` を、記録に保存した承認の値へ揃えたもの（PR の今の値からは補わない）。

    回答・提示・設定が同じで、`b.head` を渡していれば初回と同じ規則で指す HEAD、`b.base` を渡していれば同じマージ先の記録を、マージした
    実行の証拠の強い順に選ぶ: マージのコミット `merge_sha` の突き合わせの記録（`pick_check` と同じく最初のもの）→ 同じコミットの判定を保留した
    マージの記録 → 最も新しい送信の記録（マージされた送信の後は、同じ承認の送信は書かれない）。断られた送信の後にマージ先を変えて送り直した
    PR でも、断られた送信の記録がマージした実行の値を隠さない。選んだ記録のマージ先と HEAD の完全な値に置き換え、無ければ `b` のまま返す。"""

    def fits(r: PlainBinding) -> bool:
        return r[:3] == b[:3] and (not b.base or r.base == b.base) and (not b.head or _points_to(b.head, r.head))

    checks = [(c.comment_id, c.binding) for c in records.checks if c.merge_sha == merge_sha and fits(c.binding)]
    held = [(h.comment_id, h.binding) for h in records.held if h.merge_sha == merge_sha and fits(h.binding)]
    sends = [(s.comment_id, s.binding) for s in records.sends if fits(s.binding)]
    chosen = min(checks, default=None) or min(held, default=None) or max(sends, default=None)
    return b if chosen is None else b._replace(base=chosen[1].base, head=chosen[1].head)


def same_sends(records: PlainRecords, b: PlainBinding) -> list[PlainSend]:
    """承認 `b` の送信の記録（`b.method` が空なら方式を問わない）。"""
    return [s for s in records.sends if _same_approval(s.binding, b)]


def reusable_send(records: PlainRecords, b: PlainBinding) -> Optional[PlainSend]:
    """送る前に、書き足さずに使い回す送信の記録（6 つの値がすべて同じもの。無ければ None）。"""
    return max((s for s in records.sends if s.binding == b), key=lambda s: s.comment_id, default=None)


def _checks_of(records: PlainRecords, b: PlainBinding, merge_sha: str) -> list[PlainCheck]:
    """承認 `b` とマージのコミット `merge_sha` の突き合わせの記録（古い順）。"""
    mine = (c for c in records.checks if c.merge_sha == merge_sha and _same_approval(c.binding, b))
    return sorted(mine, key=lambda c: c.comment_id)


def pick_check(records: PlainRecords, b: PlainBinding, merge_sha: str) -> Optional[PlainCheck]:
    """もう一度実行したときに値を返す突き合わせの記録。主体を確定したかを問わず最初に書かれたもの（後の記録で返す値を変えない）。"""
    mine = _checks_of(records, b, merge_sha)
    return mine[0] if mine else None


def attributed_check(records: PlainRecords, b: PlainBinding, merge_sha: str) -> bool:
    """主体を確定した記録（突き合わせの記録か、判定を保留したマージの記録）があるか。返す値の選択には使わない。"""
    held = any(h.merge_sha == merge_sha and _same_approval(h.binding, b) for h in records.held)
    return held or any(c.attributed for c in _checks_of(records, b, merge_sha))


def check_unsettled(records: PlainRecords, chosen: Optional[PlainCheck]) -> bool:
    """編集の有無が分からない突き合わせの記録が、`pick_check` の選ぶ最初の記録を変えうるか。`chosen` より前に書かれた（ID が小さい）
    記録があるとき、`chosen` が None なら 1 件でもあるとき真。真なら呼び手は確定値を返さない。`chosen` より後の記録は最初の記録を
    変えないので数えない（後から書かれた記録の欠けで、初回の確定値を保留にしない）。"""
    return any(chosen is None or u.comment_id < chosen.comment_id for u in records.unconfirmed_checks)


def later_unsettled(records: PlainRecords, chosen: PlainCheck) -> bool:
    """`chosen` より後に書かれた、編集の有無が分からない突き合わせの記録があるか。返す値（`chosen` の値）は変えないが、後の記録に頼る
    知らせ（`later_confirmed` の違いと `attributed_check` の主体の確認）は、その記録を数えていないので欠けているかもしれない。
    真なら呼び手は `later_unconfirmed: true` を添える。"""
    return any(u.comment_id > chosen.comment_id for u in records.unconfirmed_checks)


def send_unsettled(records: PlainRecords, merged_at: Optional[str]) -> bool:
    """編集の有無が分からない送信の記録のうち、経路の証拠になりうる（マージより後と確かめられない）ものがあるか。`pick_send` と同じく、
    マージと同じ秒・時刻を読めない記録も含める。マージより後の記録だけなら偽（送信の記録が無いときと同じに扱う）。"""
    merged = epoch_of(merged_at)
    for u in records.unconfirmed_sends:
        at = epoch_of(u.created_at)
        if at is None or merged is None or at <= merged:
            return True
    return False


def anchor_candidates(records: PlainRecords, merged_at: Optional[str], anchor: int) -> tuple[int, ...]:
    """`pick_send` が経路の証拠を返した後に、`anchor` の代わりになりうる未確認の送信の記録の ID（マージより前と確かめられ、今の `anchor`
    より新しいもの）。本文は書き換えられているかもしれないので、承認の値では絞らず、作成の時刻と ID だけで選ぶ。マージの時刻を読めなければ
    空（`pick_send` は時刻が無ければ `anchor` を 0 にするので変わらない）。"""
    merged = epoch_of(merged_at)
    if merged is None:
        return ()
    out = []
    for u in records.unconfirmed_sends:
        at = epoch_of(u.created_at)
        if at is not None and at < merged and u.comment_id > anchor:
            out.append(u.comment_id)
    return tuple(out)


def anchor_unsettled(
    w: Any, records: PlainRecords, merged_at: Optional[str], seen: Sequence[Authored], anchor: int, now: Optional[Revocation] = None
) -> bool:
    """未確認の送信の記録を `anchor` に採ると、取り消しの判定（`revocation` の値と根拠の却下）が変わるか。変わる候補が 1 つでもあれば真で、
    呼び手は取り消しの判定を確定値として返さず、突き合わせの記録を書かない。候補が別の承認の記録でも、判定が変わらなければ偽（保留しない）。
    `seen` は呼び手が読み済みのコメントの一覧で、読み直さない。`now` は `anchor` で判定済みの値（あれば判定し直さない）。

    判定は `anchor` 以下の ID のコメントの範囲で決まるので、一覧のコメントの範囲が同じになる候補はまとめ、今の `anchor` と範囲の変わる
    候補だけを判定する。"""
    candidates = anchor_candidates(records, merged_at, anchor)
    if not candidates:
        return False
    ids = sorted({c.comment_id for c in seen})

    def cut(at: int) -> int:
        floor = max(at, w.bound.approval)
        return max((i for i in ids if i <= floor), default=0)

    changed = {cut(alt) for alt in candidates} - {cut(anchor)}
    if not changed:
        return False
    current = now if now is not None else revocation(w, merged_at, seen, anchor)
    return any(revocation(w, merged_at, seen, alt) != current for alt in sorted(changed))


def later_confirmed(records: PlainRecords, b: PlainBinding, merge_sha: str, chosen: PlainCheck) -> dict[str, Any]:
    """`chosen` で `unknown` か違い無しの項目のうち、後の突き合わせの記録が確かめた違い（値の型は `outputs` と同じ）。"""
    out: dict[str, Any] = {}
    for later in _checks_of(records, b, merge_sha):
        if later.comment_id <= chosen.comment_id:
            continue
        for key, value in later.outputs.items():
            if value != UNKNOWN and (key not in chosen.outputs or chosen.outputs[key] == UNKNOWN):
                out.setdefault(key, value)
    return out


def pick_send(records: PlainRecords, b: PlainBinding, merged_at: Optional[str]) -> tuple[Optional[PlainSend], int]:
    """経路の証拠に使う送信の記録と、`revocation` の `anchor`。

    マージより前と確かめられる記録があれば、最も新しいものとその ID。無ければ、前後を決められない記録（マージと同じ秒・時刻を
    読めない）を `anchor` 0 で返す。マージより後の記録は、`anchor` にするとマージの後の却下がマージの時点にあったことになるので使わず、ほかに無ければ
    `(None, 0)`。"""
    merged = epoch_of(merged_at)
    before: list[PlainSend] = []
    unordered: list[PlainSend] = []
    for sent in same_sends(records, b):
        at = epoch_of(sent.created_at)
        if at is None or merged is None or at == merged:
            unordered.append(sent)
        elif at < merged:
            before.append(sent)
    chosen = max(before or unordered, key=lambda s: s.comment_id, default=None)
    return chosen, chosen.comment_id if chosen is not None and before else 0


class Known(NamedTuple):
    """マージを確かめたときに読み済みの値（突き合わせで読み直さない）。`merge_sha` はマージのコミット、`seen` はコメントの一覧、
    `unbound` はこの実行が結び付けを書けないままマージされたと確かめたか（コメントを読めなくても結果に残す）。"""

    merge_sha: str = ""
    seen: Optional[Sequence[Authored]] = None
    unbound: bool = False


def _unknown_both(outputs: dict[str, Any], notes: list[str], why: str) -> None:
    outputs["config_drift"] = UNKNOWN
    outputs["approval_revoked"] = UNKNOWN
    notes.append(why)


def merged_warnings(w: Any, merged_at: Optional[str], known: Known = Known()) -> Optional[tuple[dict[str, Any], list[str]]]:
    """マージ済みの PR の突き合わせの結果 `outputs`（`config_drift` は `drift`・`unknown` のときだけ、`approval_revoked` は取り消しなら真、
    確かめられなければ `unknown`、`entry_unbound` はマージされた項目に承認の結び付けが無いとき真）と、`summary` の末尾に書く注意の文。

    マージされた項目の追加の記録の経路が `self` でなければ（同じ承認で、キューの検査が照らせる構成で入れ直した）None（突き合わせない）。
    マージされた項目を記録から特定できなければ、設定と承認のどちらも `unknown`。コメントを読めなければ、承認の取り消しを載せず、その旨を
    注意に書く（この実行が結び付けを書けなかったと確かめていれば、`entry_unbound` と、承認の `unknown` を載せる）。"""
    outputs: dict[str, Any] = {}
    notes: list[str] = []
    try:
        comments = list(known.seen) if known.seen is not None else w.hub.comments(w.pull.number)
    except GitHubError:
        if known.unbound:
            outputs["entry_unbound"] = True
            _unknown_both(outputs, notes, "マージされた項目に承認の結び付けが無く、コメントを読めず設定と承認を突き合わせられなかった")
            return outputs, notes
        outputs["config_drift"] = UNKNOWN
        notes.append("マージ直前の設定が承認時と同じか確かめられなかった")
        notes.append("承認の取り消しを確かめられなかった（コメントを読めない）")
        return outputs, notes
    link = merged_link(merge_approval.queue_records_of(comments, w.viewer.account_id), w.bound.approval)
    if link is not None and link.entry is not None and not _merged_as_bound(w, link.entry.entry_at):
        link = None  # マージされた項目と GitHub の出来事で確かめられない（外れた後に別の項目が入った・読めない）
    # 結び付けで対応を確かめた投入だけを、経路で突き合わせから外す（投入の記録だけでは、その投入がマージされた項目と言えない）
    if link is not None and link.entry is not None and link.enqueue.route != merge_method.SELF:
        return None
    if link is not None and link.entry is None:
        outputs["entry_unbound"] = True
        notes.append("マージされた項目に承認の結び付けが無い")
    if link is None or link.entry is None:
        _unknown_both(outputs, notes, "マージされた項目を投入の記録から特定できず、設定と承認を突き合わせられなかった")
        return outputs, notes
    drift = config_drift(w, w.pull.number, link.enqueue.merge_method, known.merge_sha, link.entry.config)
    if drift != SAME:
        outputs["config_drift"] = drift
        notes.append("マージ直前の設定が承認時と違う" if drift == DRIFT else "マージ直前の設定が承認時と同じか確かめられなかった")
    revoked = revoked_before(w, merged_at, comments, link.enqueue.comment_id)
    if revoked == YES:
        outputs["approval_revoked"] = True
        notes.append("マージより前に承認が取り消されていた")
    elif revoked == UNKNOWN:
        outputs["approval_revoked"] = UNKNOWN
        notes.append("承認の取り消しがマージより前かを確かめられなかった")
    return outputs, notes


def merged_result(w: Any, merged_at: Optional[str], detail: str, how: str = "merged", known: Known = Known()) -> dict:
    """マージ済みの PR の結果。NDF だけで照らす経路（`w.route` が `SELF`）なら、`outputs.queue_check` と、設定・承認の突き合わせの警告を足す。

    キューの検査の経路（`CHECKED`）と、マージされた項目をキューの検査が照らせる構成で入れた（追加の記録の経路が `self` でない）ときは
    突き合わせず、これまでの結果のまま（`merged_warnings`）。`known` は読み済みの値（`Known`）。"""
    plain = result.result(TOOL, result.OK, detail, items=pr_items(w.pull.number, known.merge_sha), metrics={"merge": how})
    found = merged_warnings(w, merged_at, known) if w.route == merge_method.SELF else None
    if found is None:
        return plain
    outputs, notes = found
    return {
        **plain,
        "summary": plain["summary"] + (f"（{'・'.join(notes)}）" if notes else ""),
        "outputs": {"queue_check": merge_method.SELF, **outputs},
    }


def _merged_as_bound(w: Any, entry_at: str) -> bool:
    """結び付けた項目（追加時刻 `entry_at`）がキューでマージされたと、PR の除外の出来事を 1 回読んで確かめられるか（読めなければ偽）。"""
    try:
        return _entry_merged(github_queue.queue_removals(w.hub, w.pull.number), entry_at)
    except GitHubError:  # noqa: NDF401 ネットワーク: 読めなければマージされた項目を確かめられないので、設定と承認を unknown にする
        return False


def merged_now(w: Any, detail: str, unbound: bool = False, found: Optional[Any] = None) -> dict:
    """外す途中でマージが確定した項目を、マージ後の突き合わせへ渡す（NDF だけで照らす経路）。`found` は外した結果（`Expiry`）で、外す側が
    読んだマージの時刻とコミットを持つ。マージのコミットを持たなければ時刻とコミットを読み直す。マージは外す前の照会で確かめ済みなので、
    読めなくても突き合わせへ渡す（時刻が要る承認の判定は `unknown` になり得る）。`unbound` はこの実行が結び付けを書けないままマージされたと
    確かめたか。"""
    merged_at, merge_sha = (found.merged_at, found.merge_sha) if found is not None else (None, "")
    if not merge_sha:
        try:
            state = release_config.read_pair_of(w.hub, w.pull).pull
            merged_at, merge_sha = state.merged_at, state.merge_sha
        except (release_config.PairMoved, GitHubError):  # 読めなくても、設定はマージのコミットを読み直して照らせる
            merged_at, merge_sha = None, ""
    return merged_result(w, merged_at, detail, known=Known(merge_sha, unbound=unbound))
