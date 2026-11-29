"""マージの承認の証跡（マーカー `ndf:merge-approval`）の行を組み、読み、判定し、書く（#4409 の決定 7）。

`ndf ci merge`・`ndf ci answer` と、工程の承認ゲート（`progress.gate`）・承認ゲートの直前の MVV 判定（`domains.records.mvv_gate`）・
リリースの手順（`domains.release.trail`）が同じ行の形と判定を使う。工程（`ndf.progress`）とドメイン（`ndf.domains`）の
両方から読むので、その下の層に置く。証跡を書けないときの例外 `TrailError` もここが持つ（担い手の語は `core.approval_words`）。

承認の対象は 4 つの値（ベースリポジトリ・PR の番号・マージ先・HEAD）で、証跡の行はその対象・回答・担い手・
「本番へ反映されるか」・回答の記録の識別子を持つ。
工程の開き直しは、承認した対象へ担い手 `reopen` の却下の行を足して承認を取り消し、PR をマージキューから外す
（`write_revocations`）。残す承認が新しいときは、失効させる承認だけを指す却下の行（失効の行）を足す。
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime
from typing import Callable, Iterable, Iterator, NamedTuple, Sequence

from ndf import identity
from ndf.adapters.github import Authored, GitHub, Viewer, same_repo
from ndf.adapters.publish import Publisher
from ndf.core.approval_words import ANSWERS, APPROVED, BY_CHOICES, BY_LINE, MVV_BY, REJECTED, REOPEN_BY, USER_BY, By  # noqa: F401

# マージの承認の証跡のマーカー（#4409 の決定 7）。リリースの PR の証跡（`ndf:release-approval`）と別で、`ndf ci merge` だけが読む。
# CD の workflow の承認の検査はリリースのマーカーを含むコメントだけで起動するので、この文字列はそれを含まない
MERGE_MARK = f"<!-- {identity.MERGE_MARK_WORD} -->"
MERGE_HEADING = "## マージの承認の証跡"
ANSWER_LINE = "回答:"
TARGET_LINE = "対象:"
PRODUCTION_LINE = "本番へ反映される:"
RECORD_LINE = "回答の記録:"
# 担い手 `reopen` の却下の行が、指した承認だけを失効させるときに持つ行（値は承認を指す値の JSON の並び）
VOIDS_LINE = "失効する承認:"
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
    """マージの承認の証跡の 1 行。`production` は承認資料に示した「本番へ反映されるか」、`record_id` は回答の記録の識別子。

    `url` は PR から読んだ行だけが持つ、行を書いたコメントの URL（本文には書かない）。`voids` は失効の行だけが持つ、
    失効させる承認を指す値（記録の識別子かコメントの URL）。空の却下は、先の承認をすべて取り消す。"""

    answer: str
    by: str
    target: MergeTarget
    production: bool
    record_id: str
    url: str = ""
    voids: frozenset[str] = frozenset()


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
    voids = f"{VOIDS_LINE} {json.dumps(sorted(row.voids), ensure_ascii=False)}\n" if row.voids else ""
    return (
        f"{MERGE_MARK}\n{MERGE_HEADING}\n\n{ANSWER_LINE} {row.answer}\n{BY_LINE} {row.by}\n"
        f"{TARGET_LINE} `{t.repo}` {int(t.number)} `{t.base}` `{t.head}`\n"
        f"{PRODUCTION_LINE} {_YES if row.production else _NO}\n{RECORD_LINE} {row.record_id}\n{voids}"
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
    production, record = _line(body, PRODUCTION_LINE), _line(body, RECORD_LINE)
    got = _TARGET.match(target) if target is not None else None
    # 開き直しの担い手は却下の行でだけ数える
    known = by in BY_CHOICES or (by == REOPEN_BY and answer == REJECTED)
    if answer not in ANSWERS or not known or got is None or production not in (_YES, _NO) or not record:
        return None
    if by == MVV_BY and MVV_NOTE_HEADING not in body:
        return None
    t = MergeTarget(got["repo"], int(got["number"]), got["base"], got["head"])
    voids = _parse_voids(body) if by == REOPEN_BY else frozenset()
    return MergeRow(str(answer), str(by), t, production == _YES, str(record), voids=voids)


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


def merge_rows(hub: GitHub, number: int, viewer: Viewer) -> list[MergeRow]:
    """PR のコメントから数える証跡を古い順に返す。書き手が `viewer`（`ndf ci merge` を打つ token の利用者）と同じ
    アカウントで、編集されていないコメントだけを数える（書き込み権限を持つだけの別の人のコメントは数えない）。

    `viewer` のアカウント ID が読めていない（0）なら、数えずに `TrailError`（理由は `NO_LOGIN`）。"""
    _require_login(viewer)
    return _written_by(_unedited_rows(hub.comments(number)), viewer)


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
            yield c, row._replace(url=c.url)


class Judged(NamedTuple):
    """`merge_approval_of` の結果。`row` は数える承認の証跡（無ければ None）。`user_rejected` は、承認が無く、`target` への
    利用者の最新の回答が却下であること（利用者の却下で承認が失効したか、承認されていない）。呼び手はこれで、承認を
    取り直す（利用者へ問い直す）か、欠けた証跡だけを送り直すかを分ける。"""

    row: MergeRow | None
    user_rejected: bool = False


def merge_approval_of(hub: GitHub, target: MergeTarget, viewer: Viewer) -> Judged:
    """`ndf ci merge` が数える、`target` への有効な承認の証跡（`Judged`）。

    `viewer` が書いた証跡から `merge_judgment` で選んだ承認のコメントより後に、利用者の却下を `viewer` か write 以上の権限を
    持つ別のアカウントが書いていれば、承認は無効として、`user_rejected` を真にして返す。利用者は `ndf ci answer` を個人の token で打てるので、
    実行役の token の証跡だけを見ると、利用者が却下した後も投稿済みの承認でマージしてしまうためである。
    承認が無いときも、`viewer` が書いた利用者の最新の回答が却下なら `user_rejected` を真にする。
    コメントの一覧は作成の順に並ぶので、同じ秒の却下も並びで先後を決める。照会は送り直しと同じく、条件に当たる書き手ごとに 1 回。

    その書き手の権限を今の token で読めなければ `WriterPermissionUnknown`（権限の無い書き手として扱わず、マージへ進ませない）。
    `viewer` のアカウント ID が読めていなければ `TrailError`（`NO_LOGIN`）。"""
    _require_login(viewer)
    found = list(_unedited_rows(hub.comments(target.number)))
    mine = _written_by(found, viewer)
    row = merge_judgment(mine, target)
    if row is None:
        return Judged(None, _user_rejected(mine, target))
    at = next(i for i, (_, r) in enumerate(found) if r is row)
    refused, unknown = _trusted_rejection(hub, found[at + 1 :], viewer, target)
    if refused:
        return Judged(None, True)
    if unknown:
        raise WriterPermissionUnknown(
            f"#{target.number} の承認の後に {'・'.join(unknown)} が書いた却下について、今の認証では書き手の対象リポジトリでの"
            "権限を確かめられないので、承認がまだ有効かを決められない。PR へのコメントの投稿と、リポジトリのコラボレーターの権限の照会の"
            "両方ができる、同じアカウントの認証で打ち直す"
        )
    return Judged(row)


def merge_judgment(rows: Sequence[MergeRow], now: MergeTarget) -> MergeRow | None:
    """今の承認の対象 `now` への、まだ数える承認（`_live_approvals`）のうち最新の 1 件。無ければ None。"""
    live = _live_approvals(rows, now)
    return live[-1] if live else None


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
    hub: GitHub,
    row: MergeRow,
    viewer: Viewer,
    *,
    latest_only: bool | None = None,
    preface: str = "",
    yield_to_user: bool = False,
    answered_at: datetime | None = None,
) -> bool:
    """重なる証跡が無ければ投稿して真、あれば投稿せずに偽（送り直しで重ならない）。値が不正なら `TrailError`。

    何を重なりとするかは `latest_only` で決まる（`_already_written`）。指定しない呼び手（`ndf ci answer`）は記録の識別子だけを見る。

    `preface` は同じコメントの証跡の行の前に置く本文（担い手 `mvv` の行は `MVV_NOTE_HEADING` の見出しが無いと数えない）。

    `yield_to_user` が真なら（担い手が利用者でない承認と、記録済みの利用者の承認の送り直し）、同じ対象への利用者の最新の行が
    却下のときは投稿せずに `UserRejected`。
    利用者の却下はどのコマンド（`ndf ci answer`・`ndf answer`）で書いても、後からの承認に上書きさせない。同じ 1 回の読み取りで確かめる。

    `answered_at` は記録済みの承認の送り直しで渡す、その承認を記録した時刻。渡すと `yield_to_user` の代わりに、その時刻の秒より後か
    同じ秒に、権限を確かめた書き手が書いた利用者の却下があるときだけ `UserRejected`（`_rejected_after`）。却下の前の承認と、却下の後の承認し直しを分ける。
    権限を確かめた書き手の却下が無く、書き手の権限を今の token で読めない却下があるときは、重なる証跡が投稿済みでも投稿せずに
    `WriterPermissionUnknown`（承認がまだ有効かを確かめられないので、送り直しを成功させない）。

    `viewer` のアカウント ID が読めていなければ、重なりを確かめられないので投稿せずに `TrailError`（`merge_rows` が投げる）。"""
    written, _ = _write_unless_held(
        hub, row, viewer, latest_only=latest_only, preface=preface, yield_to_user=yield_to_user, answered_at=answered_at
    )
    return written


def write_rejection(hub: GitHub, row: MergeRow, viewer: Viewer) -> tuple[bool, bool]:
    """`ndf ci answer` の却下 `row` を `write_merge_row` と同じく書き、投稿したかと、その却下がもう効いていないかを返す。

    効いていないのは、投稿済みの同じ却下の後に同じ対象への承認が書き直され、その承認を `ndf ci merge` が今も数え得るとき
    （`_approved_again`）。打ち直しで、利用者か実行役が承認し直してキューに入れた PR を外さないためである。投稿の確かめと同じ
    1 回の読み取りで決める。新しく投稿したときは、その却下が最新なのでいつも効いている。"""
    written, found = _write_unless_held(hub, row, viewer)
    return written, (not written) and _approved_again(hub, found, viewer, row.target)


def _approved_again(hub: GitHub, found: Sequence[tuple[Authored, MergeRow]], viewer: Viewer, target: MergeTarget) -> bool:
    """`found`（古い順）に、`target` への承認を `ndf ci merge` が今も数え得る書き手がいるか。

    書き手は `viewer` に限らない。`ndf ci merge` は打つアカウントが書いた証跡を数えるので、利用者の個人の token で却下を書いた後に、
    実行役の token で承認し直してキューへ入れることがあるためである。書き手ごとに `merge_approval_of` と同じく、その書き手の証跡で
    選んだ承認の後に、権限を確かめた書き手の利用者の却下が無ければ数え得るとする。`viewer` でない書き手は write 以上の権限を
    確かめた者だけを数え（キューへ入れられない第三者の承認でキューを残さない）、権限を読めない書き手と、承認の後の却下の書き手の
    権限を読めないときは数えない（キューから外すのは戻せるが、残すと却下した対象を GitHub がマージし得る）。"""
    by_writer: defaultdict[int, list[tuple[Authored, MergeRow]]] = defaultdict(list)
    for c, r in found:
        if c.author_id > 0:
            by_writer[c.author_id].append((c, r))
    for written in by_writer.values():
        chosen = merge_judgment([r for _, r in written], target)
        if chosen is None:
            continue
        author = written[-1][0]
        if not same_writer(author, viewer) and hub.trust_known(author) is not True:
            continue
        at = next(i for i, (_, r) in enumerate(found) if r is chosen)
        refused, unknown = _trusted_rejection(hub, found[at + 1 :], Viewer(author.author, author.author_id), target)
        if not refused and not unknown:
            return True
    return False


def _write_unless_held(
    hub: GitHub,
    row: MergeRow,
    viewer: Viewer,
    *,
    latest_only: bool | None = None,
    preface: str = "",
    yield_to_user: bool = False,
    answered_at: datetime | None = None,
) -> tuple[bool, list[tuple[Authored, MergeRow]]]:
    """`write_merge_row` の本体。投稿したかと、読んだ証跡の行とそのコメント（書き手を問わず古い順。投稿した行は含まない）を返す。"""
    if row.answer not in ANSWERS or row.by not in BY_CHOICES:
        raise TrailError(f"#{row.target.number} の証跡の回答 {row.answer!r}・担い手 {row.by!r} を書けない")
    _require_login(viewer)
    found = list(_unedited_rows(hub.comments(row.target.number)))
    rows = _written_by(found, viewer)
    unknown: tuple[str, ...] = ()
    if answered_at is not None:
        refused, unknown = _rejected_after(hub, found, viewer, row.target, answered_at)
    else:
        refused = yield_to_user and _user_rejected(rows, row.target)
    if refused:
        posted = frozenset(pointer for _, r in found if r.answer == APPROVED for pointer in (r.record_id, r.url) if pointer)
        raise UserRejected(f"#{row.target.number} の同じ承認の対象（マージ先と HEAD）に利用者の却下がある", posted)
    # 投稿済みかの確認（証跡の重複を防ぐ）より先に止める。送り直しの成功は承認がまだ有効なことを示し、手順書はそれを受けて
    # `ndf ci merge` へ進む（`ndf ci merge` も `merge_approval_of` で同じ却下を確かめて止まる）
    if unknown:
        raise WriterPermissionUnknown(
            f"#{row.target.number} の承認の後に {'・'.join(unknown)} が書いた却下について、今の認証では書き手の対象リポジトリでの"
            "権限を確かめられない"
        )
    if _already_written(rows, row, latest_only):
        return False, found
    Publisher(hub).comment(row.target.number, preface + render_merge_row(row))
    return True, found


def _user_rejected(rows: Sequence[MergeRow], target: MergeTarget) -> bool:
    """`target` への利用者の最新の行（`rows` は古い順）が却下か。"""
    latest = [r.answer for r in rows if r.by == USER_BY and r.target.same(target)][-1:]
    return latest == [REJECTED]


def _rejected_after(
    hub: GitHub, found: Sequence[tuple[Authored, MergeRow]], viewer: Viewer, target: MergeTarget, answered_at: datetime
) -> tuple[bool, tuple[str, ...]]:
    """`target` への利用者の却下のうち、`answered_at` の秒より後か同じ秒に、権限を確かめた書き手が書いたものが
    `found` にあるかと、権限を読めなかった書き手（あれば真のときは空）。

    `ndf ci answer` は打った token のアカウントで書くので、利用者の個人の token で書いた却下は、送り直す GitHub App の token の
    アカウントとは照らせない。そのため書き手は `viewer` に限らず、対象リポジトリへの write 以上の権限を持つ書き手
    （`GitHub.trust_known`）も数える。write 以上の権限が無いと確かめた書き手（第三者）のコメントでは止めない（利用者が判断を
    変えていないのに承認を取り直させない）。

    今の token では書き手の権限を読めない（照会が 404 かレート制限でない 403）却下があり、権限を確かめた却下が無ければ、
    その書き手を返し、呼び手が同じ証跡の投稿済みかによらず止める。権限の無い書き手として扱うと、利用者の正当な却下を無視して古い承認を
    最新の証跡にするためである。レート制限は `GitHubError` のまま投げる。

    GitHub REST の `created_at` は秒単位で、`answered_at` は秒未満を持つ。先後を決められない同じ秒の却下は後に書かれたものとして
    扱い、古い承認を最新の証跡にしない。作成の時刻が分からない却下も後に書かれたものとして扱う。権限の照会は、ほかの条件に
    当たる、`viewer` 以外の MEMBER・COLLABORATOR の書き手にだけ、書き手ごとに 1 回行う（理由と代わりの案は、設計文書 issues/issue-4520-design.md の「送り直しを止める却下の書き手」）。"""
    since = answered_at.replace(microsecond=0)
    return _trusted_rejection(hub, ((c, r) for c, r in found if c.created is None or c.created >= since), viewer, target)


def _trusted_rejection(
    hub: GitHub, candidates: Iterable[tuple[Authored, MergeRow]], viewer: Viewer, target: MergeTarget
) -> tuple[bool, tuple[str, ...]]:
    """`candidates` のうち `target` への利用者の却下に、`viewer` か write 以上の権限を持つ書き手が書いたものがあるかと、
    権限を読めなかった書き手（あれば真のときは空）。照会の対象と理由は `_rejected_after` のとおり。"""
    unknown: dict[str, None] = {}
    for c, r in candidates:
        if not (r.by == USER_BY and r.answer == REJECTED and r.target.same(target)):
            continue
        if same_writer(c, viewer):
            return True, ()
        trusted = hub.trust_known(c)
        if trusted:
            return True, ()
        if trusted is None:
            unknown[c.author] = None
    return False, tuple(unknown)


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
    foreign = sorted({r.target.repo for r in revocations if not same_repo(r.target.repo, hub.repo)})
    if foreign:
        raise TrailError(f"承認の対象のリポジトリ {'・'.join(foreign)} が今の {hub.repo} と違う。承認の対象のリポジトリで打ち直す")
    publisher = Publisher(hub)
    read: dict[int, list[tuple[Authored, MergeRow]]] = {}
    leaving: dict[int, None] = {}
    others: dict[str, None] = {}
    applied: list[MergeTarget] = []
    for target, approvals, record_id, unconfirmed in revocations:
        if target.number not in read:
            read[target.number] = list(_unedited_rows(hub.comments(target.number)))
        found = read[target.number]
        if unconfirmed and not _traced(found, target, approvals, record_id):
            continue
        applied.append(target)
        mine = _written_by(found, viewer)
        live = _live_approvals(mine, target)
        holders = _other_holders(found, viewer, target, approvals)
        others.update(dict.fromkeys(holders))
        latest_revoked = bool(live) and _points_at(approvals, live[-1])
        kept = bool(live) and not latest_revoked
        if not kept or holders:
            leaving[target.number] = None
        if _not_voided(mine, target, approvals):
            voids = frozenset() if latest_revoked else approvals
            row = MergeRow(REJECTED, REOPEN_BY, target, True, record_id, voids=voids)
            publisher.comment(target.number, render_merge_row(row))
    for number in leaving:
        revoked = [t for t in applied if t.number == number]
        hub.dequeue(number, keep=_queued_on_another(hub.repo, number, viewer, read[number], revoked))
    if others:
        names = "・".join(others)
        raise TrailError(f"取り消す承認の証跡を別のアカウント（{names}）が書いている。承認を書いたアカウントで打ち直す")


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


class WriterPermissionUnknown(TrailError):
    """送り直す承認の後の却下について、書き手の対象リポジトリでの権限を今の token で読めないので、投稿を止めた。"""


class UserRejected(TrailError):
    """利用者が同じ対象を却下しているので、利用者でない担い手の承認を書かない。

    `posted` は、PR に載っている承認の行を指す値（記録の識別子とコメントの URL）。"""

    def __init__(self, message: str, posted: frozenset[str]) -> None:
        super().__init__(message)
        self.posted = posted
