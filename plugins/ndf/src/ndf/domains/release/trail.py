"""リリースの PR の承認の証跡を読み書きし、判定を PR の HEAD の commit status へ付ける。

- 提示（`present`）: 承認資料を、提示した HEAD の SHA を添えて PR へコメントする（会話のセッションが打つ）。資料が対象にした
  コミットが今の HEAD でなければ提示しない
- 回答（`answer`）: 人の回答を証跡のコメントに書き、書いた後に PR を読み直して、回答が今の HEAD への判定として
  届いたことを確かめる。届いていなければ `TrailError`（回答したつもりで止まり続けない）
- 確かめ（`check`）: 証跡を読んで判定し、判定を commit status `approval_decide.STATUS_CONTEXT` に付ける（workflow が打つ）
- 迂回の記録（`write_admin_record`）: 本番の PR を管理者の迂回でマージしたことを、照らした証跡を指すコメントで残す（#3506）。
  マーカー `ADMIN_MARK` は証跡のマーカーと別で、証跡の判定に数えない。旧いプラグイン（`release_lib/approval_trail.py`）と同じマーカーと行を持つ
- 書き手（`trail_writer`）: 承認の証跡を書くのはケースごとに 1 つだけ（#3672 の I12・#3671）。10 系の
  `approval_trail.trail_writer` と同じ表で、ブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）の
  `approval.via` と `merge.actor` で決める

| ケース | 書き手 |
| --- | --- |
| `approval.via: review` | `github`（GitHub のレビューの承認。NDF は書かない） |
| `via: gate` で人が先にマージした、または `merge.actor: human` | `land`（人のマージの記録 `write_human_record`） |
| `via: gate`・`merge.actor: ndf`・人がマージしていない | `answer`（リリース承認ゲートの回答） |

回答は提示した HEAD へのもので、回答するときに HEAD が動いていれば書かずに断る（見ていないコミットを承認しない）。
今の HEAD への最新の提示と同じ資料への回答が既にあれば、提示（質問）を送らない（同じ質問を繰り返さない。#3671）。
資料が違えば、回答があっても提示し直す。利用者の回答は提示した資料の SHA-256 を持ち、最新の提示と違えば書かない（#4446）。

提示は 4 行（マージ先・本番へ反映されるか・設定のバージョン・マージする主体）とリポジトリ・PR 番号を固定し、回答はその提示の
コメントの ID（`--presentation`）と、問うた時点の有効な最新の回答（`--after`）を持つ（#4795）。`answer` は 4 行を回答の時点の値と
照らし、1 つでも違えばどちらの証跡も書かない（I2）。有効な最新の回答は投稿の順でなく回答の連なりの規則（`answer_chain`）で
決め、応答を失った回答の再送が、その間に記録された別の回答を上書きしない（I1・I3）。

マージする主体（`route_decide.merger_of`）が `ndf ci merge` なら、`answer` は利用者の回答の SSOT（`ndf:release-approval`）を書いた
後に、同じ回答からマージの承認の証跡（`ndf:merge-approval`）の写しを作る（#4795 の決定 2）。写しを書くかの規則は
`merge_approval.write_answer_row` が持つ（本番へ反映されない承認は書かない。I4）。写しの投稿に失敗したら SSOT は残し、
`resume`（`answer --resume <SSOT のコメントの ID>`）で写しだけを補う（I3）。

NDF 11.0.52 までが書いた 4 行を持たない古い形の提示と、「回答した提示:」を持たない回答は、別の分岐（`_legacy`）で扱う。古い資料の
届き方のセクションが示した操作と届け先が今の設定と同じで、提示の後にマージ先もマージ先の設定のファイルも変わっていないと証明できる
ときだけ、提示し直さずに承認を引き継ぎ（写しが欠けていれば `answer --resume`）、確かめられなければ新しい形の資料で質問し直す
（設計の「更新の前に提示・回答したリリース」）。

版上げの PR の本文の変更点のブロックは、版上げのコミットの行 `Ndf-Notes` の値と照らす（#4882 の決定 3・不変条件 I3）。違えば、
証跡によらず判定を `stale` にし、提示せず、回答を書かない（承認していない変更点を承認と数えない）。コミットの値は head の SHA が
同じ間は変わらないので、1 回の実行で (リポジトリ, head) ごとに 1 度だけ読む（`recorded_notes`）。行の無い PR は照らさない。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any, NamedTuple, Optional, TypeVar

from ndf import identity
from ndf.adapters import github_merge
from ndf.adapters.github import WRITE_PERMISSIONS, Authored, FileAt, GitHub, GitHubError, Pull, Viewer, same_repo, text_of
from ndf.adapters.publish import Publisher, SteadySecret
from ndf.contracts import facts
from ndf.core import branch_strategy, merge_approval, release_approval, release_config
from ndf.core.branch_strategy import Strategy
from ndf.core.merge_approval import BY_LINE, MVV_BY, USER_BY, TrailError
from ndf.core.production_merge import PROJECT_FILE
from ndf.domains.release import approval_decide, forms_decide, notes_decide, route_decide
from ndf.domains.release.route_decide import Merger

# 迂回の記録のマーカーと行の見出し（旧いプラグインと同じ文字列。作り直しは旧いプラグインを読み込まないため別に持つ）
ADMIN_MARK = f"<!-- {identity.FIXED_WORDS['workflow_namespace']}:admin-merge -->"
# 人のマージの記録のマーカーと行の見出し（10 系の `release_lib/land.py` の `HUMAN_MARK` と同じ文字列）
HUMAN_MARK = f"<!-- {identity.FIXED_WORDS['workflow_namespace']}:human-merge -->"
HUMAN_SHA_LINE = "人がマージした HEAD:"

ADMIN_SHA_LINE = "マージした HEAD:"
ADMIN_TRAIL_LINE = "照らした承認の証跡:"


class Writer(StrEnum):
    """承認の証跡の書き手（10 系の `approval_trail.WRITER_*` と同じ値）。"""

    ANSWER = "answer"  # リリース承認ゲートの回答を書く手順（`release-steps answer`）
    LAND = "land"  # 人のマージの記録（`release-steps merge` がマージ済みを見つけたとき）
    GITHUB = "github"  # GitHub のレビューの承認（NDF は書かない）


WRITER_ANSWER, WRITER_LAND, WRITER_GITHUB = Writer.ANSWER.value, Writer.LAND.value, Writer.GITHUB.value
_SHA = re.compile(r"\b([0-9a-f]{40})\b")

# 判定 → commit status の状態の表（`contracts/domains/approval-states.json`）
APPROVAL_STATES = "approval-states"

# レビューの判定を変える状態（COMMENTED は変えない。GitHub のレビューの判定と同じ）
REVIEW_VERDICTS = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})

# 1 回の実行で読んだ、(リポジトリ, head) ごとの版上げのコミットの変更点の値（`recorded_notes`）
_RECORDED: dict[tuple[str, str], Optional[dict[tuple[str, str], str]]] = {}


def trail_writer(strategy: Strategy, merged_by_human: bool) -> str:
    """承認の証跡の書き手をケースごとに 1 つ返す（モジュールの説明の表。10 系の `approval_trail.trail_writer` と同じ）。"""
    sec = strategy.section
    if sec["approval"]["via"] == "review":
        return WRITER_GITHUB
    if merged_by_human or sec["merge"]["actor"] == "human":
        return WRITER_LAND
    return WRITER_ANSWER


class Read(NamedTuple):
    """PR・判定・提示と、判定に使ったコメントの一覧（`comments`。写しの有無を確かめる呼び手が読み直さずに使う）。"""

    pull: Pull
    judgment: approval_decide.Judgment
    presented: tuple[approval_decide.Presentation, ...] = ()
    comments: tuple[Authored, ...] = ()


def material_digest(material: str) -> str:
    """承認資料のファイル全体の SHA-256（`ndf document-rebuild gate` の `outputs.material.file_sha256` と同じ計算）。"""
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _by_of(body: str) -> str | None:
    """証跡の本文の担い手の行の値。無ければ None。"""
    for line in body.splitlines():
        if line.startswith(BY_LINE):
            return line[len(BY_LINE) :].strip()
    return None


def _counts(hub: GitHub, c: Authored, human_only: bool) -> bool:
    """証跡の判定に数えるコメントか。信用する書き手が書き、作成の後に編集されていない（書き込みの権限を持つ人は他人の
    コメントを編集できる）。`human_only` なら承認は担い手が利用者（`USER_BY`）と明示された証跡だけを数え、変更要求は
    担い手を問わず数える（利用者の承認の後の変更要求を捨てて迂回しない。#3506 の I9）。"""
    if c.edited or (human_only and _by_of(c.body) != USER_BY and not _rejects(c)):
        return False
    return hub.trusts(c)


