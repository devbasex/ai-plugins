"""マージの承認の証跡（マーカー `ndf:merge-approval`）の行を組み、読み、判定し、書く（#4409 の決定 7）。

`ndf ci merge`・`ndf ci answer` と、工程の承認ゲート（`progress.gate`）・承認ゲートの直前の MVV 判定（`domains.records.mvv_gate`）・
リリースの手順（`domains.release.trail`）が同じ行の形と判定を使う。工程（`ndf.progress`）とドメイン（`ndf.domains`）の
両方から読むので、その下の層に置く。証跡を書けないときの例外 `TrailError` もここが持つ（担い手の語は `core.approval_words`）。

承認の対象は 4 つの値（ベースリポジトリ・PR の番号・マージ先・HEAD）で、証跡の行はその対象・回答・担い手・
「本番へ反映されるか」・回答の記録の識別子を持つ。

`release-steps answer` は、利用者の回答の SSOT（`ndf:release-approval`）から写しを作る（#4795 の決定 2）。写しは行「元の回答:」に
SSOT のコメントの ID を持ち、`ndf ci merge` は元の回答が今の HEAD への最新の提示への有効な最新の回答で、承認のときだけ数える（I1）。
写しを書くかの規則（I4）は `write_answer_row` の 1 か所に置き、`ndf ci answer` も同じ関数で書く（決定 3）。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import NamedTuple, Optional, Sequence

from ndf import identity
from ndf.adapters.github import Authored, GitHub, GitHubError, Viewer
from ndf.adapters.github_merge import REMOVED, Dequeued
from ndf.adapters.publish import Publisher
from ndf.core import release_approval
from ndf.core.approval_words import ANSWERS, APPROVED, BY_CHOICES, BY_LINE, MVV_BY, REJECTED, USER_BY, By  # noqa: F401

# マージの承認の証跡のマーカー（#4409 の決定 7）。リリースの PR の証跡（`ndf:release-approval`）と別で、`ndf ci merge` だけが読む。
# CD の workflow の承認の検査はリリースのマーカーを含むコメントだけで起動するので、この文字列はそれを含まない
MERGE_MARK = f"<!-- {identity.MERGE_MARK_WORD} -->"
MERGE_HEADING = "## マージの承認の証跡"
ANSWER_LINE = "回答:"
TARGET_LINE = "対象:"
# 「本番へ反映される:」の見出しは提示の行と同じ（`release_approval.PRODUCTION_LINE`）
PRODUCTION_LINE = release_approval.PRODUCTION_LINE
RECORD_LINE = "回答の記録:"
# 写しの元の回答（SSOT のコメントの ID）。写しでない証跡（工程の承認ゲート・MVV 判定・`ndf ci answer`）は持たない
ORIGIN_LINE = "元の回答:"
# 写しの記録の識別子の接頭辞（`release-approval:<元の回答のコメントの ID>`。打ち直しで写しを重ねない）
COPY_RECORD = "release-approval"
# 書き込みの結果（`release-steps answer` の `outputs.merge_approval`）
WRITTEN, ALREADY, NOT_REQUIRED, FAILED = "written", "already", "not_required", "failed"
_YES, _NO = "はい", "いいえ"
_TARGET = re.compile(r"^`(?P<repo>[^`]+)` (?P<number>\d+) `(?P<base>[^`]+)` `(?P<head>[^`]+)`$")
# 承認資料の、承認でマージが本番へ反映され得ることを示す行（`ndf ci ask`・`ndf ci merge` と工程の承認ゲートの承認資料が使う）
PRODUCTION_MATERIAL_LINE = "この承認で PR がマージされ、本番へ反映され得る"
# 担い手 `mvv` の証跡を数えるのは、MVV 判定の記録（`progress.gate.checks.note` の見出し）と同じコメントだけ
MVV_NOTE_HEADING = "## MVV 判定（"


class MergeTarget(NamedTuple):
    """承認を結び付ける 4 つの値（ベースリポジトリ・PR の番号・マージ先・HEAD）。`repo` は大文字小文字を区別せずに比べる。"""

    repo: str
    number: int
    base: str
    head: str

    def same(self, other: "MergeTarget") -> bool:
        return (self.repo.lower(), self.number, self.base, self.head) == (other.repo.lower(), other.number, other.base, other.head)


class MergeRow(NamedTuple):
    """マージの承認の証跡の 1 行。`production` は承認資料に示した「本番へ反映されるか」、`record_id` は回答の記録の識別子。"""

    answer: str
    by: str
    target: MergeTarget
    production: bool
    record_id: str
    # 写しの元の回答（SSOT のコメントの ID）。写しでなければ None
    origin: Optional[int] = None
    # 読んだ証跡のコメントの ID（書くときは使わない。並びの比較に使う）
    comment_id: int = 0
    # 本文の最後へ足す行（会話で受けた回答を引き継いだときの回答者・取り込んだ主体など。読む側は数えない。#4795）
    note: str = ""


def copy_record(origin: int) -> str:
    """元の回答 `origin` から作る写しの記録の識別子。"""
    return f"{COPY_RECORD}:{int(origin)}"


def render_merge_row(row: MergeRow) -> str:
    """証跡のコメントの本文（マーカーと行）。"""
    t = row.target
    origin = f"{ORIGIN_LINE} {int(row.origin)}\n" if row.origin is not None else ""
    return (
        f"{MERGE_MARK}\n{MERGE_HEADING}\n\n{ANSWER_LINE} {row.answer}\n{BY_LINE} {row.by}\n"
        f"{TARGET_LINE} `{t.repo}` {int(t.number)} `{t.base}` `{t.head}`\n"
        f"{PRODUCTION_LINE} {_YES if row.production else _NO}\n{RECORD_LINE} {row.record_id}\n{origin}{row.note}"
    )


def _line(body: str, head: str) -> str | None:
    for line in body.splitlines():
        if line.startswith(head):
            return line[len(head) :].strip()
    return None


def _parse_merge_row(body: str) -> MergeRow | None:
    """本文の証跡の行。マーカーが無い・行が読めなければ None（数えない）。"""
    if MERGE_MARK not in body:
        return None
    answer, by, target = _line(body, ANSWER_LINE), _line(body, BY_LINE), _line(body, TARGET_LINE)
    production, record, origin = _line(body, PRODUCTION_LINE), _line(body, RECORD_LINE), _line(body, ORIGIN_LINE)
    got = _TARGET.match(target) if target is not None else None
    if answer not in ANSWERS or by not in BY_CHOICES or got is None or production not in (_YES, _NO) or not record:
        return None
    if by == MVV_BY and MVV_NOTE_HEADING not in body:
        return None
    if origin is not None and (not origin.isdigit() or record != copy_record(int(origin))):
        return None  # 写しの元の回答と記録の識別子が食い違う行は数えない
    t = MergeTarget(got["repo"], int(got["number"]), got["base"], got["head"])
    return MergeRow(str(answer), str(by), t, production == _YES, str(record), int(origin) if origin is not None else None)


# token の利用者を読めないときの理由（`approval_stale` と別の止まり方にする。承認し直しても数えられないため）
NO_LOGIN = (
    "この token の利用者のアカウント ID を読めない（GitHub の GraphQL の viewer が空）ので、マージの承認の証跡の書き手を照らせず、"
    "証跡を数えも書きもしない。利用者を読める token（利用者の個人の token か GitHub App の token）で打ち直す"
)


def same_writer(c: Authored, viewer: Viewer) -> bool:
    """コメント `c` の書き手が token の利用者 `viewer` か。GitHub が発行するアカウント ID で比べる。

    名前（login）では比べない。個人アカウントと GitHub App は名前の空間が別で、ボット `<名前>[bot]` と同じ名前の
    個人アカウント `<名前>` を作れるため、名前を寄せて比べると別のアカウントの証跡を数える。"""
    return viewer.account_id > 0 and c.author_id == viewer.account_id


def counted_rows(comments: Sequence[Authored], viewer: Viewer) -> list[MergeRow]:
    """読んだコメントの一覧（古い順）から数える証跡を古い順に返す。書き手が `viewer`（`ndf ci merge` を打つ token の利用者）と
    同じアカウントで、編集されていないコメントだけを数える（書き込み権限を持つだけの別の人のコメントは数えない）。

    `viewer` のアカウント ID が読めていない（0）なら、数えずに `TrailError`（理由は `NO_LOGIN`）。"""
    if viewer.account_id <= 0:
        raise TrailError(NO_LOGIN)
    rows = []
    for c in comments:
        if c.edited or not same_writer(c, viewer):
            continue
        row = _parse_merge_row(c.body)
        if row is not None:
            rows.append(row._replace(comment_id=c.comment_id))
    return rows


def merge_rows(hub: GitHub, number: int, viewer: Viewer) -> list[MergeRow]:
    """PR のコメントから数える証跡を古い順に返す（`counted_rows`）。利用者を読めなければ、コメントを読まずに `TrailError`。"""
    if viewer.account_id <= 0:
        raise TrailError(NO_LOGIN)
    return counted_rows(hub.comments(number), viewer)


class BoundNow(NamedTuple):
    """`bound_void` が照らす今の値。`presentation`・`approval` は `ndf ci merge` が受けた提示と承認した回答のコメントの ID、
    `head`・`base` は今の PR の HEAD とマージ先、`config` はマージ先の設定の blob の oid、`merger` は `ndf ci merge` が担う主体の値。"""

    presentation: int
    approval: int
    head: str
    base: str
    config: Optional[str]
    merger: str


class OriginState(NamedTuple):
    """SSOT 1 件の I1 の判定。`counts` はその写しを承認に数えるか、`rejected_in_chain` はその SSOT が先の承認を取り消す却下か、
    `order` は並びの比較に使う位置（SSOT のコメントの ID）、`effective` は今の HEAD への最新の提示への有効な最新の回答か。"""

    counts: bool
    rejected_in_chain: bool
    order: int
    effective: bool = False


def release_records(
    comments: Sequence[Authored], viewer: Viewer, head: str, trusts: Callable[[Authored], bool]
) -> tuple[list[release_approval.Presentation], list[release_approval.Trail]]:
    """コメントの一覧から、提示（信用する書き手 `trusts` か `viewer` が書いたもの）と、HEAD `head` への SSOT（`viewer` が書いたもの）を
    読む。どちらも編集されていないものだけ。`viewer` のアカウント ID を読めなければ `TrailError`（`NO_LOGIN`）。"""
    if viewer.account_id <= 0:
        raise TrailError(NO_LOGIN)
    trails: list[release_approval.Trail] = []
    shown: list[release_approval.Presentation] = []
    for i, c in enumerate(comments):
        if c.edited or c.comment_id <= 0:
            continue
        presented = release_approval.request_in(c, i)
        if presented is not None:
            if same_writer(c, viewer) or trusts(c):
                shown.append(presented)
            continue
        if not same_writer(c, viewer):
            continue
        found = release_approval.trail_of(c, i)
        if found is not None and found.sha == head:
            trails.append(found)
    return shown, trails


def bound_void(
    comments: Sequence[Authored],
    viewer: Viewer,
    trusts: Callable[[Authored], bool],
    now: BoundNow,
) -> Optional[str]:
    """提示に結び付いたマージのコマンド（`ndf ci merge` の `--presentation`・`--approval`）の回答が、今の有効な承認でなければ理由の文
    （#4795 の「承認を却下へ変えた後に古いマージのコマンドを打つ場合」）。有効なら None。

    有効とは、`now.presentation` の提示が今の HEAD への最新の提示で、提示を `viewer` が書き、提示が固定したマージ先・設定のバージョン・
    主体が今の値と同じで、その提示への有効な最新の回答（`answer_chain`）が `now.approval` の承認であることである。承認が要るかに
    よらず照らす（届け先が手動だけの設定でも、却下の後の古いコマンドでマージしない）。"""
    shown, trails = release_records(comments, viewer, now.head, trusts)
    latest = release_approval.latest_presentation(shown, now.head)
    if latest is None or latest.comment_id != now.presentation:
        return f"提示 {now.presentation} が今の HEAD {now.head[:12]} への最新の提示でない"
    if latest.author_id != viewer.account_id:
        return f"提示 {now.presentation} を token と別のアカウントが書いた"
    fixed = latest.fixed
    if fixed is not None and (fixed.base, fixed.config, fixed.merger) != (now.base, now.config, now.merger):
        return f"提示 {now.presentation} が固定したマージ先・設定のバージョン・マージする主体が今の値と違う"
    chain = release_approval.answer_chain(trails, latest)
    if chain.latest is None or chain.latest.comment_id != now.approval or chain.latest.answer != APPROVED:
        got = "無い" if chain.latest is None else f"{chain.latest.comment_id}（{chain.latest.answer}）"
        return f"提示 {now.presentation} への有効な最新の回答が {now.approval} の承認でない（今は {got}）"
    return None


def origin_states(
    comments: Sequence[Authored], viewer: Viewer, now: MergeTarget, trusts: Callable[[Authored], bool]
) -> dict[int, OriginState]:
    """今の HEAD への SSOT ごとの I1 の判定（キーは SSOT のコメントの ID）。SSOT は書き手が `viewer` と同じアカウントで、
    編集されていないものだけを読む。写しを数えるのは、元の回答が今の HEAD への最新の提示への有効な最新の回答（`answer_chain`）で、
    利用者の承認のときだけである。却下は、最新の提示への回答の連なりで除かれたもの（規則 2・5）を除き、先の承認を取り消す。

    最新の提示は、`release-steps present`・`answer`・CD の判定（`approval_decide.judge`）と同じ範囲から決める。信用する書き手
    （`trusts`。ふつうは `GitHub.trusts`）が書き、編集されていない提示をすべて候補にする。token と別のアカウントが同じ HEAD へ
    新しい資料で提示し直したら、前の提示への承認の写しを数えない（承認を取り直さずにマージしない）。"""
    shown, trails = release_records(comments, viewer, now.head, trusts)
    latest = release_approval.latest_presentation(shown, now.head)
    chain = release_approval.answer_chain(trails, latest) if latest is not None else release_approval.Chain(None, frozenset())
    answered = {t.order for t in release_approval.answers_to(trails, latest)} if latest is not None else set()
    out = {}
    for t in trails:
        effective = chain.latest is not None and t.order == chain.latest.order
        counted = t.order in chain.members or t.order not in answered
        out[t.comment_id] = OriginState(effective and t.answer == APPROVED, t.answer == REJECTED and counted, t.comment_id, effective)
    return out


def merge_judgment(rows: Sequence[MergeRow], now: MergeTarget, origins: Optional[Mapping[int, OriginState]] = None) -> MergeRow | None:
    """今の承認の対象 `now` への、「本番へ反映される: はい」の承認とすべての却下のうち、最新の 1 件が承認ならその行。
    無いか却下なら None。却下は本番へ反映されない期間のものも先の承認を取り消す。

    写し（`origin` を持つ行）の承認は、`origins` が「数える」とした元の回答のものだけを候補にし、並びは写しのコメントでなく
    元の回答の投稿の順で比べる。`origins` の却下（`rejected_in_chain`）は、写しが無くても同じ順で先の承認を取り消す（I1）。"""
    states = origins if origins is not None else {}
    events: list[tuple[int, Optional[MergeRow]]] = []
    for r in rows:
        if not r.target.same(now):
            continue
        state = states.get(r.origin) if r.origin is not None else None
        if r.answer != APPROVED:
            events.append((state.order if state is not None else r.comment_id, r))
        elif r.production and (r.origin is None or (state is not None and state.counts)):
            events.append((state.order if state is not None else r.comment_id, r))
    events.extend((s.order, None) for s in states.values() if s.rejected_in_chain)
    events.sort(key=lambda e: e[0])
    last = events[-1][1] if events else None
    return last if last is not None and last.answer == APPROVED else None


def write_answer_row(hub: GitHub, row: MergeRow, viewer: Viewer, reaches: bool, seen: Optional[Sequence[Authored]] = None) -> str:
    """利用者の回答をマージの承認の証跡に書く（決定 3。`ndf ci answer` と `release-steps answer` が使う）。

    承認で `reaches`（マージが本番へ反映されるか）が偽なら、読む側が無いので書かずに `NOT_REQUIRED`。却下は `reaches` によらず
    書く（同じ対象への先の承認を、設定が自動の反映へ戻った後も取り消す）。同じ記録の識別子の証跡があれば書かずに `ALREADY`、
    書けば `WRITTEN`。値が不正・`viewer` のアカウント ID を読めなければ `TrailError`。投稿の失敗は `GitHubError` のまま送出する。"""
    if row.answer not in ANSWERS or row.by not in BY_CHOICES:
        raise TrailError(f"#{row.target.number} の証跡の回答 {row.answer!r}・担い手 {row.by!r} を書けない")
    if row.answer == APPROVED and not reaches:
        return NOT_REQUIRED
    found = counted_rows(seen if seen is not None else hub.comments(row.target.number), viewer)
    if any(r.record_id == row.record_id for r in found):
        return ALREADY
    Publisher(hub).comment(row.target.number, render_merge_row(row))
    return WRITTEN


def write_merge_row(hub: GitHub, row: MergeRow, viewer: Viewer) -> bool:
    """同じ `record_id` の証跡が無ければ投稿して真、あれば投稿せずに偽（送り直しで重ならない）。値が不正なら `TrailError`。

    `viewer` のアカウント ID が読めていなければ、重なりを確かめられないので投稿せずに `TrailError`（`merge_rows` が投げる）。"""
    if row.answer not in ANSWERS or row.by not in BY_CHOICES:
        raise TrailError(f"#{row.target.number} の証跡の回答 {row.answer!r}・担い手 {row.by!r} を書けない")
    if any(r.record_id == row.record_id for r in merge_rows(hub, row.target.number, viewer)):
        return False
    Publisher(hub).comment(row.target.number, render_merge_row(row))
    return True


class TrailError(Exception):
    """証跡を書けない・書いた回答が判定に届かない・HEAD が提示から動いた・書き手が回答の手順でない。"""


# 承認の後に対象が変わって止まるときの停止理由の種類（`ndf ci merge` と `release-steps answer --by mvv` が返す）
STALE_KIND = "approval_stale"


class JudgmentStale(TrailError):
    """MVV 判定の後に HEAD・マージ先・設定が変わった（判定を取り直す。`release-steps` は `approval_stale` で止まる。#4795）。"""


