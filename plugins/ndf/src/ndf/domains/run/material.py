"""承認の材料のうち、設計・変わる動作（仕様の変化の説明）・影響する範囲・確認結果・未確認のこと・元に戻す方法・変更の量を組む（#5996）。

どの項目も `state` を持ち、値がある（`known`）・無いと確かめた（`none`。何が無いかは `detail`）・取れなかった（`unavailable`。理由は
`reason`）を分ける。空の欄を「問題なし」と読ませないためである。文の材料は AI の回答の `approval_material`（`workflow/run/answer.schema.json`）から、
CI・レビュー・変更の量は GitHub・記録・git から読む。読めなくても承認は止めず、取れなかったと書く。
形は `contracts/schemas/approval-material.schema.json`。`ndf supervisor` のバージョンを出す質問（`release_ask`）の項目も同じ形で組む。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters import ci
from ndf.adapters.git import Git, GitError
from ndf.contracts import facts, pr_body
from ndf.domains.release import notes_decide
from ndf.domains.run import debt, flow, need_review, reviews
from ndf.domains.run.outside import ANSWER_SCHEMA

KNOWN, NONE, UNAVAILABLE = "known", "none", "unavailable"
NOT_TOLD = "AI の回答に無い"
# 影響する範囲で、変わるか・変わらないと確かめたかを必ず書く所（API・データ・設定）
AREAS = contracts.schema_enum(
    ANSWER_SCHEMA, "/properties/approval_material/properties/impact/properties/areas/items/properties/area"
)  # fmt: skip

Item = dict[str, Any]


class Told(NamedTuple):
    """AI の回答の `approval_material`。書かなかった（前の形の記録も）・分からないと返した項目は None。"""

    headline: Optional[str] = None
    behavior: Optional[Item] = None
    impact: Optional[Item] = None
    criteria: Optional[list[Item]] = None
    unverified: Optional[list[Item]] = None
    rollback: Optional[Item] = None
    migration: Optional[list[Item]] = None


class ToldRelease(NamedTuple):
    """判断の AI の回答の `release_material`。None の意味は `Told` と同じ。"""

    user_impact: Optional[Item] = None
    level_reason: Optional[str] = None
    rollback: Optional[Item] = None


def known_item(**values: Any) -> Item:
    return {"state": KNOWN, **values}


def none_item(detail: str) -> Item:
    return {"state": NONE, "detail": detail}


def unavailable_item(reason: str) -> Item:
    return {"state": UNAVAILABLE, "reason": reason}


def _told(given: Optional[Item]) -> Told:
    return Told() if given is None else Told(**given)


def _told_item(found: Optional[Item]) -> Item:
    return unavailable_item(NOT_TOLD) if found is None else known_item(**found)


def headline(data: Mapping[str, Any]) -> Optional[str]:
    """AI が書いた、何を決めるかの 1 文。書かなかったら None。"""
    return _told(data.get("approval_material")).headline


def _impact(found: Optional[Item]) -> Item:
    if found is None:
        return unavailable_item(NOT_TOLD)
    areas = {area: {"result": "unchecked", "detail": NOT_TOLD} for area in AREAS}
    areas.update({a["area"]: {"result": a["result"], "detail": a["detail"]} for a in found["areas"]})
    return known_item(changed=found["changed"], **areas)


def _criteria(found: Optional[list[Item]]) -> Item:
    if found is None:
        return unavailable_item(NOT_TOLD)
    return known_item(items=found) if found else none_item("Issue に受け入れ条件が無い")


def _unverified(found: Optional[list[Item]], risks: Sequence[str]) -> Item:
    """AI が書いた未確認のことへ、NDF が見つけた未検証の危険 `risks` を足す。AI が書いていなければ、危険だけを添えて取れなかったとする。"""
    seen = [{"what": r, "impact": "取れなかった（NDF が見つけたもので、影響は調べていない）"} for r in risks]
    if found is None:
        return {**unavailable_item(NOT_TOLD), **({"items": seen} if seen else {})}
    items = [*found, *seen]
    return known_item(items=items) if items else none_item("確かめていないことは無い")


def _must(job: flow.Job, run: str) -> list[str]:
    """通しているモードのレビューの工程 `run` が、直す工程へ渡す重要度。"""
    mode = job.data.get("mode")
    steps = flow.load(mode)["steps"] if mode is not None else []
    return next((list(s["must"]) for s in steps if s["run"] == run), [])


def _review_item(found: Optional[reviews.Reviewed], must: Sequence[str], absent: str, why: Optional[str]) -> Item:
    """レビューの回数と指摘。`why` は見分けてレビューした理由で、見分けないモードなら None。`handed_to_fix` は、直す工程へ渡した指摘か（直した回までの、重要度が `must` のもの）。"""
    if found is None:
        return none_item(absent)
    rows = [{**f, "handed_to_fix": f["round"] in found.fixed and f["severity"] in must} for f in found.findings]
    return known_item(rounds=found.rounds, fixes=len(found.fixed), findings=rows, **({} if why is None else {"why": why}))


def _ci(job: flow.Job, head: str) -> Item:
    """承認を求めた時点の、先頭 `head` の CI の結果。"""
    try:
        checks = job.outside.ci_checks(head)
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、取れなかったと書いて承認を求める
        return unavailable_item(f"{type(exc).__name__}: {exc}")
    if not checks:
        return unavailable_item(f"{head[:12]} の CI のチェックがまだ無い")
    failed = [c.name for c in checks if c.failed]
    running = [c.name for c in checks if c.state != ci.State.DONE]
    result = "failed" if failed else "running" if running else "passed"
    return known_item(result=result, head=head, passed=len(checks) - len(failed) - len(running), failed=failed, running=running)


def _change_size(job: flow.Job, head: Optional[str] = None) -> Item:
    """開発のブランチから分かれた所から `head` まで（省けば、追跡しているファイルの今の中身まで）の変更の量。"""
    try:
        git = Git(job.tree)
        since = git.merge_base(f"{job.data['remote']}/{job.data['base']}", "HEAD")
        rows = debt.numstat(git, since, *([] if head is None else [head]))
    except GitError as exc:
        return unavailable_item(f"差分を測れない: {exc}")
    return known_item(files=len(rows), additions=sum(plus for plus, _ in rows), deletions=sum(minus for _, minus in rows))


def _test_commit(job: flow.Job) -> Item:
    """受け入れ条件のテストを、実装より前に入れたコミット。"""
    found = job.data.get("test_commit")
    if found is None:
        return none_item(f"テストを先にコミットする工程を通っていない（モード {job.data.get('mode')}）")
    return unavailable_item(found["reason"]) if "reason" in found else known_item(**found)


def _design(job: flow.Job) -> Item:
    """実装の後に書いた設計の要約（決めたこと・捨てた案・前提）と、書き直した文書。"""
    found = job.data.get("design_note")
    return none_item(f"設計を書く工程を通っていない（モード {job.data.get('mode')}）") if found is None else known_item(**found)


def answered_criteria(data: Mapping[str, Any]) -> list[Item]:
    """記録 `data` の承認の材料の、受け入れ条件ごとの可否（`criterion`・`met`・`test`）。書かなかったら空（#6457）。"""
    return criteria_in(data.get("approval_material"))