def _rejects(c: Authored) -> bool:
    """コメントが変更要求（`approval_decide.REJECTED`）の証跡か。"""
    got = approval_decide.parse(0, c.author, c.body)
    return got is not None and got.answer == approval_decide.REJECTED


def recorded_notes(hub: GitHub, pull: Pull) -> Optional[dict[tuple[str, str], str]]:
    """開いた PR のコミットの行 `Ndf-Notes` の値（`notes_decide.recorded`）。無ければ None。同じ実行で同じ head は 1 度だけ読む
    （マージキューの読み直しで照会を増やさない）。読めなければ `GitHubError` を送出する（承認と数えない側へ倒す）。"""
    key = (hub.repo, pull.head_sha)
    if key not in _RECORDED:
        _RECORDED[key] = notes_decide.recorded(hub.compare_commits(pull.base_ref, pull.head_sha), pull.head_sha)
    return _RECORDED[key]


def notes_gap(hub: GitHub, pull: Pull, body: Optional[str] = None) -> list[str]:
    """本文 `body`（省けば `pull.body`）のブロックがコミットの値と違う単位（`<単位> <バージョン>`）。値の無い PR は空。"""
    got = recorded_notes(hub, pull)
    return notes_decide.mismatched(pull.body if body is None else body, got) if got else []


def _refuse_notes_gap(hub: GitHub, number: int, pull: Pull, what: str) -> None:
    """本文の変更点がコミットの値と違えば、`what`（回答・写し）を書かずに `TrailError`。"""
    gap = notes_gap(hub, pull)
    if gap:
        raise TrailError(f"#{number} の{what}を書かない: {approval_decide.notes_stale(gap, pull.head_sha).detail}")


def read(hub: GitHub, number: int, human_only: bool = False, notes_checked: bool = True) -> Read:
    """PR と、信用する書き手の証跡からの判定。`human_only` なら利用者の証跡だけを数える（迂回の前提。#3506 の I9）。"""
    return judged(hub, hub.pull(number), human_only, notes_checked=notes_checked)


_Read = TypeVar("_Read", approval_decide.Trail, approval_decide.Presentation)


def _with_ids(got: list[_Read], found: Sequence[Authored]) -> list[_Read]:
    """読んだ証跡か提示に、元のコメントの ID・書き手のアカウント ID・編集の有無を持たせる（`order` はコメントの並び）。"""
    return [x._replace(comment_id=found[x.order].comment_id, author_id=found[x.order].author_id, edited=found[x.order].edited) for x in got]


def judged(
    hub: GitHub,
    pull: Pull,
    human_only: bool = False,
    found: Optional[Sequence[Authored]] = None,
    now: Optional[approval_decide.Now] = None,
    notes_checked: bool = True,
) -> Read:
    """読んだ PR `pull` と、信用する書き手の証跡からの判定（PR を読み直さない。読んだばかりの呼び手が使う）。
    `human_only` は `read` と同じ。`found` を渡せば、コメントを読み直さずにその一覧で判定する。`now` は判定の時点の値
    （CD の判定。無ければ固定した値を照らさない）。`notes_checked` が偽なら本文の変更点のブロックの不一致を判定に使わない。"""
    if found is None:
        found = hub.comments(pull.number)
    comments = [(c.author, c.body, _counts(hub, c, human_only)) for c in found]
    shown = _with_ids(approval_decide.presentations((c.author, c.body, not c.edited and hub.trusts(c)) for c in found), found)
    gap = notes_gap(hub, pull) if notes_checked else []
    if gap:
        return Read(pull, approval_decide.notes_stale(gap, pull.head_sha), tuple(shown), tuple(found))
    trails = _with_ids(approval_decide.trails(comments), found)
    judgment = approval_decide.judge(trails, shown, now if now is not None else approval_decide.Now(pull.head_sha))
    return Read(pull, judgment, tuple(shown), tuple(found))


def user_judgment_at(hub: GitHub, number: int, sha: str) -> approval_decide.Judgment | None:
    """利用者の証跡（`read` の `human_only`）の判定。判定に使った証跡が `sha` へのものでなければ None。"""
    got = read(hub, number, human_only=True).judgment
    return got if got.trail is not None and got.trail.sha == sha else None


class MergeTerms(NamedTuple):
    """承認の後の `ndf ci merge` に入れる値。`project` はマージ先の `.ndf/project.json` の本文（方式と必須のチェックの取得元）。
    `config`・`presentation`・`approval` は、提示が固定した設定のバージョン・提示と承認した回答のコメントの ID（提示を指す利用者の
    回答でなければ None・0 で、コマンドを提示と回答に結び付けない）。"""

    project: Optional[str] = None
    config: Optional[str] = None
    presentation: int = 0
    approval: int = 0


def _terms(now: _Now, answered: approval_decide.Trail, presentation: int) -> MergeTerms:
    """回答 `answered`（提示 `presentation` への回答）で打つマージの値。MVV 判定の回答は提示を指さず、マージ先に設定が
    無ければ照らすバージョンが無いので、どちらも結び付けない。"""
    bound = answered.by == USER_BY and presentation > 0 and answered.comment_id > 0 and now.pair.base.oid is not None
    if not bound:
        return MergeTerms(now.pair.base.text)
    return MergeTerms(now.pair.base.text, now.fixed.config, presentation, answered.comment_id)


class Presented(NamedTuple):
    """提示の結果。`asked` が偽なら質問を送っていない（今の HEAD への回答が既にある `judgment` を返す）。

    `merger` はマージする主体、`base` は PR のマージ先。`copy_missing` は、既にある回答について I4 が写しを求め、その写しが
    欠けているか（真なら呼び手が写しを補う `answer --resume` を返す）。`presentation` は回答する提示のコメントの ID、`after` は
    その提示への有効な最新の回答のコメントの ID（無ければ 0）、`fixed` は提示が固定した 4 行（#4795）。"""

    head: str
    asked: bool
    judgment: approval_decide.Judgment
    merger: Optional[Merger] = None
    base: str = ""
    copy_missing: bool = False
    presentation: int = 0
    after: int = 0
    fixed: Optional[release_approval.Fixed] = None
    terms: MergeTerms = MergeTerms()


