"""land の本番の PR の確かめ（ruleset との比べ・版上げの衝突・早送りの trailer・確かめの結果の型）。

`Lander`（`land.py`）が呼ぶ純粋な判定と、確かめの結果を持つ型を分けて置く。振る舞いは `land.py` にあったときと同じ。
"""

from __future__ import annotations

from typing import NamedTuple, Optional

from ndf.adapters.github import Pull, text_of
from ndf.adapters.github_rules import BYPASS_ORDER, RuleFacts
from ndf.core import merge_method
from ndf.core.branch_strategy import TRAILER_HEAD, TRAILER_PR, TRAILER_TIP, Strategy
from ndf.domains.release import approval_decide, included_decide, route_decide, trail
from ndf.domains.release.acceptance_record_decide import Deferred
from ndf.domains.release.land_outcome import REAPPROVE, Landed

# 迂回して本番の PR を越えられる迂回の可否（ruleset の `current_user_can_bypass`。強さの並びの `pull_requests_only` 以上）
BYPASS_OK = BYPASS_ORDER[BYPASS_ORDER.index("pull_requests_only") :]


class Required(NamedTuple):
    """マージ先の必須のチェック。`names` は名前（重複なく整列）、`apps` は発行元のアプリ（ruleset の `integration_id`・
    従来の保護の `app_id`）を指定された名前ごとのアプリの ID（#3506）。"""

    names: list[str]
    apps: dict[str, frozenset[int]]


def ruleset_mismatch(strategy: Strategy, facts: RuleFacts) -> list[dict]:
    """セクションの値と本番ブランチの ruleset の食い違いを I10 の比べ方で並べる（10 系と同じ）。空なら一致。

    ruleset が無いときは `merge-queue` の設定だけを食い違いにする。`merge.admin: true` では承認の数を比べず、
    迂回の可否が `always`・`pull_requests_only` 以外なら食い違い。"""
    sec = strategy.section
    method = sec["merge"]["method"]
    out: list[dict] = []
    if not facts.present:
        if method == merge_method.QUEUE:
            out.append({"key": "merge.method", "declared": method, "ruleset": "ruleset が無い（merge queue が無い）"})
        return out
    if (method == merge_method.QUEUE) != facts.queue:
        out.append({"key": "merge.method", "declared": method, "ruleset": "merge queue あり" if facts.queue else "merge queue なし"})
    queue_commit = route_decide.queue_commit_mismatch(strategy, facts.queue_merge_method) if facts.queue else None
    if queue_commit is not None:
        out.append({"key": "merge.commit", "declared": sec["merge"]["commit"], "ruleset": f"merge queue のマージ方式 {queue_commit}"})
    if method == "strict" and not facts.up_to_date:
        out.append({"key": "merge.method", "declared": method, "ruleset": "最新のマージを求めない"})
    return out + _approval_mismatch(strategy, facts)


def _approval_mismatch(strategy: Strategy, facts: RuleFacts) -> list[dict]:
    """管理者の迂回と承認の数の食い違い。`merge.admin: true` なら迂回の可否だけを比べ、承認の数は比べない。"""
    sec = strategy.section
    via, admin = sec["approval"]["via"], sec["merge"]["admin"]
    if admin:
        return [] if facts.bypass in BYPASS_OK else [{"key": "merge.admin", "declared": True, "ruleset": f"迂回の可否 {facts.bypass}"}]
    if via == "gate" and facts.approvals > 0:
        return [{"key": "approval.via", "declared": via, "ruleset": f"承認の数 {facts.approvals}"}]
    if via == "review" and facts.approvals < 1:
        return [{"key": "approval.via", "declared": via, "ruleset": "承認の数 0"}]
    return []


def bump_of(cut: Optional[str], head: Optional[str], prod: Optional[str], *, optional: bool) -> Optional[bool]:
    """版上げの PR か。切った時点 `cut` と `head` の版数が違えば真・同じなら偽。

    `optional` は版数が任意の保存先か（`version_store.kind` が `plugin` か `none`。プラグインの定義の `version` は任意で、`none` は版数を持たない）。任意の保存先で
    切った時点・head・本番 `prod` のどれにも版数が無ければ偽（バージョンを上げようがない）。明示の保存先（`json` の path・pointer）で
    読めないのは設定の誤りで、片側を読めないときと同じく None（版上げとして衝突を確かめ、版数を読めずに止まる）。"""
    if cut and head:
        return cut != head
    if optional and cut is None and head is None and prod is None:
        return False
    return None


def may_bump(row: dict) -> bool:
    """版上げの PR でありうるか。`bump` が None（版数を比べられない）は版上げとみなす（衝突の検査から外さない）。"""
    return "bump" in row and row["bump"] is not False