# --- キューの記録（#4795 の「キューへの追加の記録」「キュー項目と承認の結び付け」「確かめた項目にだけ外す」） ---------------
#
# 提示に結び付いたマージ（`ndf ci merge --approval`）がキューを使うときに PR へ書くコメント。どれも `ndf:release-approval` を
# 含まないので、CD の workflow の承認の検査は起動しない。数えるのは、照らす書き手（`writer`）が書き、編集されていないものだけ。

_NS = identity.FIXED_WORDS["workflow_namespace"]
ENQUEUE_MARK = f"<!-- {_NS}:merge-queue-enqueue -->"
ENTRY_MARK = f"<!-- {_NS}:merge-queue-entry -->"
DEQUEUE_MARK = f"<!-- {_NS}:merge-queue-dequeue -->"
DEQUEUE_RESULT_MARK = f"<!-- {_NS}:merge-queue-dequeue-result -->"
APPROVAL_LINE, TURN_LINE, PRESENTED_LINE = "承認:", "順番:", "提示:"
CONFIG_LINE, ENTRY_LINE = release_approval.CONFIG_LINE, "追加時刻:"
CHECKED_LINE, BASIS_LINE, WHY_LINE = "確かめた項目の追加時刻:", "根拠の回答:", "理由:"
INTENT_LINE, RESULT_LINE, REMOVED_AT_LINE = "意図:", "結果:", "外れた項目の追加時刻:"
UNCHECKED = "なし（項目を確かめずに外す）"
UNKNOWN_AT = "不明"