class _Now(NamedTuple):
    """今の 4 行（`fixed`）・マージする主体・設定の照会の応答。"""

    fixed: release_approval.Fixed
    merger: Merger
    pair: release_config.ConfigPair


def _fixed_now(hub: GitHub, pull: Pull, strategy: Strategy) -> _Now:
    """今の 4 行を読む（マージ先と PR の HEAD の設定の照会 1 回）。本番へ反映されるかは両方の設定の論理和で決める（I4）。"""
    return now_of(hub, pull, release_config.read_pair_of(hub, pull), strategy)


def now_of(hub: GitHub, pull: Pull, pair: release_config.ConfigPair, strategy: Strategy) -> _Now:
    """読んだ設定の照会の応答 `pair` と設定 `strategy` からの今の 4 行（照会を打たない）。"""
    merger = route_decide.merger_of(strategy, pull.base_ref, pull.head_ref)
    production = release_config.pair_reaches(pair, hub.repo)
    return _Now(release_approval.Fixed(pull.base_ref, production, str(pair.base.oid), merger.value), merger, pair)


def cd_judged(
    hub: GitHub,
    pull: Pull,
    now: _Now,
    human_only: bool = False,
    found: Optional[Sequence[Authored]] = None,
    notes_checked: bool = True,
) -> Read:
    """CD の判定（`approval-check`・`release-steps merge`）。判定の時点の 4 行 `now` と、提示か SSOT が固定した値を照らす
    （設計の「CD の workflow が SSOT を数える条件」）。今の HEAD への最新の提示が古い形なら、`present` と同じ古い形の分岐（`_legacy`）で
    引き継げると確かめた回答だけを数える（タイムラインの照会はこのときだけ 1 回）。`found` を渡せば、コメントを読み直さない。"""
    if found is None:
        found = hub.comments(pull.number)
    got = judged(hub, pull, human_only, found, approval_decide.Now(pull.head_sha, now.fixed), notes_checked)
    latest = approval_decide.latest_presentation(got.presented, pull.head_sha)
    if latest is None or latest.fixed is not None:
        return got
    legacy = _legacy(hub, pull, got, now, hub.viewer())
    if legacy is None:
        return got
    return judged(hub, pull, human_only, found, approval_decide.Now(pull.head_sha, now.fixed, legacy.comment_id), notes_checked)


def cd_now(hub: GitHub, pull: Pull, pair: release_config.ConfigPair) -> Optional[_Now]:
    """マージ先の設定 `pair` で PR を CD が扱うなら、CD の判定の時点の 4 行（照会を打たない）。扱わない・設定を読めなければ None。"""
    section = _strategy_section(pair.base)
    strategy = Strategy(section) if section is not None else None
    if strategy is None or route_decide.merger_of(strategy, pull.base_ref, pull.head_ref).value not in approval_decide.CD_MERGERS:
        return None
    return now_of(hub, pull, pair, strategy)


def cd_mvv_stale(hub: GitHub, pull: Pull, now: _Now, found: Sequence[Authored]) -> Optional[approval_decide.Judgment]:
    """工程の `release-merge`（`ndf ci merge --production-gate stale`）の照らし合わせ（#4795 の「古い形の MVV 判定の SSOT」）。
    CD の扱う PR（`cd_now` の 4 行 `now`）で、CD と同じ判定（`cd_judged`）が古い MVV 判定（`STALE_MVV`）なら、その判定。ほかは None。
    コメントは呼び手が読んだ一覧 `found` を使う。"""
    judgment = cd_judged(hub, pull, now, found=found).judgment
    return judgment if judgment.stale == approval_decide.STALE_MVV else None


def _mine(author_id: int, viewer: Viewer) -> bool:
    """token の利用者 `viewer` と同じアカウントが書いたか（`merge_approval.same_writer` と同じ比べ方）。"""
    return viewer.account_id > 0 and author_id == viewer.account_id


def _trails(hub: GitHub, found: Sequence[Authored]) -> list[approval_decide.Trail]:
    """信用する書き手が書き、編集されていないSSOT（`read` の判定と同じ範囲）。コメントの ID・書き手の ID を持たせる。"""
    return [t for i, c in enumerate(found) if not c.edited and hub.trusts(c) and (t := release_approval.trail_of(c, i)) is not None]


def _chain(hub: GitHub, found: Sequence[Authored], shown: Optional[approval_decide.Presentation]) -> release_approval.Chain:
    """提示 `shown` への回答の連なり（設計の「`--after` の照らし合わせ」の規則）。提示が無ければ空。"""
    if shown is None:
        return release_approval.Chain(None, frozenset())
    return release_approval.answer_chain(_trails(hub, found), shown)


def _judgment_of(t: approval_decide.Trail) -> approval_decide.Judgment:
    """有効な最新の回答 `t` の判定（投稿の順で最後の回答でなく、連なりの規則で決めた回答で返す）。"""
    verb = "承認した" if t.answer == approval_decide.APPROVED else "変更を要求した"
    return approval_decide.Judgment(t.answer, f"{t.author} が {t.sha[:12]} を{verb}", t)


def _skipped_rows(shown: approval_decide.Presentation, chain: release_approval.Chain, sha: str, now: _Now, viewer: Viewer) -> bool:
    """提示を省くか: 最新の提示の資料と 4 行が今と同じで、その提示への回答がある。主体が `ndf ci merge` なら、提示と回答を
    token と同じアカウントが書いている（`ndf ci merge` は別のアカウントの提示への回答から作った写しを数えない）。"""
    answered = chain.latest
    if answered is None or shown.material != sha or shown.fixed != now.fixed:
        return False
    return now.merger != Merger.NDF_CI_MERGE or (_mine(shown.author_id, viewer) and _mine(answered.author_id, viewer))


# 古い形の記録のときだけ打つ照会: PR のコメントとマージ先の変更の順と、マージ先で設定のファイルを最後に変えたコミットの PR
_LEGACY_QUERY = (
    "query($owner: String!, $name: String!, $number: Int!, $ref: String!) { repository(owner: $owner, name: $name) {"
    " pullRequest(number: $number) { timelineItems(last: 100, itemTypes: [ISSUE_COMMENT, BASE_REF_CHANGED_EVENT]) {"
    " nodes { __typename ... on IssueComment { databaseId createdAt } ... on BaseRefChangedEvent { createdAt } } } }"
    f" ref(qualifiedName: $ref) {{ target {{ ... on Commit {{ history(first: 1, path: {json.dumps(PROJECT_FILE)}) {{"
    " nodes { associatedPullRequests(first: 5) { nodes { baseRefName merged mergedAt } } } } } } } } }"
)


def _timeline(hub: GitHub, number: int, base: str) -> Optional[release_approval.Timeline]:
    """古い形の記録を照らすタイムライン（照会 1 回）。読めなければ None（引き継がない）。"""
    try:
        return release_approval.timeline_of(hub.repository(_LEGACY_QUERY, {"number": number, "ref": f"refs/heads/{base}"}))
    except GitHubError:  # noqa: NDF401 ネットワーク: 読めないタイムラインでは引き継がず、新しい形の資料で質問し直す
        return None


def _strategy_section(found: FileAt) -> Optional[Mapping[str, Any]]:
    """照会で読んだ設定の本文の `branch_strategy` のセクション（`load` と同じ検査）。無い・読めなければ None。"""
    try:
        project = json.loads(found.text) if found.text is not None else None
        return branch_strategy.of_project(project).section if isinstance(project, dict) else None
    except (ValueError, branch_strategy.StrategyError):  # noqa: NDF401 ネットワーク: GitHub から読んだ設定が壊れていれば引き継がない
        return None


