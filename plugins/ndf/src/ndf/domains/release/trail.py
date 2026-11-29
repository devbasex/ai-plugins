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

マージする主体（`route_decide.merger_of`）が `ndf ci merge` なら、`answer` は利用者の回答の SSOT（`ndf:release-approval`）を書いた
後に、同じ回答からマージの承認の証跡（`ndf:merge-approval`）の写しを作る（#4795 の決定 2）。写しを書くかの規則は
`merge_approval.write_answer_row` が持つ（本番へ反映されない承認は書かない。I4）。写しの投稿に失敗したら SSOT は残し、
`resume`（`answer --resume <SSOT のコメントの ID>`）で写しだけを補う（I3）。
"""

from __future__ import annotations

import hashlib
import re
from enum import StrEnum
from typing import NamedTuple

from ndf import identity
from collections.abc import Sequence
from typing import Optional, TypeVar

from ndf.adapters.github import WRITE_PERMISSIONS, Authored, GitHub, GitHubError, Pull, Viewer, text_of
from ndf.adapters.publish import Publisher
from ndf.contracts import facts
from ndf.core import merge_approval, release_approval, release_config
from ndf.core.branch_strategy import Strategy
from ndf.core.merge_approval import BY_LINE, MVV_BY, USER_BY, TrailError
from ndf.core.production_merge import PROJECT_FILE
from ndf.domains.release import approval_decide, route_decide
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


def read(hub: GitHub, number: int, human_only: bool = False) -> Read:
    """PR と、信用する書き手の証跡からの判定。`human_only` なら利用者の証跡だけを数える（迂回の前提。#3506 の I9）。"""
    return judged(hub, hub.pull(number), human_only)


_Read = TypeVar("_Read", approval_decide.Trail, approval_decide.Presentation)


def _with_ids(got: list[_Read], found: Sequence[Authored]) -> list[_Read]:
    """読んだ証跡か提示に、元のコメントの ID・書き手のアカウント ID・編集の有無を持たせる（`order` はコメントの並び）。"""
    return [x._replace(comment_id=found[x.order].comment_id, author_id=found[x.order].author_id, edited=found[x.order].edited) for x in got]


def judged(hub: GitHub, pull: Pull, human_only: bool = False, found: Optional[Sequence[Authored]] = None) -> Read:
    """読んだ PR `pull` と、信用する書き手の証跡からの判定（PR を読み直さない。読んだばかりの呼び手が使う）。
    `human_only` は `read` と同じ。`found` を渡せば、コメントを読み直さずにその一覧で判定する。"""
    if found is None:
        found = hub.comments(pull.number)
    comments = [(c.author, c.body, _counts(hub, c, human_only)) for c in found]
    shown = _with_ids(approval_decide.presentations((c.author, c.body, not c.edited and hub.trusts(c)) for c in found), found)
    trails = _with_ids(approval_decide.trails(comments), found)
    return Read(pull, approval_decide.judge(trails, shown, pull.head_sha), tuple(shown), tuple(found))


def user_judgment_at(hub: GitHub, number: int, sha: str) -> approval_decide.Judgment | None:
    """利用者の証跡（`read` の `human_only`）の判定。判定に使った証跡が `sha` へのものでなければ None。"""
    got = read(hub, number, human_only=True).judgment
    return got if got.trail is not None and got.trail.sha == sha else None


class Presented(NamedTuple):
    """提示の結果。`asked` が偽なら質問を送っていない（今の HEAD への回答が既にある `judgment` を返す）。

    `merger` はマージする主体（設定を渡さなければ None）、`base` は PR のマージ先。`copy_missing` は、既にある回答について
    I4 が写しを求め、その写しが欠けているか（真なら呼び手が写しを補う `answer --resume` を返す）。"""

    head: str
    asked: bool
    judgment: approval_decide.Judgment
    merger: Optional[Merger] = None
    base: str = ""
    copy_missing: bool = False