class QueueEnqueue(NamedTuple):
    """キューへの追加の記録（追加の要求を送る直前に書く）。`turn` は「順番:」の値（無ければ None。ほかと重ならない 1 回に数える）。"""

    comment_id: int
    approval: int
    turn: Optional[int]
    created_at: str


class QueueEntry(NamedTuple):
    """キュー項目と承認の結び付け。`entry_at` はその項目の追加時刻、`author_id` は書き手のアカウント ID。"""

    comment_id: int
    approval: int
    presentation: int
    config: Optional[str]
    entry_at: str
    author_id: int


class QueueIntent(NamedTuple):
    """外す意図の記録。`entry_at` は確かめた項目の追加時刻（確かめずに外すなら None）、`basis` は根拠にした回答の ID。"""

    comment_id: int
    entry_at: Optional[str]
    basis: int


class QueueResult(NamedTuple):
    """外した結果の記録。`intent` は意図の記録のコメントの ID、`entry_at` は実際に外れた項目の追加時刻（不明なら None）。"""

    comment_id: int
    intent: int
    result: str
    entry_at: Optional[str]


class QueueRecords(NamedTuple):
    enqueues: tuple[QueueEnqueue, ...] = ()
    entries: tuple[QueueEntry, ...] = ()
    intents: tuple[QueueIntent, ...] = ()
    results: tuple[QueueResult, ...] = ()