def _legacy(hub: GitHub, pull: Pull, got: Read, now: _Now, viewer: Viewer) -> Optional[approval_decide.Trail]:
    """今の HEAD への最新の提示が 4 行を持たない古い形なら、引き継げる古い形の回答（設計の「古い形の承認を引き継ぐ条件」）。

    結び付く回答（`legacy_presentation_of`）の有効な最新の回答について、次をすべて確かめたときだけ返す。主体が `ndf ci merge`
    なら提示と回答を token と同じアカウントが書いた。マージ先と PR の HEAD のリリースの設定が同じ。古い資料の届き方のセクションが
    今の HEAD の設定と同じ操作と届け先を示す。提示の後にマージ先とその設定のファイルが変わっていない（照会 1 回）。
    どれかが欠ければ None（呼び手が新しい形の資料で質問し直す）。照会は安い確かめがすべて通った後に 1 回だけ打つ。"""
    latest = approval_decide.latest_presentation(got.presented, pull.head_sha)
    if latest is None or latest.fixed is not None:
        return None
    linked = [t for t in _trails(hub, got.comments) if release_approval.legacy_presentation_of(t, got.presented) == latest]
    answered = release_approval.answer_chain(linked, latest).latest
    if answered is None:
        return None
    if now.merger == Merger.NDF_CI_MERGE and not (_mine(latest.author_id, viewer) and _mine(answered.author_id, viewer)):
        return None
    base, head = _strategy_section(now.pair.base), _strategy_section(now.pair.head)
    if base is None or head is None or release_config.release_differs(base, head):
        return None
    try:
        reach = forms_decide.facts_of(head, pull.base_ref)
    except forms_decide.FormUnsupported:  # noqa: NDF401 ネットワーク: GitHub から読んだ設定の形を扱えなければ引き継がない
        return None
    lines = forms_decide.legacy_reach_lines(release_approval.presented_material(got.comments[latest.order].body))
    if lines is None or not forms_decide.legacy_reach_matches(lines, reach):
        return None
    timeline = _timeline(hub, pull.number, pull.base_ref)
    if timeline is None or not release_approval.legacy_settled(timeline, latest.comment_id, pull.base_ref):
        return None
    return answered


def present(hub: GitHub, number: int, material: str, strategy: Strategy, reask: bool = False) -> Presented:
    """承認資料を提示する。今の HEAD への最新の提示が同じ資料と 4 行で、それへの回答が既にあれば提示せず、その判定を返す
    （同じ質問を繰り返さない。#3671）。資料か 4 行が違えば回答があっても提示し直す（#4446・#4795）。`reask` なら、提示を省く
    条件を満たすときも新しく書かずに、最新の提示への質問（`asked` が真）を返す（利用者が会話で回答を改めた）。

    資料の対象のコミット・「マージ先:」・「設定のバージョン:」の行が今の PR とマージ先の設定と違えば、提示せずに `TrailError`
    （資料の後の変更を含まない資料から承認させない。工程の承認ゲートの資料は 2 行を持たないので提示しない。決定 4）。

    最新の提示が古い形で、引き継げる回答（`_legacy`）があれば、渡された資料を照らす前に、提示せずにその判定を返す（写しが
    欠けていれば `copy_missing`）。固定した値とみなすのは今の 4 行（`_legacy` がマージ先と設定が変わっていないと確かめた）。
    `reask` では引き継がず、新しい形の資料で質問し直す（古い形の提示には回答できない）。
    """
    got = read(hub, number)
    pull, sha = got.pull, material_digest(material)
    now, viewer = _fixed_now(hub, pull, strategy), hub.viewer()
    latest = approval_decide.latest_presentation(got.presented, pull.head_sha)
    held = None if reask else rejected_hold(hub, got, viewer, now)
    if latest is not None and held is not None:
        args = (now.merger, pull.base_ref, True, latest.comment_id, held.comment_id, now.fixed)
        return Presented(pull.head_sha, False, _judgment_of(held), *args)
    # 本文の変更点のブロックがコミットの値と違う PR では、前の回答を引き継がず、下の照らし合わせで提示せずに止まる（#4882 の I3）
    gap = notes_gap(hub, pull)
    legacy = None if reask or gap else _legacy(hub, pull, got, now, viewer)
    if latest is not None and legacy is not None:
        missing = now.merger == Merger.NDF_CI_MERGE and _copy_missing(legacy, got.comments, viewer, now.fixed.production)
        args = (now.merger, pull.base_ref, missing, latest.comment_id, legacy.comment_id, now.fixed)
        return Presented(pull.head_sha, False, _judgment_of(legacy), *args, _terms(now, legacy, latest.comment_id))
    chain = _chain(hub, got.comments, latest)
    if not gap and latest is not None and chain.latest is not None and _skipped_rows(latest, chain, sha, now, viewer):
        answered = chain.latest
        missing = not reask and now.merger == Merger.NDF_CI_MERGE and _copy_missing(answered, got.comments, viewer, now.fixed.production)
        args = (now.merger, pull.base_ref, missing, latest.comment_id, answered.comment_id, now.fixed)
        return Presented(pull.head_sha, reask, _judgment_of(answered), *args, _terms(now, answered, latest.comment_id))
    wrong = release_approval.material_wrong(material, pull.head_sha, pull.base_ref, now.fixed.config)
    if wrong:
        raise TrailError(
            f"#{number} の承認資料が今の PR とマージ先の設定に合わない: {'、'.join(wrong)}（release-steps materials で資料を"
            "組み直す。工程の承認ゲートの資料は release-steps で提示しない）"
        )
    for where, differs in (("承認資料", notes_gap(hub, pull, material)), ("PR の本文", gap)):
        if differs:
            raise TrailError(
                f"#{number} の{where}の変更点のブロック {'、'.join(differs)} が {pull.head_sha[:12]} のコミットの値と違う"
                "（変更点のブロックを組み直してから資料を作り直す）"
            )
    over = notes_decide.excess(material, now.fixed, hub.repo, number)
    if over > 0:
        raise TrailError(f"#{number} の提示のコメントが上限を {over} 文字超える（変更点のブロックの外を縮める）")
    request = approval_decide.render_request(material, pull.head_sha, sha, now.fixed, hub.repo, number)
    try:
        posted = Publisher(hub).comment_unchanged(number, request, steady=notes_decide.inner_spans)
    except SteadySecret:
        raise TrailError(f"#{number} の承認資料の変更点のブロックに秘密の環境変数の値がある（値を消してから組み直す）") from None
    if posted is None:
        raise TrailError(
            f"#{number} の承認資料に、PR へ書く前に伏せる値（秘密など）がある。示す本文と回答の資料が違わないように、"
            "ndf document-rebuild gate が返した資料で提示し直す"
        )
    return Presented(pull.head_sha, True, got.judgment, now.merger, pull.base_ref, False, posted.comment_id, 0, now.fixed)