def present(hub: GitHub, number: int, material: str, strategy: Optional[Strategy] = None) -> Presented:
    """承認資料を提示する。今の HEAD への最新の提示が同じ資料で、それへの回答が既にあれば提示せず、その判定を返す
    （同じ質問を繰り返さない。#3671）。資料が違えば回答があっても提示し直す（#4446）。

    資料が対象にしたコミット（行 `approval_decide.HEAD_LINE`）が PR の今の HEAD でなければ、提示せずに `TrailError`
    （資料の後に積んだ変更を含まない資料から、新しい HEAD を承認させない。資料を組み直してから提示する）。
    設定 `strategy` を渡すと、マージする主体を決め、既にある回答の写しが欠けていないかを確かめる。
    """
    got = read(hub, number)
    pull, sha = got.pull, material_digest(material)
    merger = route_decide.merger_of(strategy, pull.base_ref, pull.head_ref) if strategy is not None else None
    latest = approval_decide.latest_presentation(got.presented, pull.head_sha)
    if got.judgment.state in approval_decide.ANSWERS and latest is not None and latest.material == sha:
        missing = merger == Merger.NDF_CI_MERGE and _copy_missing(hub, pull, got.judgment.trail, got.comments)
        return Presented(pull.head_sha, False, got.judgment, merger, pull.base_ref, missing)
    shown = approval_decide.material_head(material)
    if shown != pull.head_sha:
        target = shown[:12] if shown else "（資料に無い）"
        raise TrailError(f"#{number} の承認資料が対象にしたコミット {target} が今の HEAD {pull.head_sha[:12]} でない（資料を組み直す）")
    request = approval_decide.render_request(material, pull.head_sha, sha)
    if Publisher(hub).comment_unchanged(number, request) is None:
        raise TrailError(
            f"#{number} の承認資料に、PR へ書く前に伏せる値（秘密など）がある。示す本文と回答の資料が違わないように、"
            "ndf document-rebuild gate が返した資料で提示し直す"
        )
    return Presented(pull.head_sha, True, got.judgment, merger, pull.base_ref)


def _reaches(hub: GitHub, pull: Pull) -> bool:
    """マージが本番へ反映されるか（マージ先と PR の HEAD の設定を 1 回の照会で読み、論理和を取る。I4）。"""
    return release_config.pair_reaches(release_config.read_pair(hub, pull.number, pull.base_ref, pull.head_sha), hub.repo)


def _copy_missing(hub: GitHub, pull: Pull, answered: Optional[approval_decide.Trail], found: Sequence[Authored]) -> bool:
    """既にある利用者の回答 `answered` について、I4 が写しを求め、その写しが欠けているか。token の利用者が書いた回答だけを見る
    （別のアカウントの回答から作った写しは `ndf ci merge` が数えない）。写しは判定に使ったコメントの一覧 `found` から探す
    （PR のコメントを読み直さない）。"""
    viewer = hub.viewer()
    if answered is None or answered.by != USER_BY or answered.comment_id <= 0 or answered.author_id != viewer.account_id:
        return False
    if answered.answer == approval_decide.APPROVED and not _reaches(hub, pull):
        return False
    record = merge_approval.copy_record(answered.comment_id)
    return not any(r.record_id == record for r in merge_approval.counted_rows(found, viewer))


class Shown(NamedTuple):
    """回答した者が見た提示: 提示した HEAD と、利用者が回答した資料のファイル全体の SHA-256（MVV 判定の回答は None）。"""

    head: str
    material_sha256: str | None = None


class Answered(NamedTuple):
    """`answer` と `resume` の結果。`merge_approval` は写しの結果（`merge_approval.WRITTEN` など）、`origin` は SSOT のコメントの ID、
    `merger` はマージする主体（設定を渡さなければ None）、`base` は PR のマージ先。"""

    judgment: approval_decide.Judgment
    merge_approval: str
    origin: int
    merger: Optional[Merger] = None
    base: str = ""

    @property
    def approved(self) -> bool:
        return self.judgment.approved