def _int_line(body: str, head: str) -> Optional[int]:
    got = _line(body, head)
    return int(got) if got is not None and got.isdigit() else None


def render_enqueue(approval: int, turn: int) -> str:
    return f"{ENQUEUE_MARK}\n## キューへの追加の記録\n\n{APPROVAL_LINE} {int(approval)}\n{TURN_LINE} {int(turn)}\n"


def render_entry(approval: int, presentation: int, config: Optional[str], entry_at: str) -> str:
    return (
        f"{ENTRY_MARK}\n## キューの項目と承認の結び付け\n\n{APPROVAL_LINE} {int(approval)}\n{PRESENTED_LINE} {int(presentation)}\n"
        f"{CONFIG_LINE} {config if config is not None else 'None'}\n{ENTRY_LINE} {entry_at}\n"
    )


def render_intent(entry_at: Optional[str], basis: int, why: str) -> str:
    checked = entry_at if entry_at is not None else UNCHECKED
    return f"{DEQUEUE_MARK}\n## キューから外す意図\n\n{CHECKED_LINE} {checked}\n{BASIS_LINE} {int(basis)}\n{WHY_LINE} {why}\n"


def render_result(intent: int, outcome: str, entry_at: Optional[str]) -> str:
    removed = entry_at if entry_at is not None else UNKNOWN_AT
    return f"{DEQUEUE_RESULT_MARK}\n## キューから外した結果\n\n{INTENT_LINE} {int(intent)}\n{RESULT_LINE} {outcome}\n{REMOVED_AT_LINE} {removed}\n"