def rejected_hold(hub: GitHub, got: Read, viewer: Viewer, now: _Now) -> Optional[approval_decide.Trail]:
    """資料の照らし合わせで止まる前に引き継ぐ却下（設計の「資料の照らし合わせで止まる場合の却下の再開」の 5 つの条件）。

    PR がキューにあり、今の HEAD への最新の提示への有効な最新の回答が token の利用者の `--by user` の却下で、その提示が固定した
    リポジトリ・PR 番号・HEAD・マージ先が今の PR と同じで、却下より後の承認が無ければ、その却下（呼び手が `--resume` を返す）。
    設定のバージョンと主体は見ない（外す処理は設定が変わっても行う）。"""
    pull = got.pull
    latest = approval_decide.latest_presentation(got.presented, pull.head_sha)
    if not now.pair.pull.in_queue or latest is None or latest.fixed is None:
        return None
    rejected = _chain(hub, got.comments, latest).latest
    if rejected is None or rejected.answer != approval_decide.REJECTED or rejected.by != USER_BY or rejected.edited:
        return None
    if not _mine(rejected.author_id, viewer) or latest.number != pull.number or not same_repo(str(latest.repo), hub.repo):
        return None
    if latest.fixed.base != pull.base_ref or _later_approval(hub, pull, now.merger, got.comments, got, rejected.comment_id):
        return None
    return rejected


def _copy_missing(answered: approval_decide.Trail, found: Sequence[Authored], viewer: Viewer, reaches: bool) -> bool:
    """既にある利用者の回答 `answered` について、I4 が写しを求め、その写しが欠けているか。token の利用者が書いた回答だけを見る
    （別のアカウントの回答から作った写しは `ndf ci merge` が数えない）。写しは判定に使ったコメントの一覧 `found` から探す
    （PR のコメントを読み直さない）。`reaches` は提示が固定した「本番へ反映されるか」。"""
    if answered.by != USER_BY or answered.comment_id <= 0 or not _mine(answered.author_id, viewer):
        return False
    if answered.answer == approval_decide.APPROVED and not reaches:
        return False
    record = merge_approval.copy_record(answered.comment_id)
    return not any(r.record_id == record for r in merge_approval.counted_rows(found, viewer))


class Shown(NamedTuple):
    """回答のコマンドが運ぶ値: 提示した HEAD と、利用者が回答した資料のファイル全体の SHA-256（MVV 判定の回答は None）。
    `presentation` は回答する提示のコメントの ID、`after` は問うた時点の有効な最新の回答のコメントの ID（0 は `none`）、
    `judged` は MVV 判定が読んだ資料のマージ先・設定のバージョン（`merger` は使わない）。"""

    head: str
    material_sha256: str | None = None
    presentation: Optional[int] = None
    after: Optional[int] = None
    judged: Optional[release_approval.Fixed] = None


class Answered(NamedTuple):
    """`answer` と `resume` の結果。`merge_approval` は写しの結果（`merge_approval.WRITTEN` など）、`origin` は SSOT のコメントの ID、
    `merger` はマージする主体（設定を渡さなければ None）、`base` は PR のマージ先。"""

    judgment: approval_decide.Judgment
    merge_approval: str
    origin: int
    merger: Optional[Merger] = None
    base: str = ""
    # 却下で PR をマージキューから外した結果（外さない回答は None。#4795）
    dequeue: Optional[github_merge.Dequeued] = None
    terms: MergeTerms = MergeTerms()

    @property
    def approved(self) -> bool:
        return self.judgment.approved


class CopyFailed(TrailError):
    """SSOT は書いたが、写しの投稿か、却下で PR をマージキューから外すことに失敗した。`origin` は SSOT のコメントの ID、
    `resumed` は `resume` の打ち直しで失敗したか、`dequeue` は却下でキューから外した結果（外さない回答は None）。"""

    def __init__(
        self,
        detail: str,
        origin: int,
        resumed: bool,
        merger: Optional[Merger] = None,
        dequeue: Optional[github_merge.Dequeued] = None,
        copied: str = merge_approval.FAILED,
    ) -> None:
        super().__init__(detail)
        self.origin, self.resumed, self.merger, self.dequeue, self.copied = origin, resumed, merger, dequeue, copied


def _hold(hub: GitHub, number: int, origin: int, entry_at: Optional[str] = None) -> github_merge.Dequeued:
    """却下 `origin` を記録した後に、PR をマージキューから外す（設計の「キューに入った後の却下」。外す意図と結果を記録する）。

    却下を記録した直後の `answer` は追加時刻を渡さない（却下の前に読んだ項目は、却下の後にキューにある項目を確かめる値にならない）。"""
    return merge_approval.dequeue_recorded(hub, number, origin, "却下を記録した", entry_at).dequeued


def _held(number: int, origin: int, dequeue: Optional[github_merge.Dequeued], copied: str, merger: Optional[Merger], resumed: bool) -> None:
    """却下でキューから外せなかったか、外す前にマージされていれば止まる（SSOT は残す）。外せた・キューに無ければ何もしない。"""
    if dequeue is None:
        return
    if dequeue.result == github_merge.DEQUEUE_MERGED:
        raise TrailError(f"#{number} はキューから外す前にマージされました（却下は記録した）。戻すには別の PR を出す")
    if dequeue.result == github_merge.DEQUEUE_FAILED:
        redo = f"ndf release-steps answer --repo <リポジトリ> --pr {number} --resume {origin} --by user"
        detail = f"#{number} の却下（コメント {origin}）は記録したが、PR をマージキューから外せない。{redo} で外し直す（写し: {copied}）"
        raise CopyFailed(detail, origin, resumed, merger, dequeue, copied)


def _refuse_writer(number: int, strategy: Strategy) -> None:
    """設定から決めた書き手（`trail_writer`）が回答の手順でなければ、書かずに `TrailError`（書き手を 1 つに保つ。#3671）。"""
    writer = trail_writer(strategy, merged_by_human=False)
    if writer != WRITER_ANSWER:
        raise TrailError(
            f"#{number} の承認の証跡の書き手は {writer} で、リリース承認ゲートの回答を書かない（設定の approval.via・merge.actor）"
        )


def _viewer(hub: GitHub, number: int) -> Viewer:
    """写しを書く token の利用者。アカウント ID を読めなければ、どちらの証跡も書く前に `TrailError`（I3）。"""
    viewer = hub.viewer()
    if viewer.account_id <= 0:
        raise TrailError(f"#{number}: {merge_approval.NO_LOGIN}")
    return viewer


class _Copying(NamedTuple):
    """写しを書く前提。`viewer` は token の利用者、`fixed` は元の提示が固定した 4 行（写しの対象のマージ先と、本番へ反映されるか。
    I4）。`seen` は読んだばかりのコメントの一覧（既にある写しを探す。PR のコメントを読み直さない）。"""

    viewer: Viewer
    fixed: release_approval.Fixed
    seen: Sequence[Authored] = ()
    # 却下で PR をマージキューから外した結果（写しの失敗の理由と結果へ添える。外さない回答は None）
    dequeue: Optional[github_merge.Dequeued] = None


def _write_copy(hub: GitHub, pull: Pull, value: str, origin: int, copying: _Copying, resumed: bool) -> str:
    """SSOT `origin` から写しを書く。対象のマージ先と本番へ反映されるかは、元の提示が固定した値から取る（I2）。既にある写しは、
    読んだばかりのコメントの一覧 `copying.seen` から探す。投稿に失敗したら `CopyFailed`（SSOT は残す）。"""
    fixed = copying.fixed
    target = merge_approval.MergeTarget(hub.repo, pull.number, fixed.base, pull.head_sha)
    row = merge_approval.MergeRow(value, USER_BY, target, fixed.production, merge_approval.copy_record(origin), origin)
    try:
        return merge_approval.write_answer_row(hub, row, copying.viewer, fixed.production, copying.seen)
    except GitHubError as exc:
        redo = f"ndf release-steps answer --repo {hub.repo} --pr {pull.number} --resume {origin} --by user"
        detail = (
            f"#{pull.number} の回答の SSOT（コメント {origin}）は書いたが、マージの承認の証跡の写しを書けない: {exc}。"
            f"SSOT は残っている。原因を直した後に {redo} で写しだけを補う"
        )
        if copying.dequeue is not None and copying.dequeue.result == github_merge.DEQUEUE_FAILED:
            detail += "。PR をマージキューからも外せなかった（同じ --resume が両方を補う）"
        raise CopyFailed(detail, origin, resumed, Merger.NDF_CI_MERGE, copying.dequeue) from exc