def check_production_pr(strategy: Strategy, pr: dict, prod: dict, queue: list[dict]) -> Optional[str]:
    """本番の PR がマージの方式ごとの確かめを通るか（10 系と同じ）。通れば None、落ちれば理由の文。

    `pr` は `number`・`bump`（版上げの PR か。比べられなければ None）・`cut_version`（切った時点の本番の版数）・
    `contains_tip`（head が本番の HEAD を含むか）、`prod` は `tip`・`version`、`queue` はキューの PR（各 `number`・`bump`）と、
    承認したがまだキューへ入れていない版上げの PR（`approved_release` が真の行）。"""
    method = strategy.merge_method
    if method == "direct":
        return None
    if method == "strict":
        if not pr.get("contains_tip"):
            return f"head が本番ブランチの HEAD {str(prod['tip'])[:12]} を含まない。本番の PR を作り直し、{REAPPROVE}"
        return None
    if method == merge_method.QUEUE:
        held = _held_release(pr, queue)
        if held is not None:
            return held
    return _bump_conflict(pr, prod, queue)


def _held_release(pr: dict, queue: list[dict]) -> Optional[str]:
    """merge-queue で、承認したがまだキューへ入れていない版上げの PR があれば、スプリントの PR を止める理由の文。"""
    held = [q for q in queue if q.get("approved_release") and q.get("number") != pr.get("number")]
    if pr.get("bump") is not True and held:
        return f"版上げの PR #{held[0]['number']} を承認してからキューへ入れるまで、スプリントの PR はキューへ入れない。入った後に打ち直してください"
    return None


def _bump_conflict(pr: dict, prod: dict, queue: list[dict]) -> Optional[str]:
    """版上げの PR の版数の衝突（読めない・切った時点と違う・キューに別の版上げ）。無ければ None。"""
    if not may_bump(pr):
        return None
    if pr.get("cut_version") is None or prod.get("version") is None:
        return (
            f"版数を読めない（版上げの PR を切った時点 {pr.get('cut_version')}・本番ブランチ {prod.get('version')}）。版数の衝突を確かめられないため"
            f"キューへ入れない。設定の版数の保存先（release.version_store）とそのファイルを直してから打ち直してください"
        )
    if pr.get("cut_version") != prod.get("version"):
        return (
            f"本番ブランチの版数 {prod.get('version')} が、版上げの PR を切った時点の {pr.get('cut_version')} と違う。作り直し、{REAPPROVE}"
        )
    others = [q for q in queue if may_bump(q) and not q.get("approved_release") and q.get("number") != pr.get("number")]
    if others:
        return f"キューに別の版上げの PR（#{others[0]['number']}）がある。作り直し、{REAPPROVE}"
    return None


def fast_forward_message(pull: Pull, tip: str) -> str:
    """早送りで作るマージのコミットのメッセージ（題と trailer。`release-steps merge` と `ndf ci merge` が同じ形で書く）。"""
    subject = included_decide.LAND_SUBJECT.format(number=pull.number, branch=pull.head_ref)
    return f"{subject}\n\n{trailers(pull.number, pull.head_sha, tip)}\n"


def trailers(pr: int, head: str, tip: str) -> str:
    """早送りのマージのコミットの trailer（PR・承認済みのコミット・確かめた本番の HEAD）。"""
    return f"{TRAILER_PR}: {pr}\n{TRAILER_HEAD}: {head}\n{TRAILER_TIP}: {tip}"


class ProductionSnapshot(NamedTuple):
    """本番ブランチの HEAD `tip`・その時点の版数・同じ HEAD で求めた版数の候補 `rows`（空なら版数のファイルを読まない）。"""

    tip: str
    version: Optional[str]
    rows: list[tuple[str, str]]

    def facts(self) -> dict:
        """`check_production_pr` の `prod` の形（本番の HEAD と版数）。"""
        return {"tip": self.tip, "version": self.version}


class Gate(NamedTuple):
    """本番の PR の確かめの結果。`stop` が None なら進める。`bypass` は管理者の迂回で入れるか、`pr` は読んだ PR の事実。"""

    stop: Optional[Landed]
    bypass: bool = False
    rules: Optional[RuleFacts] = None
    pr: Optional[dict] = None


def head_moved(pull: Pull, now: Pull) -> Landed:
    """承認した PR `pull` の HEAD が、読み直した `now` で動いていたときの止まった結果。"""
    return Landed(False, "refused", f"#{pull.number} の HEAD が {pull.head_sha[:12]} から {now.head_sha[:12]} へ動いた。{REAPPROVE}")


def _trail_refusal(got: trail.Read, pull: Pull) -> Landed | None:
    """設定を固定しない従来の判定: 読み直した証跡の判定 `got` で、HEAD が動いたか承認されていなければ止まった結果。"""
    if got.pull.head_sha != pull.head_sha:
        return head_moved(pull, got.pull)
    if not got.judgment.approved:
        return Landed(False, "refused", f"#{pull.number} は承認されていない: {got.judgment.detail}。{REAPPROVE}")
    return None


def _counted(status: dict) -> bool:
    """CD の待ちがチェックに数える commit status か（承認の status は数えない）。"""
    return text_of(status.get("context")) != approval_decide.STATUS_CONTEXT


class Unrecorded(NamedTuple):
    """マージの直後のリリース記録の残り。`reason` は書けなかった理由（書けたか不要なら None）、`deferred` は対応の記録を後回しにしたユニット。"""

    reason: Optional[str]
    deferred: tuple[Deferred, ...] = ()