def _record_of(c: Authored, out: dict[str, list]) -> None:
    """コメント 1 件をキューの記録として読み、種類ごとの並び `out` へ足す（読めない記録は数えない）。"""
    body, cid = c.body, c.comment_id
    approval = _int_line(body, APPROVAL_LINE)
    if ENQUEUE_MARK in body and approval is not None:
        out["enqueues"].append(QueueEnqueue(cid, approval, _int_line(body, TURN_LINE), c.created_at))
    elif ENTRY_MARK in body and approval is not None:
        shown, entry_at, config = _int_line(body, PRESENTED_LINE), _line(body, ENTRY_LINE), _line(body, CONFIG_LINE)
        if shown is not None and entry_at:
            out["entries"].append(QueueEntry(cid, approval, shown, None if config in (None, "None") else config, entry_at, c.author_id))
    elif DEQUEUE_RESULT_MARK in body:
        intent, outcome, at = _int_line(body, INTENT_LINE), _line(body, RESULT_LINE), _line(body, REMOVED_AT_LINE)
        if intent is not None and outcome:
            out["results"].append(QueueResult(cid, intent, outcome, None if at in (None, UNKNOWN_AT) else at))
    elif DEQUEUE_MARK in body:
        at, basis = _line(body, CHECKED_LINE), _int_line(body, BASIS_LINE)
        if basis is not None:
            out["intents"].append(QueueIntent(cid, None if at in (None, UNCHECKED) else at, basis))


