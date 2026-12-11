"""マージの承認の証跡（マーカー `ndf:merge-approval`）の行を組み、読み、判定し、書く（#4409 の決定 7）。

`ndf ci merge`・`ndf ci answer` と、工程の承認ゲート（`progress.gate`）・承認ゲートの直前の MVV 判定（`domains.records.mvv_gate`）・
リリースの手順（`domains.release.trail`）が同じ行の形と判定を使う。工程（`ndf.progress`）とドメイン（`ndf.domains`）の
両方から読むので、その下の層に置く。証跡を書けないときの例外 `TrailError` もここが持つ（担い手の語は `core.approval_words`）。

承認の対象は 4 つの値（ベースリポジトリ・PR の番号・マージ先・HEAD）で、証跡の行はその対象・回答・担い手・
「本番へ反映されるか」・回答の記録の識別子を持つ。

`release-steps answer` は、利用者の回答の SSOT（`ndf:release-approval`）から写しを作る（#4795 の決定 2）。写しは行「元の回答:」に
SSOT のコメントの ID を持ち、`ndf ci merge` は元の回答が今の HEAD への最新の提示への有効な最新の回答で、承認のときだけ数える（I1）。
写しを書くかの規則（I4）は `write_answer_row` の 1 か所に置き、`ndf ci answer` も同じ関数で書く（決定 3）。

工程の開き直しは、承認した対象へ担い手 `reopen` の却下の行を足して承認を取り消し、PR をマージキューから外す
（`write_revocations`）。残す承認が新しいときは、失効させる承認だけを指す却下の行（失効の行）を足す。
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import NamedTuple, Optional, Sequence

from ndf import identity
from ndf.adapters.github import Authored, GitHub, GitHubError, Viewer, same_repo
from ndf.adapters.github_merge import REMOVED, Dequeued
from ndf.adapters.publish import Publisher
from ndf.contracts import causes
from ndf.core import release_approval
from ndf.core.approval_words import ANSWERS, APPROVED, BY_CHOICES, BY_LINE, MVV_BY, REJECTED, REOPEN_BY, USER_BY, By  # noqa: F401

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
# 担い手 `reopen` の却下の行が、指した承認だけを失効させるときに持つ行（値は承認を指す値の JSON の並び）
VOIDS_LINE = "失効する承認:"
_YES, _NO = "はい", "いいえ"
_TARGET = re.compile(r"^`(?P<repo>[^`]+)` (?P<number>\d+) `(?P<base>[^`]+)` `(?P<head>[^`]+)`$")
# 承認資料の、承認でマージが本番へ反映され得ることを示す行（`ndf ci ask`・`ndf ci merge` と工程の承認ゲートの承認資料が使う）
PRODUCTION_MATERIAL_LINE = "この承認で PR がマージされ、本番へ反映され得る"
# 担い手 `mvv` の証跡を数えるのは、MVV 判定の記録（`progress.gate.checks.note` の見出し）と同じコメントだけ
MVV_NOTE_HEADING = "## MVV 判定（"


# リリースの回答（`ndf release-steps answer`）の、提示した HEAD と承認資料の SHA-256 の引数
PRESENTED_FLAG, MATERIAL_FLAG = "--presented", "--material-sha256"
# 工程の承認ゲートの回答の routes が固定する、見た対象の引数と説明（`ndf answer` と `ndf lanes answer` が同じ名前で受ける）
SEEN_FLAGS = (
    ("--head", "見た PR の head の SHA"),
    (MATERIAL_FLAG, "見た承認資料の sha256"),
    ("--body-sha256", "見た PR の本文の sha256（#4446）"),
    ("--title-sha256", "見た PR の題の sha256（承認の質問の文は題から作る。#4446）"),
    (
        "--presentation",
        "利用者に示した承認資料を識別する値。提示時に承認対象の PR が特定され、routes にこの値が入っている場合は必須。"
        "提示時のコマンドから値をそのまま渡す（資料を出し直すと変わる）",
    ),
)


class ReleaseShown(NamedTuple):
    """提示の出力のうち、回答のコマンドを後で組み直すために持つ値（項目の名前は出力の名前）。"""

    repo: str
    head: str
    presentation: int
    after: int


def release_flags(head: str, material_sha256: str, presentation: int, after: int) -> list[str]:
    """リリースの回答に固定する引数: 提示した HEAD・承認資料の SHA-256・提示のコメントの ID・問うた時点の有効な最新の回答
    （`after` が 0 なら `none`）。"""
    seen = [PRESENTED_FLAG, head, MATERIAL_FLAG, material_sha256]
    return [*seen, "--presentation", str(presentation), "--after", str(after) if after else "none"]


def add_seen_arguments(ap: argparse.ArgumentParser) -> None:
    """見た対象の引数を解析器へ足す。"""
    for flag, text in SEEN_FLAGS:
        ap.add_argument(flag, help=text)


def seen_pairs(a: argparse.Namespace) -> list[tuple[str, Optional[str]]]:
    """`add_seen_arguments` で受けた値を、`SEEN_FLAGS` の順の（フラグ, 値）の組にする。"""
    held = vars(a)
    return [(flag, held[flag.removeprefix("--").replace("-", "_")]) for flag, _ in SEEN_FLAGS]


def seen_argv(a: argparse.Namespace) -> list[str]:
    """`add_seen_arguments` で受けた値を、渡されたものだけ引数の並びへ戻す。"""
    return [word for flag, value in seen_pairs(a) if value for word in (flag, value)]


class MergeTarget(NamedTuple):
    """承認を結び付ける 4 つの値（ベースリポジトリ・PR の番号・マージ先・HEAD）。`repo` は大文字小文字を区別せずに比べる。"""

    repo: str
    number: int
    base: str
    head: str

    def same(self, other: "MergeTarget") -> bool:
        return (self.repo.lower(), self.number, self.base, self.head) == (other.repo.lower(), other.number, other.base, other.head)


class MergeRow(NamedTuple):
    """マージの承認の証跡の 1 行。`production` は承認資料に示した「本番へ反映されるか」、`record_id` は回答の記録の識別子。

    `url` は PR から読んだ行だけが持つ、行を書いたコメントの URL（本文には書かない）。`voids` は失効の行だけが持つ、
    失効させる承認を指す値（記録の識別子かコメントの URL）。空の却下は、先の承認をすべて取り消す。"""

    answer: str
    by: str
    target: MergeTarget
    production: bool
    record_id: str
    # 写しの元の回答（SSOT のコメントの ID）。写しでなければ None
    origin: Optional[int] = None
    # 読んだ証跡のコメントの ID（書くときは使わない。並びの比較に使う）
    comment_id: int = 0
    # 本文の最後へ足す行（会話で受けた回答を引き継いだときの回答者・読み込んだ主体など。読む側は数えない。#4795）
    note: str = ""
    url: str = ""
    voids: frozenset[str] = frozenset()


def copy_record(origin: int) -> str:
    """元の回答 `origin` から作る写しの記録の識別子。"""
    return f"{COPY_RECORD}:{int(origin)}"


class Revocation(NamedTuple):
    """取り消す承認。`approvals` は開き直す工程が書いた承認を指す値（回答は記録の識別子、MVV 判定はコメントの URL）、
    `record_id` は取り消しの行の記録の識別子。`unconfirmed` は、投稿を試みたことしか分からない承認（回答が DB に確定して
    いない）で、PR に証跡か失効の行がある場合だけ取り消す。"""

    target: MergeTarget
    approvals: frozenset[str]
    record_id: str
    unconfirmed: bool = False


def presented_record_id(gate_id: str, presentation: str | None) -> str:
    """承認ゲートの回答の記録の識別子（質問の id と提示の識別子。提示の識別子が無ければ質問の id のまま）。"""
    return f"{gate_id}-{presentation}" if presentation else gate_id


def render_merge_row(row: MergeRow) -> str:
    """証跡のコメントの本文（マーカーと行）。"""
    t = row.target
    origin = f"{ORIGIN_LINE} {int(row.origin)}\n" if row.origin is not None else ""
    voids = f"{VOIDS_LINE} {json.dumps(sorted(row.voids), ensure_ascii=False)}\n" if row.voids else ""
    return (
        f"{MERGE_MARK}\n{MERGE_HEADING}\n\n{ANSWER_LINE} {row.answer}\n{BY_LINE} {row.by}\n"
        f"{TARGET_LINE} `{t.repo}` {int(t.number)} `{t.base}` `{t.head}`\n"
        f"{PRODUCTION_LINE} {_YES if row.production else _NO}\n{RECORD_LINE} {row.record_id}\n{origin}{voids}{row.note}"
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
    # 開き直しの担い手は却下の行でだけ数える
    known = by in BY_CHOICES or (by == REOPEN_BY and answer == REJECTED)
    if answer not in ANSWERS or not known or got is None or production not in (_YES, _NO) or not record:
        return None
    if by == MVV_BY and MVV_NOTE_HEADING not in body:
        return None
    if origin is not None and (not origin.isdigit() or record != copy_record(int(origin))):
        return None  # 写しの元の回答と記録の識別子が食い違う行は数えない
    t = MergeTarget(got["repo"], int(got["number"]), got["base"], got["head"])
    voids = _parse_voids(body) if by == REOPEN_BY else frozenset()
    return MergeRow(str(answer), str(by), t, production == _YES, str(record), int(origin) if origin is not None else None, voids=voids)


def _parse_voids(body: str) -> frozenset[str]:
    """失効の行が指す承認。行が無い・読めなければ空（先の承認をすべて取り消す却下として数える）。"""
    held = _line(body, VOIDS_LINE)
    if held is None:
        return frozenset()
    try:
        values = json.loads(held)
    except json.JSONDecodeError:
        return frozenset()
    return frozenset(v for v in values if isinstance(v, str)) if isinstance(values, list) else frozenset()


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
    _require_login(viewer)
    return _written_by(_unedited_rows(comments), viewer)


def _written_by(found: Iterable[tuple[Authored, MergeRow]], viewer: Viewer) -> list[MergeRow]:
    """`found`（古い順）のうち、`viewer` が書いた行。"""
    return [row for c, row in found if same_writer(c, viewer)]


def _require_login(viewer: Viewer) -> None:
    if viewer.account_id <= 0:
        raise TrailError(NO_LOGIN)


def _unedited_rows(comments: Iterable[Authored]) -> Iterator[tuple[Authored, MergeRow]]:
    """編集されていないコメントの証跡の行と、そのコメント。書き手は問わない。"""
    for c in comments:
        row = None if c.edited else _parse_merge_row(c.body)
        if row is not None:
            yield c, row._replace(url=c.url, comment_id=c.comment_id)


def merge_rows(hub: GitHub, number: int, viewer: Viewer) -> list[MergeRow]:
    """PR のコメントから数える証跡を古い順に返す（`counted_rows`）。利用者を読めなければ、コメントを読まずに `TrailError`。"""
    _require_login(viewer)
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
    _require_login(viewer)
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
    """今の承認の対象 `now` への、まだ数える承認（`_live_approvals`）のうち最新の 1 件。無ければ None。

    行は `_in_answer_order` で回答の順に並べてから数える（写しは元の回答の順。`origins` の却下は先の承認を取り消す。I1）。"""
    live = _live_approvals(_in_answer_order(rows, now, origins), now)
    return live[-1] if live else None


def _in_answer_order(rows: Sequence[MergeRow], now: MergeTarget, origins: Optional[Mapping[int, OriginState]]) -> list[MergeRow]:
    """`now` への行を回答の順に並べる。写し（`origin` を持つ行）は元の回答の投稿の順、ほかはコメントの順で比べる。

    写しの承認は、`origins` が「数える」とした元の回答のものだけを残す。`origins` の却下（`rejected_in_chain`）は、写しが無くても
    利用者の却下として同じ順に入れる（I1）。"""
    states = origins if origins is not None else {}
    events: list[tuple[int, MergeRow]] = []
    for r in rows:
        if not r.target.same(now):
            continue
        state = states.get(r.origin) if r.origin is not None else None
        if r.origin is not None and r.answer == APPROVED and not (state is not None and state.counts):
            continue
        events.append((state.order if state is not None else r.comment_id, r))
    events.extend((s.order, MergeRow(REJECTED, USER_BY, now, False, "")) for s in states.values() if s.rejected_in_chain)
    events.sort(key=lambda e: e[0])
    return [r for _, r in events]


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


def _live_approvals(rows: Sequence[MergeRow], now: MergeTarget) -> list[MergeRow]:
    """`now` への「本番へ反映される: はい」の承認のうち、後の却下で取り消されていないもの（古い順）。

    却下は本番へ反映されない期間のものも先の承認をすべて取り消す。失効の行（`voids` を持つ却下）は、指した承認だけを外す。
    利用者の最新の回答が却下の間に書かれた MVV 判定の承認は数えない。利用者が承認し直しても戻さず、承認し直した後に
    書かれた MVV 判定の承認だけを数える。"""
    live: list[MergeRow] = []
    rejecting = False
    for r in rows:
        if not r.target.same(now):
            continue
        if r.by == USER_BY:
            rejecting = r.answer == REJECTED
        if r.answer == REJECTED:
            live = [kept for kept in live if not _points_at(r.voids, kept)] if r.voids else []
        elif r.production and not (r.by == MVV_BY and rejecting):
            live.append(r)
    return live


def _points_at(approvals: frozenset[str], row: MergeRow) -> bool:
    """`approvals`（記録の識別子かコメントの URL）が承認の行 `row` を指すか。"""
    return not approvals.isdisjoint((row.record_id, row.url))


def write_merge_row(
    hub: GitHub, row: MergeRow, viewer: Viewer, *, latest_only: bool | None = None, preface: str = "", yield_to_user: bool = False
) -> bool:
    """重なる証跡が無ければ投稿して真、あれば投稿せずに偽（送り直しで重ならない）。値が不正なら `TrailError`。

    何を重なりとするかは `latest_only` で決まる（`_already_written`）。指定しない呼び手（`ndf ci answer`）は記録の識別子だけを見る。

    `preface` は同じコメントの証跡の行の前に置く本文（担い手 `mvv` の行は `MVV_NOTE_HEADING` の見出しが無いと数えない）。

    `yield_to_user` が真なら（担い手が利用者でない承認）、同じ対象への利用者の最新の行が却下のときは投稿せずに `UserRejected`。
    利用者の却下はどのコマンド（`ndf ci answer`・`ndf answer`）で書いても、後からの承認に上書きさせない。同じ 1 回の読み取りで確かめる。

    `viewer` のアカウント ID が読めていなければ、重なりを確かめられないので投稿せずに `TrailError`（`merge_rows` が投げる）。"""
    if row.answer not in ANSWERS or row.by not in BY_CHOICES:
        raise TrailError(f"#{row.target.number} の証跡の回答 {row.answer!r}・担い手 {row.by!r} を書けない")
    _require_login(viewer)
    found = list(_unedited_rows(hub.comments(row.target.number)))
    rows = _written_by(found, viewer)
    if yield_to_user and _user_rejected(rows, row.target):
        posted = frozenset(pointer for _, r in found if r.answer == APPROVED for pointer in (r.record_id, r.url) if pointer)
        raise UserRejected(f"#{row.target.number} の同じ承認の対象（マージ先と HEAD）に利用者の却下がある", posted)
    if _already_written(rows, row, latest_only):
        return False
    Publisher(hub).comment(row.target.number, preface + render_merge_row(row))
    return True


def _user_rejected(rows: Sequence[MergeRow], target: MergeTarget) -> bool:
    """`target` への利用者の最新の行（`rows` は古い順）が却下か。"""
    latest = next((r.answer for r in reversed(rows) if r.by == USER_BY and r.target.same(target)), None)
    return latest == REJECTED


def _already_written(rows: Sequence[MergeRow], row: MergeRow, latest_only: bool | None) -> bool:
    """`row` と重なる証跡が `rows`（古い順）にあるか。

    真（DB に無い新しい回答）は、同じ対象の最新の行の識別子と回答が同じときだけ。後に別の識別子の却下があれば、承認を
    もう一度書く。偽（DB に記録済みの回答の送り直し）は、識別子・回答・対象が同じ行が 1 件でもあるとき（古い回答を最新の
    行にしない）。None は、同じ識別子の行があるとき。"""
    if latest_only is None:
        return any(r.record_id == row.record_id for r in rows)
    same = [r for r in rows if r.target.same(row.target)]
    held = same[-1:] if latest_only else same
    return any((r.record_id, r.answer) == (row.record_id, row.answer) for r in held)


def write_revocations(hub: GitHub, revocations: Sequence[Revocation], viewer: Viewer) -> None:
    """対象ごとに、`approvals` の承認を担い手 `reopen` の却下の行で取り消し、PR をマージキューから外す。

    最新の承認が `approvals` の承認なら、先の承認をすべて取り消す却下を投稿する。それ以外（残る承認が別のものか、
    後の通常の却下で承認が無い）なら、`approvals` の承認だけを指す失効の行を投稿する。残す承認や通常の却下のコメントが
    後で編集・削除されても、取り消した承認を数え直さないためである。`approvals` の承認が無いか、担い手 `reopen` の行で
    失効済みなら書かない（`_not_voided`）。

    `unconfirmed` の取り消しは、PR に指した承認の行か失効の行が無ければ（投稿の前に失敗した）、行も書かず、キューから
    外すかの判定にも使わない（`_traced`）。

    キューから外すのは、残る承認の無い PR と、別のアカウントが `approvals` を今も承認と数える PR（キューに入れたのが
    どの承認かは分からない）。ただし PR の今のマージ先と HEAD が取り消す対象と違い、有効な承認を持つ PR は外さない
    （`_queued_on_another`）。行を書いた後に外し（外した後に始まる `ndf ci merge` は入れ直さない）、行を書き終えた
    打ち直しでも外す。

    別のアカウントに `reopen` の行で失効させていない `approvals` の承認があるなら、token の利用者の分を書いてキューから外した後に `TrailError`
    （そのアカウントの `ndf ci merge` は通るため）。同じ識別子の承認を token の利用者が書いていても同じ。コメントの一覧は
    PR ごとに 1 回だけ読み、公開範囲は全体で 1 回だけ照会する。打ち直しで行は増えない。`viewer` のアカウント ID が
    読めていないか、承認の対象のリポジトリが `hub.repo` と違えば、PR のコメントもキューの状態も読み書きせずに `TrailError`。"""
    _require_login(viewer)
    _reject_foreign_repos(hub.repo, revocations)
    publisher = Publisher(hub)
    read: dict[int, list[tuple[Authored, MergeRow]]] = {}
    leaving: dict[int, None] = {}
    others: dict[str, None] = {}
    applied: defaultdict[int, list[MergeTarget]] = defaultdict(list)
    for target, approvals, record_id, unconfirmed in revocations:
        if target.number not in read:
            read[target.number] = list(_unedited_rows(hub.comments(target.number)))
        found = read[target.number]
        if unconfirmed and not _traced(found, target, approvals, record_id):
            continue
        applied[target.number].append(target)
        holders, leave = _revoke_one(publisher, viewer, found, target, approvals, record_id)
        others.update(dict.fromkeys(holders))
        if leave:
            leaving[target.number] = None
    for number in leaving:
        hub.dequeue(number, keep=_queued_on_another(hub.repo, number, viewer, read[number], applied[number]))
    if others:
        names = "・".join(others)
        raise TrailError(f"取り消す承認の証跡を別のアカウント（{names}）が書いている。承認を書いたアカウントで打ち直す")


def _reject_foreign_repos(repo: str, revocations: Sequence[Revocation]) -> None:
    """承認の対象に今のリポジトリ `repo` と違うものが混ざっていれば、何も読み書きする前に `TrailError`。"""
    foreign = sorted({r.target.repo for r in revocations if not same_repo(r.target.repo, repo)})
    if foreign:
        raise TrailError(f"承認の対象のリポジトリ {'・'.join(foreign)} が今の {repo} と違う。承認の対象のリポジトリで打ち直す")


def _revoke_one(
    publisher: Publisher,
    viewer: Viewer,
    found: Sequence[tuple[Authored, MergeRow]],
    target: MergeTarget,
    approvals: frozenset[str],
    record_id: str,
) -> tuple[list[str], bool]:
    """対象 1 件の `approvals` の承認を担い手 `reopen` の却下の行で取り消す（失効済みなら書かない）。
    返すのは、まだ失効させていない承認を持つ別のアカウントと、PR をキューから外すか（残る承認が無いか、別のアカウントがいる）。"""
    mine = _written_by(found, viewer)
    live = _live_approvals(mine, target)
    holders = _other_holders(found, viewer, target, approvals)
    latest_revoked = bool(live) and _points_at(approvals, live[-1])
    kept = bool(live) and not latest_revoked
    if _not_voided(mine, target, approvals):
        voids = frozenset() if latest_revoked else approvals
        row = MergeRow(REJECTED, REOPEN_BY, target, True, record_id, voids=voids)
        publisher.comment(target.number, render_merge_row(row))
    return holders, not kept or bool(holders)


def _traced(found: Sequence[tuple[Authored, MergeRow]], target: MergeTarget, approvals: frozenset[str], record_id: str) -> bool:
    """`target` への `approvals` の承認の行か、その失効の行（キューから外すのに失敗した打ち直し）が PR にあるか。書き手は問わない。"""
    for _, row in found:
        if not row.target.same(target):
            continue
        if row.answer == APPROVED and _points_at(approvals, row):
            return True
        if row.by == REOPEN_BY and (row.record_id == record_id or not row.voids.isdisjoint(approvals)):
            return True
    return False


def _queued_on_another(
    repo: str, number: int, viewer: Viewer, found: Sequence[tuple[Authored, MergeRow]], revoked: Sequence[MergeTarget]
) -> Callable[[str, str], bool]:
    """PR をキューに残すかを、今のマージ先と HEAD（キューに入っている PR はこれが対象）から決める関数（`GitHub.dequeue` の `keep`）。
    その組が取り消す対象 `revoked` のどれとも一致せず、token の利用者の有効な承認を持つなら残す。"""
    mine = _written_by(found, viewer)

    def keep(base: str, head: str) -> bool:
        now = MergeTarget(repo, number, base, head)
        return not any(now.same(r) for r in revoked) and bool(_live_approvals(mine, now))

    return keep


def _not_voided(rows: Sequence[MergeRow], target: MergeTarget, approvals: frozenset[str]) -> bool:
    """`rows` に、担い手 `reopen` の行でまだ失効させていない `approvals` の承認があるか。

    通常の却下は数えない。その却下のコメントが後で編集・削除されると、承認がまた効くためである。"""
    counted = [r for r in rows if r.answer == APPROVED or r.by == REOPEN_BY]
    return any(_points_at(approvals, row) for row in _live_approvals(counted, target))


def _other_holders(found: Sequence[tuple[Authored, MergeRow]], viewer: Viewer, target: MergeTarget, approvals: frozenset[str]) -> list[str]:
    """`reopen` の行で失効させていない `approvals` の承認（`_not_voided`）を持つ、別のアカウントの名前。

    識別子はアカウントの間で差し引かない（投稿の後に確定が失敗した回答を別のアカウントで送り直すと、同じ識別子が両方に残る）。"""
    theirs: defaultdict[int, list[tuple[str, MergeRow]]] = defaultdict(list)
    for c, row in found:
        if c.author_id > 0 and not same_writer(c, viewer):
            theirs[c.author_id].append((c.author, row))
    return [written[-1][0] for written in theirs.values() if _not_voided([row for _, row in written], target, approvals)]


class TrailError(Exception):
    """証跡を書けない・書いた回答が判定に届かない・HEAD が提示から動いた・書き手が回答の手順でない。"""


# 承認の後に対象が変わって止まるときの停止理由の種類（`ndf ci merge` と `release-steps answer --by mvv` が返す）。
# 同じ種類を `core.plan.runner` も返す。子の表の向きでどちらも読めないので、停止理由の表の行から引く
STALE_KIND = causes.row("approval_stale").kind
# 提示に結び付いたマージが止まったときに添える再開の手順（`ndf ci merge`・キューの待ち・送信の直前の判定し直しが同じ文を使う）
REMAKE = "資料と質問を作り直して提示し直す"


def void_detail(number: int, approval: int, why: str) -> str:
    """承認した回答が今の有効な回答でなくなったときの文（`ndf ci merge` とキューの待ちで同じ文）。"""
    return f"#{number} の承認した回答 {approval} が、今の有効な回答ではない（{why}。{REMAKE}）"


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
REMOVAL_MARK = f"<!-- {_NS}:merge-queue-removal -->"
# 承認に結び付いた通常のマージの、送信の記録・突き合わせの記録・判定を保留したマージの記録のマーカー（書式と読み手は
# `ci_queue_merged`。#4990）。保留の記録は判定の値を持たないので、突き合わせの記録と別のマーカーにする
PLAIN_SEND_MARK = f"<!-- {_NS}:merge-send -->"
PLAIN_CHECK_MARK = f"<!-- {_NS}:merge-check -->"
PLAIN_HELD_MARK = f"<!-- {_NS}:merge-held -->"
APPROVAL_LINE, TURN_LINE, PRESENTED_LINE = "承認:", "順番:", "提示:"
CONFIG_LINE, ENTRY_LINE = release_approval.CONFIG_LINE, "追加時刻:"
CHECKED_LINE, BASIS_LINE, WHY_LINE = "確かめた項目の追加時刻:", "根拠の回答:", "理由:"
INTENT_LINE, RESULT_LINE, REMOVED_AT_LINE = "意図:", "結果:", "外れた項目の追加時刻:"
KIND_LINE, ROUTE_LINE, METHOD_LINE = "種類:", "経路:", "マージの方式:"
# 結び付けが指す、投入を送った追加の記録のコメントの ID（マージ後の突き合わせが追加の記録と対応させる。#5099）
ENQUEUED_BY_LINE = "投入した追加の記録:"
UNCHECKED = "なし（項目を確かめずに外す）"
UNKNOWN_AT = "不明"

# 追加の記録の種類。`after-earlier-entry` だけ、再投入の上限（`requeue`）に数えない（先行 PR の確認で NDF 自身が外した後の入れ直し）
KIND_FIRST, KIND_AFTER_EARLIER, KIND_REQUEUE = "first", "after-earlier-entry", "requeue"
# 外した記録の理由。どちらも自己外しの通算に数え、入れ直しを上限に数えないのは `earlier-entry` だけ
REMOVED_EARLIER, REMOVED_READ_FAILED = "earlier-entry", "read-failed"


class QueueEnqueue(NamedTuple):
    """キューへの追加の記録（追加の要求を送る直前に書く）。`turn` は「順番:」の値（無ければ None。ほかと重ならない 1 回に数える）。"""

    comment_id: int
    approval: int
    turn: Optional[int]
    created_at: str
    # 追加の種類（`KIND_*`）・経路（`checked`・`self`）・GitHub のキューの方式。この形より前の記録は空（上限に数える）
    kind: str = ""
    route: str = ""
    merge_method: str = ""


class QueueEntry(NamedTuple):
    """キュー項目と承認の結び付け。`entry_at` はその項目の追加時刻、`author_id` は書き手のアカウント ID。"""

    comment_id: int
    approval: int
    presentation: int
    config: Optional[str]
    entry_at: str
    author_id: int
    # 投入を送った追加の記録のコメントの ID（投入を送った実行が書く。無ければ None で、どの追加の記録の投入かを特定しない）
    enqueue: Optional[int] = None


class QueueIntent(NamedTuple):
    """外す意図の記録。`entry_at` は確かめた項目の追加時刻（確かめずに外すなら None）、`basis` は根拠にした回答の ID。"""

    comment_id: int
    entry_at: Optional[str]
    basis: int
    # 「理由:」の値。自己外しの意図は外した記録の理由（`earlier-entry`）を書く（待ち期限などの別の除外と区別する）
    why: str = ""


class QueueResult(NamedTuple):
    """外した結果の記録。`intent` は意図の記録のコメントの ID、`entry_at` は実際に外れた項目の追加時刻（不明なら None）。"""

    comment_id: int
    intent: int
    result: str
    entry_at: Optional[str]


class QueueRemoval(NamedTuple):
    """自分の項目を外す記録（外す要求の前に書く）。`entry_at` は外す項目の追加時刻、`reason` は `REMOVED_*`。"""

    comment_id: int
    approval: int
    entry_at: str
    reason: str


class QueueRecords(NamedTuple):
    enqueues: tuple[QueueEnqueue, ...] = ()
    entries: tuple[QueueEntry, ...] = ()
    intents: tuple[QueueIntent, ...] = ()
    results: tuple[QueueResult, ...] = ()
    removals: tuple[QueueRemoval, ...] = ()


def _int_line(body: str, head: str) -> Optional[int]:
    got = _line(body, head)
    return int(got) if got is not None and got.isdigit() else None


def render_enqueue(approval: int, turn: int, kind: str = "", route: str = "", merge_method: str = "") -> str:
    extra = "".join(f"{head} {value}\n" for head, value in ((KIND_LINE, kind), (ROUTE_LINE, route), (METHOD_LINE, merge_method)) if value)
    return f"{ENQUEUE_MARK}\n## キューへの追加の記録\n\n{APPROVAL_LINE} {int(approval)}\n{TURN_LINE} {int(turn)}\n{extra}"


def render_removal(approval: int, entry_at: str, reason: str) -> str:
    return f"{REMOVAL_MARK}\n## キューから自分の項目を外す記録\n\n{APPROVAL_LINE} {int(approval)}\n{ENTRY_LINE} {entry_at}\n{WHY_LINE} {reason}\n"


def render_entry(approval: int, presentation: int, config: Optional[str], entry_at: str, enqueue: Optional[int] = None) -> str:
    """結び付けの本文。`enqueue` はこの項目の投入を送った追加の記録のコメントの ID（投入を送った実行だけが渡す。マージ後の突き合わせが
    記録の対応に使う。同じ順番で競った別の追加の記録と取り違えない）。"""
    order = f"{ENQUEUED_BY_LINE} {int(enqueue)}\n" if enqueue is not None else ""
    return (
        f"{ENTRY_MARK}\n## キューの項目と承認の結び付け\n\n{APPROVAL_LINE} {int(approval)}\n{PRESENTED_LINE} {int(presentation)}\n"
        f"{CONFIG_LINE} {config if config is not None else 'None'}\n{ENTRY_LINE} {entry_at}\n{order}"
    )


def render_intent(entry_at: Optional[str], basis: int, why: str) -> str:
    checked = entry_at if entry_at is not None else UNCHECKED
    return f"{DEQUEUE_MARK}\n## キューから外す意図\n\n{CHECKED_LINE} {checked}\n{BASIS_LINE} {int(basis)}\n{WHY_LINE} {why}\n"


def render_result(intent: int, outcome: str, entry_at: Optional[str]) -> str:
    removed = entry_at if entry_at is not None else UNKNOWN_AT
    return f"{DEQUEUE_RESULT_MARK}\n## キューから外した結果\n\n{INTENT_LINE} {int(intent)}\n{RESULT_LINE} {outcome}\n{REMOVED_AT_LINE} {removed}\n"


def _queue_enqueue(c: Authored) -> Optional[QueueEnqueue]:
    approval = _int_line(c.body, APPROVAL_LINE)
    if approval is None:
        return None
    kind, route, method = (_line(c.body, head) for head in (KIND_LINE, ROUTE_LINE, METHOD_LINE))
    turn = _int_line(c.body, TURN_LINE)
    return QueueEnqueue(c.comment_id, approval, turn, c.created_at, *("" if v is None else v for v in (kind, route, method)))


def _queue_removal(c: Authored) -> Optional[QueueRemoval]:
    approval, entry_at, reason = _int_line(c.body, APPROVAL_LINE), _line(c.body, ENTRY_LINE), _line(c.body, WHY_LINE)
    return QueueRemoval(c.comment_id, approval, entry_at, reason) if approval is not None and entry_at and reason else None


def _queue_entry(c: Authored) -> Optional[QueueEntry]:
    approval, body = _int_line(c.body, APPROVAL_LINE), c.body
    shown, entry_at, config = _int_line(body, PRESENTED_LINE), _line(body, ENTRY_LINE), _line(body, CONFIG_LINE)
    if approval is None or shown is None or not entry_at:
        return None
    enqueue = _int_line(body, ENQUEUED_BY_LINE)
    return QueueEntry(c.comment_id, approval, shown, None if config in (None, "None") else config, entry_at, c.author_id, enqueue)


def _queue_result(c: Authored) -> Optional[QueueResult]:
    intent, outcome, at = _int_line(c.body, INTENT_LINE), _line(c.body, RESULT_LINE), _line(c.body, REMOVED_AT_LINE)
    return QueueResult(c.comment_id, intent, outcome, None if at in (None, UNKNOWN_AT) else at) if intent is not None and outcome else None


def _queue_intent(c: Authored) -> Optional[QueueIntent]:
    at, basis = _line(c.body, CHECKED_LINE), _int_line(c.body, BASIS_LINE)
    why = _line(c.body, WHY_LINE)
    return (
        QueueIntent(c.comment_id, None if at in (None, UNCHECKED) else at, basis, "" if why is None else why) if basis is not None else None
    )


# 記録のマーカー → (`QueueRecords` の欄, 読む関数)。前から順に当てる（`dequeue-result` は `dequeue` を含むので結果が先）
_READERS = (
    (ENQUEUE_MARK, "enqueues", _queue_enqueue),
    (REMOVAL_MARK, "removals", _queue_removal),
    (ENTRY_MARK, "entries", _queue_entry),
    (DEQUEUE_RESULT_MARK, "results", _queue_result),
    (DEQUEUE_MARK, "intents", _queue_intent),
)


def _record_of(c: Authored, out: dict[str, list]) -> None:
    """コメント 1 件をキューの記録として読み、種類ごとの並び `out` へ足す（読めない記録は数えない）。"""
    for mark, field, read in _READERS:
        if mark in c.body:
            got = read(c)
            if got is not None:
                out[field].append(got)
            return


def queue_records_of(comments: Sequence[Authored], writer: int) -> QueueRecords:
    """コメントの一覧から、アカウント ID `writer` が書き、編集されていないキューの記録を読む（`writer` が 0 なら何も数えない）。"""
    out: dict[str, list] = {k: [] for k in QueueRecords._fields}
    for c in comments:
        if writer > 0 and c.author_id == writer and not c.edited and c.comment_id > 0:
            _record_of(c, out)
    return QueueRecords(*(tuple(out[k]) for k in QueueRecords._fields))


def valid_enqueues(records: QueueRecords, approval: int) -> list[QueueEnqueue]:
    """承認 `approval` の有効な追加の記録（承認と順番の組ごとにコメントの ID が最も小さい 1 件。「順番:」の無い記録は 1 回ずつ）。"""
    mine = [e for e in records.enqueues if e.approval == approval]
    return release_approval.first_per_key(mine, lambda e: e.turn if e.turn is not None else -e.comment_id, lambda e: e.comment_id)


def counted_enqueue_records(records: QueueRecords, approval: int) -> list[QueueEnqueue]:
    """承認 `approval` の、再投入の上限に数える追加の記録（`after-earlier-entry` を除く。種類を持たない古い記録は数える）。

    上限の判定（`requeue_check`・`_Enqueuer`・`_expired`）はすべてこの関数の件数・先頭から数えた順を使う。"""
    return [e for e in valid_enqueues(records, approval) if e.kind != KIND_AFTER_EARLIER]


def counted_enqueues(records: QueueRecords, approval: int) -> int:
    """承認 `approval` の、再投入の上限に数える追加の数（`counted_enqueue_records` の件数）。"""
    return len(counted_enqueue_records(records, approval))


def removal_total(records: QueueRecords, approval: int, also: Sequence[str] = ()) -> int:
    """承認 `approval` の自己外しの通算: 外した記録を書いた項目のうち、自己外しの意図（理由 `earlier-entry`・`read-failed`）の `removed` の結果が
    ある項目の数（追加時刻ごとに 1 回。理由が違う記録が同じ項目に付いても、同時実行で同じ記録が二重に書かれても 1 回）。外す要求が失敗した項目は数えない。
    `also` は呼び手が今の実行で外せたと確かめた項目の追加時刻すべて（結果の記録を書けなかった場合も数える）。"""
    reasons = (REMOVED_EARLIER, REMOVED_READ_FAILED)
    recorded = {r.entry_at for r in records.removals if r.approval == approval}
    intents = {i.comment_id: i for i in records.intents if i.why in reasons and i.basis == approval}
    done = {r.entry_at for r in records.results if r.entry_at is not None and _confirms(intents.get(r.intent), r)}
    return len((recorded & done) | set(also))


def _confirms(intent: Optional[QueueIntent], found: QueueResult) -> bool:
    """除外の結果 `found` が、意図 `intent` の項目を外せたと確かめるか（結果が `removed` で、意図の追加時刻と応答の追加時刻が同じ）。
    自己外しの集計（`removal_total`）と入れ直しの分類（`_self_removal`）が共有する判定。"""
    return (
        intent is not None
        and found.result == REMOVED
        and found.intent == intent.comment_id
        and intent.entry_at is not None
        and found.entry_at == intent.entry_at
    )


def enqueue_kind(records: QueueRecords, approval: int, queued_at: Optional[str]) -> str:
    """次の追加の種類。`queued_at` は今キューにある項目の追加時刻（無ければ None）。

    承認の最新の結び付けの項目を、理由 `earlier-entry` の外した記録と、同じ追加時刻の除外の意図・`removed` の結果の記録の
    両方が裏付け、その項目が今のキューに無ければ `after-earlier-entry`。外した記録だけを書けなかった自己外しも、同じ承認・追加時刻・
    理由の除外の意図と `removed` の結果で裏付けられれば同じ（NDF の記録の失敗だけで通常の再投入のスロットを使わない）。そうでなく同じ承認の
    追加の記録があれば `requeue`、無ければ `first`。"""
    binding = entry_binding(records, _latest_entry_at(records, approval))
    if binding is not None and binding.entry_at != queued_at:
        since = _self_removal(records, approval, binding.entry_at)
        # 自己外しの記録の後に有効な追加の記録があれば、その自己外しは入れ直しに使われ済み（次の打ち直しは通常の再投入）
        if since is not None and not any(e.comment_id > since for e in valid_enqueues(records, approval)):
            return KIND_AFTER_EARLIER
    return KIND_REQUEUE if any(e.approval == approval for e in records.enqueues) else KIND_FIRST


def _latest_entry_at(records: QueueRecords, approval: int) -> Optional[str]:
    mine = [e for e in records.entries if e.approval == approval]
    return max(mine, key=lambda e: e.comment_id).entry_at if mine else None


def _self_removal(records: QueueRecords, approval: int, entry_at: str) -> Optional[int]:
    """追加時刻 `entry_at` の項目を `earlier-entry` で自分が外したと記録から確かめられるとき、その自己外しの記録のコメントの ID。

    `earlier-entry` の最も古い外した記録の後に、同じ追加時刻を確かめ理由が `earlier-entry` の意図があり、その意図の `removed` の
    結果がそろうこと（ID は外した記録のもの）。外した記録が無いとき（自己外しの記録だけを書けなかった）は、同じ承認を根拠にし、同じ追加時刻を
    確かめた理由 `earlier-entry` の意図と、その `removed` の結果がそろうこと（ID は最も古いその意図のもの）。別の実行が同じ項目を別の
    理由（待ち期限など）で外した結果は結び付けない。"""
    written = [r for r in records.removals if r.approval == approval and r.entry_at == entry_at]
    removals = [r for r in written if r.reason == REMOVED_EARLIER]
    if written and not removals:
        return None  # 外した記録は書けていて、理由が `earlier-entry` でない（`read-failed` など）。意図の記録から補わない
    # 同じ項目の除外を二つの実行が記録したとき、先の実行の意図が後の外した記録より前でも成功の証拠として残すため、最も古い記録を基準にする
    after = min(r.comment_id for r in removals) if removals else None
    intents = {
        i.comment_id: i
        for i in records.intents
        if i.entry_at == entry_at and i.why == REMOVED_EARLIER and (i.comment_id > after if after is not None else i.basis == approval)
    }
    done = sorted(r.intent for r in records.results if r.entry_at == entry_at and _confirms(intents.get(r.intent), r))
    if not done:
        return None
    return after if after is not None else done[0]


def entry_binding(records: QueueRecords, entry_at: Optional[str]) -> Optional[QueueEntry]:
    """追加時刻 `entry_at` の項目に結び付いた承認（その時刻を持つ最も新しい結び付け）。無ければ None。"""
    same = [e for e in records.entries if entry_at is not None and e.entry_at == entry_at]
    return max(same, key=lambda e: e.comment_id) if same else None


def removed_by_other(records: QueueRecords, entry_at: Optional[str], approval: int) -> tuple[bool, bool]:
    """追加時刻 `entry_at` の自分の項目を、根拠が `approval` と別の回答の外す側が外したか（結果が `removed` で、外れた項目の
    追加時刻が同じ）と、この項目を外しうる結果の無い意図の記録があるか（外す側の応答を待っている）。

    待つ意図は、根拠が別の回答で、この項目を外しうるものに限る。この項目を確かめた意図と、確かめずに外す意図のうちこの項目の
    結び付けより後のものに加え、別の項目を確かめた意図のうちこの項目の前の項目の結び付けより後のものも待つ（外す側の照会と
    外す変更の間に項目が入れ替わると、意図の項目でなくこの項目が外れる）。この項目を実際に外した結果（`removed`）がすでに
    あるときは待たない（応答を失った意図を、以後の離脱でいつまでも待たない）。"""
    intents = {i.comment_id: i for i in records.intents}
    closed = {r.intent for r in records.results}
    removed = any(
        r.result == REMOVED and entry_at is not None and r.entry_at == entry_at and r.intent in intents
        and intents[r.intent].basis != approval
        for r in records.results
    )  # fmt: skip
    # `entry_changed` の結果は、外さずに照会で読んだ今の項目の追加時刻を持つので、外した結果に数えない
    settled = entry_at is not None and any(r.result == REMOVED and r.entry_at == entry_at and r.intent in intents for r in records.results)
    bound = entry_binding(records, entry_at)
    after = bound.comment_id if bound is not None else 0
    # この項目より前の項目の、最も新しい結び付け（それより前の意図は、この項目が入る前に外す変更を送り終えている）
    since = max((e.comment_id for e in records.entries if e.entry_at != entry_at and (bound is None or e.comment_id < after)), default=0)

    def targets(i: QueueIntent) -> bool:
        if i.entry_at is None:
            return i.comment_id > after
        return i.entry_at == entry_at or i.comment_id > since

    pending = not settled and any(i.comment_id not in closed and i.basis != approval and targets(i) for i in records.intents)
    return removed, pending


class Recorded(NamedTuple):
    """`dequeue_recorded` の結果。`recorded` は外す意図の記録を書けたか（書けなければ外された側は入れ直さない）、`result_recorded` は
    外した結果の記録も書けたか（外された側が、実際に外れた項目を記録から読んで入れ直せるか）。"""

    dequeued: Dequeued
    recorded: bool
    result_recorded: bool = False


def dequeue_recorded(
    hub: GitHub, number: int, basis: int, why: str, entry_at: Optional[str], keep: Optional[Callable[[str, str], bool]] = None
) -> Recorded:
    """外す意図を記録してから PR をキューから外し（`hub.dequeue`。`keep` はそのまま渡す）、外した結果を記録する。

    意図の記録を書けなくても外す（誤ったマージを防ぐ側の操作で、記録は外された側が入れ直すための補助）。そのときは結果の記録を
    書かない。外す照会と外す変更の間に書き込みを挟まない（意図は照会より前、結果は応答の後に書く）。"""
    publisher = Publisher(hub)
    try:
        intent = publisher.comment(number, render_intent(entry_at, basis, why)).comment_id
    except GitHubError:  # 意図の記録を書けなくても、外す変更は送る
        intent = 0
    got = hub.dequeue(number, entry_at) if keep is None else hub.dequeue(number, entry_at, keep)
    written = False
    if intent > 0:
        try:
            publisher.comment(number, render_result(intent, got.result, got.entry_at))
            written = True
        except GitHubError:  # noqa: S110 ネットワーク: 結果の記録を書けなければ、外された側は意図だけを見て入れ直さない
            pass
    return Recorded(got, intent > 0, written)


class UserRejected(TrailError):
    """利用者が同じ対象を却下しているので、利用者でない担い手の承認を書かない。

    `posted` は、PR に載っている承認の行を指す値（記録の識別子とコメントの URL）。"""

    def __init__(self, message: str, posted: frozenset[str]) -> None:
        super().__init__(message)
        self.posted = posted
