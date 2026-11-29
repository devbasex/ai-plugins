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
from ndf.adapters.github import Authored, GitHub, Viewer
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
        f"{PRODUCTION_LINE} {_YES if row.production else _NO}\n{RECORD_LINE} {row.record_id}\n{origin}"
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