def queue_records_of(comments: Sequence[Authored], writer: int) -> QueueRecords:
    """コメントの一覧から、アカウント ID `writer` が書き、編集されていないキューの記録を読む（`writer` が 0 なら何も数えない）。"""
    out: dict[str, list] = {"enqueues": [], "entries": [], "intents": [], "results": []}
    for c in comments:
        if writer > 0 and c.author_id == writer and not c.edited and c.comment_id > 0:
            _record_of(c, out)
    return QueueRecords(*(tuple(out[k]) for k in ("enqueues", "entries", "intents", "results")))


def valid_enqueues(records: QueueRecords, approval: int) -> list[QueueEnqueue]:
    """承認 `approval` の有効な追加の記録（承認と順番の組ごとにコメントの ID が最も小さい 1 件。「順番:」の無い記録は 1 回ずつ）。"""
    mine = [e for e in records.enqueues if e.approval == approval]
    return release_approval.first_per_key(mine, lambda e: e.turn if e.turn is not None else -e.comment_id, lambda e: e.comment_id)


def entry_binding(records: QueueRecords, entry_at: Optional[str]) -> Optional[QueueEntry]:
    """追加時刻 `entry_at` の項目に結び付いた承認（その時刻を持つ最も新しい結び付け）。無ければ None。"""
    same = [e for e in records.entries if entry_at is not None and e.entry_at == entry_at]
    return max(same, key=lambda e: e.comment_id) if same else None