def criteria_in(told: Optional[Mapping[str, Any]]) -> list[Item]:
    """AI が書いた承認の材料 `told` の、受け入れ条件ごとの可否。書かなかったら空。"""
    found = _told(told).criteria
    return [] if found is None else found


def behavior_change(data: Mapping[str, Any]) -> Item:
    """変更前と変更後の動作。`data` は `ndf run` の記録。"""
    return _told_item(_told(data.get("approval_material")).behavior)


def checked_items(data: Mapping[str, Any], risks: Sequence[str]) -> tuple[Item, Item]:
    """受け入れ条件ごとの可否と、確かめていないこと。`risks` は NDF が見つけた未検証の危険。"""
    told = _told(data.get("approval_material"))
    return _criteria(told.criteria), _unverified(told.unverified, risks)


def merge_items(job: flow.Job, head: str, risks: Sequence[str]) -> dict[str, Item]:
    """本番へのマージの承認の材料。`risks` は NDF が見つけた未検証の危険。"""
    told = _told(job.data.get("approval_material"))
    skipped = need_review.why_not(job.data)
    absent = f"差分のレビューをしていない（モード {job.data.get('mode')}{'' if skipped is None else f'。{skipped}'}）"
    review = _review_item(reviews.code_reviewed(job.data), _must(job, "review"), absent, need_review.why(job.data))
    criteria, unverified = checked_items(job.data, risks)
    return dict(
        design=_design(job),
        behavior_change=behavior_change(job.data),
        impact=_impact(told.impact),
        verification=dict(criteria=criteria, ci=_ci(job, head), review=review, test_commit=_test_commit(job)),
        unverified=unverified,
        rollback=_told_item(told.rollback),
        change_size=_change_size(job, head),
    )


