"""マージ済みの PR の、設定のバージョンと承認の突き合わせ（NDF だけで照らす経路。#5099）。`ci_queue` から分けた。

マージの後に、承認した条件のとおりにマージされたかを読む。マージは済んでいるので、読めない・特定できないことで成功を失敗にせず、
警告の値（`outputs.config_drift`・`outputs.approval_revoked`）で知らせる。方式・承認・設定は、マージされた項目に結び付いた記録
（投入時の追加の記録と、投入の応答の追加時刻で書いた結び付け）の値を使う（規則・設定はマージの後に変わり得るため）。マージされた項目を
記録から特定できなければ、どちらの警告も `unknown` にする（別の経路で成立したマージを、古い承認で照らし済みと報告しない）。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, NamedTuple, Optional

from ndf import cli
from ndf.adapters import github_merge, github_queue
from ndf.adapters.github import Authored
from ndf.adapters.github_limits import GitHubError
from ndf.contracts import result
from ndf.core import merge_approval, merge_method, release_approval, release_config
from ndf.core.production_merge import PROJECT_FILE
from ndf.domains.release.dispatch_decide import epoch_of

TOOL = cli.tool_of("ndf.ci_cli")
SAME, DRIFT, UNKNOWN = "ok", "drift", "unknown"
YES, NO = "yes", "no"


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
    try:
        sha, base_ref = merge_sha, w.pull.base_ref
        if not sha:
            pull = w.hub.pulls([number])[number]
            if pull is None:
                return UNKNOWN
            sha, base_ref = pull.merge_sha, pull.base_ref
        before = github_queue.pre_merge_commit(w.hub, number, sha, method)
        if before is None:
            return UNKNOWN
        oid = github_queue.config_oid_at(w.hub, base_ref, PROJECT_FILE, before)
    except GitHubError:
        return UNKNOWN
    return SAME if oid == approved else DRIFT


def _state_at(w: Any, comments: Sequence[Authored], held: bool) -> str:
    """コメント `comments` だけがあった時点の承認の状態: 有効なら `no`、承認した提示への有効な最新の回答が却下で、投入の時点
    （`held`）で承認が有効だったなら `yes`、ほか（提示の更新・書き手の違い・記録の欠落・投入の時点で承認が有効だったと言えない）は `unknown`。

    同じ提示への承認と却下が同じ前の回答で並んで書かれると、回答の連なりは却下を採り、承認を連なりから外す。そのため、承認が連なりに
    残るかでなく、投入の時点で有効だったか（`held`）と、この時点の有効な回答が却下かで判定する。"""
    if merge_approval.bound_void(comments, w.viewer, w.hub.trusts, w.bound) is None:
        return NO
    shown, trails = merge_approval.release_records(comments, w.viewer, w.bound.head, w.hub.trusts)
    latest = release_approval.latest_presentation(shown, w.bound.head)
    if latest is None or latest.comment_id != w.bound.presentation or not held:
        return UNKNOWN
    rejection = release_approval.answer_chain(trails, latest).latest
    return YES if rejection is not None and rejection.answer == merge_approval.REJECTED else UNKNOWN


def revoked_before(w: Any, merged_at: Optional[str], seen: Optional[Sequence[Authored]] = None, anchor: int = 0) -> str:
    """マージされた時刻 `merged_at` の時点で承認が取り消されていたかを、その時点までのコメントから `yes`・`no`・`unknown` で返す。

    マージの後の回答（再承認・却下）は判定に入れない。コメントの ID が `anchor`（マージより前に書いた投入の追加の記録）か承認以下のものと、
    作成の時刻がマージより前のものを、マージの時点にあったとみなす。承認を書いた時点（承認以下のコメント）か `anchor` の時点の
    どちらかで承認が有効だったなら、承認が有効だったとする（投入の直前の確かめから追加の記録までの間に却下が入っても、
    取り消しを `unknown` にしない）。時刻がマージと同じ・読めないコメントは、入れても入れなくても結果が同じときだけその結果を返し、違えば `unknown`。
    `seen` は呼び手が読み済みのコメントの一覧（無ければ読む。読めなければ `GitHubError`）。"""
    found = list(seen) if seen is not None else w.hub.comments(w.pull.number)
    merged = epoch_of(merged_at)
    floor = max(anchor, w.bound.approval)
    held = any(
        merge_approval.bound_void([c for c in found if c.comment_id <= cut], w.viewer, w.hub.trusts, w.bound) is None
        for cut in sorted({w.bound.approval, floor})
    )
    sure: set[int] = set()
    unsure: set[int] = set()
    for c in found:
        at = epoch_of(c.created_at)
        if c.comment_id <= floor or (at is not None and merged is not None and at < merged):
            sure.add(c.comment_id)
        elif at is None or merged is None or at == merged:
            unsure.add(c.comment_id)
    without = _state_at(w, [c for c in found if c.comment_id in sure], held)
    if not unsure:
        return without
    within = _state_at(w, [c for c in found if c.comment_id in sure or c.comment_id in unsure], held)
    return without if within == without else UNKNOWN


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