class CopyFailed(TrailError):
    """SSOT は書いたが、写しの投稿に失敗した。`origin` は SSOT のコメントの ID、`resumed` は `resume` の打ち直しで失敗したか。"""

    def __init__(self, detail: str, origin: int, resumed: bool, merger: Optional[Merger] = None) -> None:
        super().__init__(detail)
        self.origin, self.resumed, self.merger = origin, resumed, merger


def _refuse_writer(number: int, strategy: Optional[Strategy]) -> None:
    """設定から決めた書き手（`trail_writer`）が回答の手順でなければ、書かずに `TrailError`（書き手を 1 つに保つ。#3671）。
    設定を渡さなければ回答の手順とみなす。"""
    writer = trail_writer(strategy, merged_by_human=False) if strategy is not None else WRITER_ANSWER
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
    """写しを書く前提。`viewer` は token の利用者、`reaches` はマージが本番へ反映されるか（I4）。
    `seen` は読んだばかりのコメントの一覧（既にある写しを探す。PR のコメントを読み直さない）。"""

    viewer: Viewer
    reaches: bool
    seen: Sequence[Authored] = ()


def _copying(hub: GitHub, pull: Pull) -> _Copying:
    """写しを書く前提を読む。利用者を読めなければ、どちらの証跡も書く前に `TrailError`（I3）。"""
    return _Copying(_viewer(hub, pull.number), _reaches(hub, pull))


def _write_copy(hub: GitHub, pull: Pull, value: str, origin: int, copying: _Copying, resumed: bool) -> str:
    """SSOT `origin` から写しを書く。既にある写しは、読んだばかりのコメントの一覧 `copying.seen` から探す（PR のコメントを読み直さない）。
    投稿に失敗したら `CopyFailed`（SSOT は残す）。"""
    target = merge_approval.MergeTarget(hub.repo, pull.number, pull.base_ref, pull.head_sha)
    row = merge_approval.MergeRow(value, USER_BY, target, copying.reaches, merge_approval.copy_record(origin), origin)
    try:
        return merge_approval.write_answer_row(hub, row, copying.viewer, copying.reaches, copying.seen)
    except GitHubError as exc:
        redo = f"ndf release-steps answer --repo {hub.repo} --pr {pull.number} --resume {origin} --by user"
        detail = (
            f"#{pull.number} の回答の SSOT（コメント {origin}）は書いたが、マージの承認の証跡の写しを書けない: {exc}。"
            f"SSOT は残っている。原因を直した後に {redo} で写しだけを補う"
        )
        raise CopyFailed(detail, origin, resumed, Merger.NDF_CI_MERGE) from exc