def migration_note(data: Mapping[str, Any]) -> str:
    """PR の本文の「移行の手順」の章。リリースノートと版上げの承認の「移行が要る」がここから組まれる。手での移行が不要なら空（#8168）。

    章は次の見出しまで続くので、後ろの説明が手順に混ざらないよう、見出しで閉じる。"""
    rows = _told(data.get("approval_material")).migration
    if not rows:
        return ""
    lines = [" ".join(f"- だれが: {r['who']} / 何を: {r['what']} / どのコマンドで: {r['command']}".split()) for r in rows]
    return f"{facts.value(pr_body.PR_BODY, notes_decide.MIGRATION, 'text')}\n\n{chr(10).join(lines)}\n\n## 変更の説明\n\n"


def pr_note(data: Mapping[str, Any]) -> str:
    """PR の本文に載せる仕様の変化の説明（変わる前と後）と、設計を書いた回の判断（なぜ）。承認する人が既存の仕組みの上で読む（#6035）。

    AI が説明を書かなかったときも、変化が無いと読ませないように、取れなかったと書く。"""
    told = _told(data.get("approval_material")).behavior
    found = f"- 変わる前: {told['before']}\n- 変わった後: {told['after']}" if told else f"取れなかった（{NOT_TOLD}）"
    design = data.get("design_note")
    why = f"\n\n判断（なぜ・決めたこと・捨てた案・前提）:\n\n{design['summary']}" if design else ""
    return f"仕様の変化の説明:\n\n{found}{why}\n\n"


def _included_pulls(ask: Mapping[str, Any]) -> Item:
    if ask.get("since") is None:
        return unavailable_item("前のバージョンからの変更を測れない")
    return known_item(items=ask["pulls"]) if ask["pulls"] else none_item("前のバージョンの後に入った PR は無い")


def told_release_items(given: Optional[Mapping[str, Any]]) -> dict[str, Item]:
    """判断の AI の回答の `release_material` の項目: 利用者への影響・バージョン種別の理由・元に戻す方法。版上げの承認にも載せる（#7138）。"""
    told = ToldRelease() if given is None else ToldRelease(**given)
    return dict(
        user_impact=_told_item(told.user_impact),
        level_reason=unavailable_item(NOT_TOLD) if told.level_reason is None else known_item(text=told.level_reason),
        rollback=_told_item(told.rollback),
    )


def release_items(ask: Mapping[str, Any]) -> dict[str, Item]:
    """バージョンを出す質問 `ask`（計画の `release_ask`）の材料。前の形の計画の質問は `release_material` を持たない。"""
    return {**told_release_items(ask.get("release_material")), "included_pulls": _included_pulls(ask)}