_OTHER_ANSWER = "にこの回答を問うた後に別の回答が記録された。present を打ち直して今の回答を確かめる"


def _resent(number: int, chain: release_approval.Chain, after: int, value: str, viewer: Viewer) -> int:
    """回答のコマンドの扱い。新しい回答なら 0、同じ回答の打ち直しならその回答のコメントの ID を返し、それ以外（問うた後に別の
    回答が記録された）は `TrailError`（設計の「応答を失った回答の再送」）。"""
    latest = chain.latest
    if (latest is None and after == 0) or (latest is not None and latest.comment_id == after):
        return 0
    if (
        latest is not None and latest.after == after and latest.answer == value and latest.by == USER_BY
        and _mine(latest.author_id, viewer) and not latest.edited
    ):  # fmt: skip
        return latest.comment_id
    raise TrailError(f"#{number} {_OTHER_ANSWER}")


def _current_presentation(number: int, got: Read, shown: Shown) -> approval_decide.Presentation:
    """回答する提示が今の HEAD への最新の提示で、資料の SHA-256 が同じで、4 行を持つこと。違えば `TrailError`。"""
    latest = approval_decide.latest_presentation(got.presented, got.pull.head_sha)
    if latest is None or latest.comment_id != shown.presentation or latest.material != shown.material_sha256:
        target = f"提示 {shown.presentation}（資料 {str(shown.material_sha256)[:12]}）"
        now = f"提示 {latest.comment_id}（資料 {str(latest.material)[:12]}）" if latest is not None else "（提示が無い）"
        raise TrailError(f"#{number} の回答の{target}が今の HEAD への最新の{now}でない（提示し直した資料に回答を取り直す）")
    if latest.fixed is None:
        raise TrailError(f"#{number} の提示（コメント {latest.comment_id}）は固定した値を持たない古い形。present を打ち直す")
    return latest


def _refuse_moved(number: int, fixed: release_approval.Fixed, now: _Now) -> None:
    """提示が固定した 4 行が今と違えば、どちらの証跡も書かずに `TrailError`（回答の時点の値で証跡を書かない。I2）。"""
    wrong = release_approval.fixed_mismatch(fixed, now.fixed)
    if wrong:
        raise TrailError(
            f"#{number} の提示の後に {'・'.join(w.rstrip(':') for w in wrong)} が変わった。release-steps materials で資料を組み直して"
            "提示し直す"
        )


def answer(hub: GitHub, number: int, value: str, by: str, presented: Shown, strategy: Strategy) -> Answered:
    """回答を証跡に書き、届いたことを読み直して確かめる。

    設定 `strategy` から決めた書き手（`trail_writer`）が回答の手順でなければ書かずに `TrailError`（書き手を 1 つに保つ。#3671）。
    利用者の回答（`--by user`）は、回答する提示が今の HEAD への最新の提示で、資料の SHA-256 と 4 行（マージ先・本番へ反映されるか・
    設定のバージョン・マージする主体）が今と同じときだけ書く（I2）。主体が `ndf ci merge` なら提示の書き手が token の利用者で
    あることも求める。`--after` で新しい回答・同じ回答の打ち直し・問うた後の別の回答を見分け、打ち直しならSSOTを書かない。

    主体が `ndf ci merge` なら、利用者の回答の SSOT を書いた後に写しを作る。token の利用者を読めなければ SSOT も書かずに止まり、
    写しの投稿だけが失敗したら SSOT を残して `CopyFailed`（I3）。MVV 判定の回答は `_answer_mvv`。
    """
    _refuse_writer(number, strategy)
    if by == MVV_BY:
        return _answer_mvv(hub, number, value, presented, strategy)
    got = read(hub, number)
    pull = got.pull
    if pull.head_sha != presented.head:
        raise TrailError(f"#{number} の HEAD が提示した {presented.head[:12]} から {pull.head_sha[:12]} へ動いた（提示し直す）")
    _refuse_notes_gap(hub, number, pull, "回答")
    shown = _current_presentation(number, got, presented)
    now = _fixed_now(hub, pull, strategy)
    _refuse_moved(number, shown.fixed, now)
    copying = now.merger == Merger.NDF_CI_MERGE
    # 写しを書く前提（利用者・提示の書き手）は、SSOT を書く前に確かめる（読めずに止まっても SSOT だけが残らない）
    viewer = _viewer(hub, number) if copying else hub.viewer()
    if copying and not _mine(shown.author_id, viewer):
        raise TrailError(
            f"#{number} の提示（コメント {shown.comment_id}）を token と別のアカウントが書いた。ndf ci merge はその提示への回答を"
            "数えないので、マージを打つ token と同じアカウントで present を打ち直す"
        )
    if presented.after is None:
        raise TrailError(f"#{number} の利用者の回答は、問うた時点の有効な最新の回答（--after）が要る（present の routes を打つ）")
    after = presented.after
    origin = _resent(number, _chain(hub, got.comments, shown), after, value, viewer)
    found: Sequence[Authored] = got.comments
    if origin == 0:
        body = approval_decide.render_trail(
            value, pull.head_sha, by, presented.material_sha256, release_approval.Answering(shown.comment_id, after)
        )
        origin = Publisher(hub).comment(number, body).comment_id
        again = read(hub, number)
        latest = approval_decide.latest_presentation(again.presented, pull.head_sha)
        chain = _chain(hub, again.comments, shown)
        if latest is None or latest.comment_id != shown.comment_id or chain.latest is None or chain.latest.comment_id != origin:
            raise TrailError(f"#{number} {_OTHER_ANSWER}")
        found = again.comments
    effective = next(t for t in _trails(hub, found) if t.comment_id == origin)
    # 却下は、写しの投稿より先に PR をマージキューから外す（どちらの失敗でももう片方を試みる）
    dequeue = _hold(hub, number, origin) if value == approval_decide.REJECTED else None
    copied = merge_approval.NOT_REQUIRED
    if copying:
        copied = _write_copy(hub, pull, value, origin, _Copying(viewer, shown.fixed, found, dequeue), False)
    _held(number, origin, dequeue, copied, now.merger, resumed=False)
    terms = _terms(now, effective, shown.comment_id)
    return Answered(_judgment_of(effective), copied, origin, now.merger, pull.base_ref, dequeue, terms)


def _held_mvv(
    judgment: approval_decide.Judgment, value: str, head: str, judged: Optional[release_approval.Fixed]
) -> Optional[approval_decide.Trail]:
    """判定に使っている証跡が、書こうとしている MVV 判定の回答と同じならその証跡。違えば None。"""
    held = judgment.trail
    if held is None or judgment.state != value or (held.answer, held.sha, held.by) != (value, head, MVV_BY):
        return None
    kept, now = ((f.base, f.config, f.merger) if f is not None else None for f in (held.judged, judged))
    return held if kept == now else None