def answer(hub: GitHub, number: int, value: str, by: str, presented: Shown, strategy: Optional[Strategy] = None) -> Answered:
    """回答を証跡に書き、届いたことを読み直して確かめる。

    設定 `strategy` から決めた書き手（`trail_writer`）が回答の手順でなければ書かずに `TrailError`（書き手を 1 つに保つ。#3671）。
    利用者の回答（`--by user`）は回答した資料の SHA-256 が要り、今の HEAD への最新の提示の資料と違えば書かない。MVV 判定の
    回答は資料の SHA-256 を受けず、提示が無くても今の HEAD で書く（#4446）。

    設定 `strategy` を渡し、マージする主体が `ndf ci merge` なら、利用者の回答の SSOT を書いた後に写しを作る。token の利用者を
    読めなければ SSOT も書かずに止まり、写しの投稿だけが失敗したら SSOT を残して `CopyFailed`（I3）。
    """
    _refuse_writer(number, strategy)
    head, material_sha256 = presented
    if by == MVV_BY and material_sha256 is not None:
        raise TrailError(f"#{number} への MVV 判定の回答は資料の SHA-256 を受けない（人に資料を示さずに通す経路）")
    got = read(hub, number)
    pull = got.pull
    if pull.head_sha != head:
        raise TrailError(f"#{number} の HEAD が提示した {head[:12]} から {pull.head_sha[:12]} へ動いた（提示し直す）")
    if by == USER_BY:
        latest = approval_decide.latest_presentation(got.presented, pull.head_sha)
        if material_sha256 is None or latest is None or latest.material != material_sha256:
            shown = latest.material[:12] if latest is not None and latest.material else "（提示が無い）"
            raise TrailError(
                f"#{number} の回答の資料 {str(material_sha256)[:12]} が最新の提示 {shown} と違う（提示し直した資料に回答を取り直す）"
            )
    merger = route_decide.merger_of(strategy, pull.base_ref, pull.head_ref) if strategy is not None else None
    copying = by == USER_BY and merger == Merger.NDF_CI_MERGE
    # 写しを書く前提（利用者・本番へ反映されるか）は、SSOT を書く前に読む（読めずに止まっても SSOT だけが残らない）
    plan = _copying(hub, pull) if copying else None
    posted = Publisher(hub).comment(number, approval_decide.render_trail(value, pull.head_sha, by, material_sha256))
    after = read(hub, number)
    if after.judgment.state != value or after.pull.head_sha != pull.head_sha:
        raise TrailError(f"#{number} へ書いた回答 {value} が判定に届いていない（判定: {after.judgment.detail}）")
    if plan is None:
        return Answered(after.judgment, merge_approval.NOT_REQUIRED, posted.comment_id, merger, pull.base_ref)
    if after.judgment.trail is None or after.judgment.trail.comment_id != posted.comment_id:
        raise TrailError(f"#{number} にこの回答を問うた後に別の回答が記録された。present を打ち直して今の回答を確かめる")
    copied = _write_copy(hub, pull, value, posted.comment_id, plan._replace(seen=after.comments), resumed=False)
    return Answered(after.judgment, copied, posted.comment_id, merger, pull.base_ref)


def resume(hub: GitHub, number: int, origin: int, by: str, strategy: Strategy) -> Answered:
    """SSOT `origin` から写しだけを補う（`answer --resume`。SSOT は書かない。I3）。

    写しを作るのは、元の回答が今の HEAD への最新の提示への有効な最新の回答で、利用者の回答で、token の利用者が書き、
    編集されていないときだけ。その間に別の回答か提示があれば、どちらの証跡も書かずに `TrailError`。主体が `ndf ci merge` で
    なければ写しは要らない（`NOT_REQUIRED`）。投稿にまた失敗したら `CopyFailed`（`resumed` が真。打ち直しを返さない）。"""
    _refuse_writer(number, strategy)
    if by != USER_BY:
        raise TrailError(f"#{number} の写しを補うのは利用者（{USER_BY}）の回答だけ（渡された担い手: {by}）")
    pull = hub.pull(number)
    merger = route_decide.merger_of(strategy, pull.base_ref, pull.head_ref)
    found = hub.comments(number)
    got = judged(hub, pull, found=found)
    if merger != Merger.NDF_CI_MERGE:
        return Answered(got.judgment, merge_approval.NOT_REQUIRED, origin, merger, pull.base_ref)
    viewer = _viewer(hub, number)
    now = merge_approval.MergeTarget(hub.repo, number, pull.base_ref, pull.head_sha)
    state = merge_approval.origin_states(found, viewer, now, hub.trusts).get(origin)
    trail = next((t for i, c in enumerate(found) if c.comment_id == origin and (t := release_approval.trail_of(c, i))), None)
    if state is None or not state.effective or trail is None:
        raise TrailError(
            f"#{number} の元の回答（コメント {origin}）は、今の HEAD {pull.head_sha[:12]} への最新の提示への有効な最新の回答でない"
            "（その後に回答か提示があった）。present を打ち直して今の回答を確かめる"
        )
    copied = _write_copy(hub, pull, trail.answer, origin, _Copying(viewer, _reaches(hub, pull), found), resumed=True)
    return Answered(got.judgment, copied, origin, merger, pull.base_ref)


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