def removed_by_other(records: QueueRecords, entry_at: Optional[str], approval: int) -> tuple[bool, bool]:
    """追加時刻 `entry_at` の自分の項目を、根拠が `approval` と別の回答の外す側が外したか（結果が `removed` で、外れた項目の
    追加時刻が同じ）と、結果の無い意図の記録があるか（外す側の応答を待っている）。"""
    intents = {i.comment_id: i for i in records.intents}
    closed = {r.intent for r in records.results}
    removed = any(
        r.result == REMOVED and entry_at is not None and r.entry_at == entry_at and r.intent in intents
        and intents[r.intent].basis != approval
        for r in records.results
    )  # fmt: skip
    return removed, any(i.comment_id not in closed for i in records.intents)


class Recorded(NamedTuple):
    """`dequeue_recorded` の結果。`recorded` は外す意図の記録を書けたか（書けなければ外された側は入れ直さない）。"""

    dequeued: Dequeued
    recorded: bool


def dequeue_recorded(hub: GitHub, number: int, basis: int, why: str, entry_at: Optional[str]) -> Recorded:
    """外す意図を記録してから PR をキューから外し（`hub.dequeue`）、外した結果を記録する。

    意図の記録を書けなくても外す（誤ったマージを防ぐ側の操作で、記録は外された側が入れ直すための補助）。そのときは結果の記録を
    書かない。外す照会と外す変更の間に書き込みを挟まない（意図は照会より前、結果は応答の後に書く）。"""
    publisher = Publisher(hub)
    try:
        intent = publisher.comment(number, render_intent(entry_at, basis, why)).comment_id
    except GitHubError:  # 意図の記録を書けなくても、外す変更は送る
        intent = 0
    got = hub.dequeue(number, entry_at)
    if intent > 0:
        try:
            publisher.comment(number, render_result(intent, got.result, got.entry_at))
        except GitHubError:  # noqa: S110 ネットワーク: 結果の記録を書けなければ、外された側は意図だけを見て入れ直さない
            pass
    return Recorded(got, intent > 0)