def _answer_mvv(hub: GitHub, number: int, value: str, presented: Shown, strategy: Strategy) -> Answered:
    """MVV 判定の回答を書く。資料の SHA-256 も提示も受けず、提示が無くても今の HEAD でSSOTだけを書く（#4446）。

    判定が読んだ資料のマージ先・設定のバージョン（`presented.judged`）を渡せば、今の HEAD・マージ先・設定のバージョンと照らし、
    1 つでも違えばSSOTを書かずに `JudgmentStale`（判定を取り直す）。同じなら 3 行（マージ先・設定のバージョン・主体）をSSOTに書く。"""
    if presented.material_sha256 is not None:
        raise TrailError(f"#{number} への MVV 判定の回答は資料の SHA-256 を受けない（人に資料を示さずに通す経路）")
    got = read(hub, number)
    pull = got.pull
    moved = f"HEAD が判定した {presented.head[:12]} から {pull.head_sha[:12]} へ動いた"
    judged: Optional[release_approval.Fixed] = None
    project: Optional[str] = None
    if presented.judged is not None:
        if pull.head_sha != presented.head:
            raise merge_approval.JudgmentStale(f"#{number} の MVV 判定の後に {moved}。判定を取り直す")
        now = _fixed_now(hub, pull, strategy)
        fixed, project = now.fixed, now.pair.base.text
        wrong = [
            f"{name.rstrip(':')}（判定 {a}、今は {b}）"
            for name, a, b in (
                (release_approval.BASE_LINE, presented.judged.base, fixed.base),
                (release_approval.CONFIG_LINE, presented.judged.config, fixed.config),
            )
            if a != b
        ]
        if wrong:
            raise merge_approval.JudgmentStale(f"#{number} の MVV 判定の後に {'・'.join(wrong)} が変わった。判定を取り直す")
        judged = fixed
    elif pull.head_sha != presented.head:
        raise TrailError(f"#{number} の {moved}（提示し直す）")
    _refuse_notes_gap(hub, number, pull, "回答")
    merger = route_decide.merger_of(strategy, pull.base_ref, pull.head_ref)
    # 判定に使っている証跡が同じ回答・HEAD・担い手・判定した値なら投稿しない（打ち直しで同じ証跡を重ねない）
    held = _held_mvv(got.judgment, value, pull.head_sha, judged)
    if held is not None:
        origin = held.comment_id
    else:
        body = approval_decide.render_trail(value, pull.head_sha, MVV_BY, judged=judged)
        origin = Publisher(hub).comment(number, body).comment_id
    after = read(hub, number)
    if after.judgment.state != value or after.pull.head_sha != pull.head_sha:
        raise TrailError(f"#{number} へ書いた回答 {value} が判定に届いていない（判定: {after.judgment.detail}）")
    if project is None and value == approval_decide.APPROVED and merger == Merger.NDF_CI_MERGE:
        project = hub.branch_file(pull.base_ref, PROJECT_FILE).text  # 返すマージのコマンドの方式と必須のチェックの取得元
    terms = MergeTerms(project)
    return Answered(after.judgment, merge_approval.NOT_REQUIRED, origin, merger, pull.base_ref, terms=terms)


def resume(hub: GitHub, number: int, origin: int, by: str, strategy: Strategy) -> Answered:
    """SSOT `origin` から写しだけを補う（`answer --resume`。SSOT は書かない。I3）。

    写しを作るのは、元の回答が今の HEAD への最新の提示への有効な最新の回答で、利用者の回答で、token の利用者が書き、
    編集されていないときだけ。回答した提示も token の利用者が書き、その 4 行が今と同じでなければならない（I2）。写しの対象の
    マージ先と本番へ反映されるかは、元の提示が固定した値から取る。条件を欠けば、どちらの証跡も書かずに `TrailError`。主体が
    `ndf ci merge` でなければ写しは要らない（`NOT_REQUIRED`）。投稿にまた失敗したら `CopyFailed`（`resumed` が真）。"""
    _refuse_writer(number, strategy)
    if by != USER_BY:
        raise TrailError(f"#{number} の写しを補うのは利用者（{USER_BY}）の回答だけ（渡された担い手: {by}）")
    pull = hub.pull(number)
    merger = route_decide.merger_of(strategy, pull.base_ref, pull.head_ref)
    found = hub.comments(number)
    got = judged(hub, pull, found=found)
    trail = next((t for i, c in enumerate(found) if c.comment_id == origin and (t := release_approval.trail_of(c, i))), None)
    # 却下の再開は、提示の 4 行の照らし合わせによらず、却下が今も有効なら PR をマージキューから外す（誤ったマージを防ぐ側の操作）
    dequeue = _resume_hold(hub, pull, merger, found, got, trail) if trail is not None and trail.answer == approval_decide.REJECTED else None
    if merger != Merger.NDF_CI_MERGE:
        _held(number, origin, dequeue, merge_approval.NOT_REQUIRED, merger, resumed=True)
        return Answered(got.judgment, merge_approval.NOT_REQUIRED, origin, merger, pull.base_ref, dequeue)
    viewer = _viewer(hub, number)
    now = merge_approval.MergeTarget(hub.repo, number, pull.base_ref, pull.head_sha)
    state = merge_approval.origin_states(found, viewer, now, hub.trusts).get(origin)
    if dequeue is not None and (state is None or not state.effective):
        # 却下の後に別の回答が記録された。先の却下の写しは要らない（後の承認は取り消さない）ので、キューの結果だけを返す
        _held(number, origin, dequeue, merge_approval.NOT_REQUIRED, merger, resumed=True)
        return Answered(got.judgment, merge_approval.NOT_REQUIRED, origin, merger, pull.base_ref, dequeue)
    if state is None or not state.effective or trail is None:
        raise TrailError(
            f"#{number} の元の回答（コメント {origin}）は、今の HEAD {pull.head_sha[:12]} への最新の提示への有効な最新の回答でない"
            "（その後に回答か提示があった）。present を打ち直して今の回答を確かめる"
        )
    current = _origin_fixed(hub, got, trail, strategy, viewer)
    if trail.answer == approval_decide.APPROVED:  # 回答の後に本文の変更点が直された承認は、写しを作らない（#4882 の I3）
        _refuse_notes_gap(hub, number, pull, "写し")
    copied = _write_copy(hub, pull, trail.answer, origin, _Copying(viewer, current.fixed, found, dequeue), True)
    _held(number, origin, dequeue, copied, merger, resumed=True)
    # 「回答した提示:」の無い古い形の回答は、今の HEAD への最新の提示への回答と確かめてある（`_origin_fixed`）
    latest = approval_decide.latest_presentation(got.presented, pull.head_sha)
    presentation = trail.presentation if trail.presentation is not None else latest.comment_id if latest is not None else 0
    return Answered(_judgment_of(trail), copied, origin, merger, pull.base_ref, dequeue, _terms(current, trail, presentation))


def _later_approval(hub: GitHub, pull: Pull, merger: Merger, found: Sequence[Authored], got: Read, origin: int) -> bool:
    """却下 `origin` より後に投稿された、今の設定でマージを担う経路が承認と数える承認があるか（設計の「却下への `--resume`」の表）。

    `ndf ci merge` の承認の判定（写しと従来の経路の証跡）で数え、主体が workflow なら CD の判定（`approval_decide.judge`）も数える。"""
    viewer = hub.viewer()
    now = merge_approval.MergeTarget(hub.repo, pull.number, pull.base_ref, pull.head_sha)
    if viewer.account_id > 0:
        origins = merge_approval.origin_states(found, viewer, now, hub.trusts)
        row = merge_approval.merge_judgment(merge_approval.counted_rows(found, viewer), now, origins)
        if row is not None:
            return True
    if merger in (Merger.WORKFLOW, Merger.WORKFLOW_DISPATCH):
        trail = got.judgment.trail
        return got.judgment.approved and trail is not None and trail.comment_id > origin
    return False


def _resume_hold(
    hub: GitHub, pull: Pull, merger: Merger, found: Sequence[Authored], got: Read, trail: approval_decide.Trail
) -> github_merge.Dequeued:
    """却下への `--resume` で、PR がキューにあり却下より後の承認が無ければ、判定に使った照会の項目にだけ外す。"""
    if _later_approval(hub, pull, merger, found, got, trail.comment_id):
        return github_merge.Dequeued(github_merge.SUPERSEDED)
    pair = release_config.read_pair_of(hub, pull)
    if not pair.pull.in_queue:
        return github_merge.Dequeued(github_merge.NOT_QUEUED)
    return _hold(hub, pull.number, trail.comment_id, pair.pull.enqueued_at)


def _origin_fixed(hub: GitHub, got: Read, trail: approval_decide.Trail, strategy: Strategy, viewer: Viewer) -> _Now:
    """写しの元の回答 `trail` が回答した提示の固定した 4 行が今と同じと確かめた、今の値（違えば `TrailError`。I2）。

    「回答した提示:」を持たない古い形の回答は、`present` と同じ古い形の分岐（`_legacy`）で引き継げるときだけ今の 4 行を返す。
    提示を固定した値を持ち token と同じアカウントが書いた提示として読めなければ `TrailError`（present を打ち直す）。"""
    pull, number = got.pull, got.pull.number
    now = _fixed_now(hub, pull, strategy)
    if trail.presentation is None:
        legacy = _legacy(hub, pull, got, now, viewer)
        if legacy is None or legacy.comment_id != trail.comment_id:
            raise TrailError(
                f"#{number} の元の回答（コメント {trail.comment_id}）は古い形の提示への回答で、資料の届き方・マージ先・設定が今と"
                "同じだと確かめられない。present を打ち直して新しい形の資料で質問し直す"
            )
        return now
    shown = next((p for p in got.presented if p.comment_id == trail.presentation), None)
    if shown is None or shown.fixed is None or not _mine(shown.author_id, viewer):
        raise TrailError(
            f"#{number} の元の回答（コメント {trail.comment_id}）が回答した提示を、固定した値を持ち token と同じアカウントが書いた"
            "提示として読めない。present を打ち直す"
        )
    _refuse_moved(number, shown.fixed, now)
    return now


def post_status(hub: GitHub, sha: str, judgment: approval_decide.Judgment) -> None:
    """判定を commit status に付ける。"""
    payload = {
        "state": facts.value(APPROVAL_STATES, judgment.state, "commit_state"),
        "context": approval_decide.STATUS_CONTEXT,
        "description": judgment.detail[:140],
    }
    hub.rest("POST", f"/repos/{hub.repo}/statuses/{sha}", payload)


def review_commit(hub: GitHub, number: int) -> str | None:
    """`approval.via: review` の承認: write 以上の権限を持つ人の最新の承認のレビューのコミット（無ければ None）。

    人ごとに最後の判定（`REVIEW_VERDICTS`）だけを数え、承認の後に同じ人が変更要求していれば前の承認を使わない（10 系の
    `approval_trail.approved_review_commit` と同じ）。"""
    last: dict[str, dict] = {}
    for r in sorted((r for r in hub.reviews(number) if isinstance(r, dict)), key=lambda r: text_of(r.get("submitted_at"))):
        if r.get("state") in REVIEW_VERDICTS:
            user = r.get("user")
            last[text_of(user.get("login")) if isinstance(user, dict) else ""] = r
    got = [
        r
        for login, r in last.items()
        if r.get("state") == "APPROVED" and text_of(r.get("commit_id")) and login and hub.permission(login) in WRITE_PERMISSIONS
    ]
    if not got:
        return None
    return text_of(max(got, key=lambda r: text_of(r.get("submitted_at")))["commit_id"]).lower()


def check(hub: GitHub, number: int, human_only: bool = False) -> Read:
    """証跡を読んで判定し、PR の HEAD へ commit status を付ける。"""
    got = read(hub, number, human_only)
    post_status(hub, got.pull.head_sha, got.judgment)
    return got


def render_admin_record(sha: str, trail_url: str) -> str:
    """迂回の記録の本文（証跡のマーカーを持たない）。"""
    if not _SHA.fullmatch(sha):
        raise ValueError(f"マージした HEAD は 40 桁の SHA（渡された値: {sha!r}）")
    return (
        f"{ADMIN_MARK}\n## 管理者の迂回でマージした\n\n{ADMIN_SHA_LINE} `{sha}`\n"
        f"{ADMIN_TRAIL_LINE} {trail_url if trail_url else '（読めない）'}\n設定: `{PROJECT_FILE}` の `branch_strategy.merge.admin`\n"
    )


def write_admin_record(hub: GitHub, number: int, sha: str) -> tuple[bool, str]:
    """迂回の記録を置く。同じ HEAD の記録が既にあれば置かない（#3506 の I7）。(置いたか, コメントの URL)。

    既にある記録に数えるのは、信用する書き手（`GitHub.trusts`）が書き、編集されていないものだけ（コメントできる誰かが
    マーカーと SHA の入ったコメントを先に置いても、本物の記録を止められない）。

    照らした証跡は、利用者の証跡（`read` の `human_only`）の判定に使ったコメントの URL。読めない・書けなければ `TrailError`。
    """
    try:
        found = hub.comments(number)
        for c in found:
            if ADMIN_MARK in c.body and f"`{sha}`" in c.body and not c.edited and hub.trusts(c):
                return False, c.url
        judged = user_judgment_at(hub, number, sha)
        used = judged.trail.order if judged is not None and judged.trail is not None else None
        trail_url = found[used].url if used is not None and used < len(found) else ""
        url = Publisher(hub).comment(number, render_admin_record(sha, trail_url)).url
    except (GitHubError, ValueError) as exc:
        raise TrailError(f"#{number} に迂回の記録を置けない: {exc}") from None
    return True, url


def _has_trusted_mark(hub: GitHub, number: int, mark: str, sha: str) -> bool:
    """信用する書き手が書き、編集されていない、マーカー `mark` と HEAD `sha` を持つコメントがあるか。"""
    return any(mark in c.body and f"`{sha}`" in c.body and not c.edited and hub.trusts(c) for c in hub.comments(number))


def write_human_record(hub: GitHub, number: int, sha: str) -> bool:
    """人がマージした HEAD の記録を置く（書き手 `land` の証跡。#3672 の I12）。同じ HEAD の記録が既にあれば置かない。

    置いたら真。読めない・書けなければ `TrailError`。
    """
    if not _SHA.fullmatch(sha):
        raise TrailError(f"#{number} の人のマージの HEAD が 40 桁の SHA でない: {sha!r}")
    try:
        if _has_trusted_mark(hub, number, HUMAN_MARK, sha):
            return False
        Publisher(hub).comment(number, f"{HUMAN_MARK}\n{HUMAN_SHA_LINE} `{sha}`\n")
    except GitHubError as exc:
        raise TrailError(f"#{number} に人のマージの記録を置けない: {exc}") from None
    return True
