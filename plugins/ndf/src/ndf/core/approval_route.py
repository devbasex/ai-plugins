"""承認の道筋: 設定から、承認が必要か・どこで受けるか・だれがマージするか・理由になった設定を返す（#7649）。

止める側（`run.gate`・`run.release`）と案内する側（承認の材料の `route`）が同じ関数を呼ぶので、案内が実際の動きとずれない。
「ほかの値にすると何が変わるか」も、値を 1 つ替え、スキーマの検査を通した設定で同じ関数を呼んで求める。
項目と値の説明は設定のスキーマ（注釈 `x-ndf` の `choices`）から読む。リポジトリのファイルも通信も使わない。
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterator, Mapping
from typing import Any, NamedTuple, Optional

from ndf.contracts import settings_renames
from ndf.core import branch_strategy, settings
from ndf.core.branch_strategy import Strategy

# 承認の材料と、`ndf run` の結果の行の項目
KEY = "route"
# 待つもの: NDF の承認ゲート・GitHub の PR の承認・人のマージ（承認を兼ねる）。待たなければ None
GATE, REVIEW, MERGE = "gate", "review", "merge"
# 停止理由の種類: 設定・Issue の指定・人の求め・GitHub の必須のレビュー
SETTING, ISSUE, PERSON, GITHUB = "setting", "issue", "person", "github"
# 承認の明示の設定が無ければ人の承認を置かないフェーズ（初期開発）
INITIAL = "initial"
# `route` の文（理由と、替えた後の動き）の合計の字数の上限と、そのうち人が書いた出どころの文に使う上限
LIMIT, SOURCE_LIMIT = 600, 120
PHASE = "project.phase"
STRATEGY = "project.branch_strategy"
VIA, TARGET, ACTOR = f"{STRATEGY}.approval.via", f"{STRATEGY}.approval.target", f"{STRATEGY}.merge.actor"
ENV_APPROVAL = f"{STRATEGY}.{branch_strategy.ENVIRONMENTS}[].approval"
VERIFY_ACTOR = f"{STRATEGY}.branches.verify[].merge_actor"
_SAYS = {
    None: "承認を待たずに NDF がマージする",
    GATE: "NDF の承認ゲートで承認を待つ",
    REVIEW: "GitHub の PR の承認を待つ",
    MERGE: "人のマージを待つ",
}
_UNMOVED = "phase か branch_strategy を変えても待ちは無くならない"


class Cause(NamedTuple):
    """理由になった設定のキー・今の値・理由の文。"""

    key: str
    value: Any
    text: str


# 設定（`.ndf/project.json` の中身）から、止まった所の待ちを求める関数
Wait = Callable[[Mapping[str, Any]], Optional[str]]


# --- 判定（止める側も使う） ---


def guarded(phase: Optional[str]) -> bool:
    """フェーズ `phase` が初期開発でなければ真。無い（None）リポジトリは、運用中の書き忘れを初期開発と取り違えないよう、運用中と同じに扱う（#6012）。"""
    return phase != INITIAL


def explicit_approval(project: Mapping[str, Any]) -> Optional[bool]:
    """本番ブランチへのマージに人の承認が必要かの明示の設定（`Strategy.production_approval`）。無ければ None。ブランチ戦略の設定が壊れていれば `StrategyError`。"""
    strategy = _declared_strategy(project)
    return None if strategy is None else strategy.production_approval()


def production_guarded(project: Mapping[str, Any]) -> bool:
    """宛て先のブランチの `.ndf/project.json` の中身 `project` で、本番ブランチへのマージの前に人の承認が必要か。

    明示の設定を先に見て、無いときだけフェーズで決める（#6065）。"""
    explicit = explicit_approval(project)
    return guarded(branch_strategy.project_phase(project)) if explicit is None else explicit


def human_merges(strategy: Optional[Strategy], into: Optional[str] = None) -> bool:
    """PR を人がマージする設定か。設定が無ければ偽。`into` は検証ブランチへの PR のマージ先で、その検証ブランチの `merge_actor` を先に見る（#7046）。"""
    if strategy is None:
        return False
    return (strategy.merge_actor if into is None else strategy.merge_actor_into(into)) == "human"


def approves_at_bump(strategy: Optional[Strategy]) -> bool:
    """本番へ入れる承認を版上げの PR で取る設定（`approval.target` が `release_pr`）か。設定が無ければ偽（Issue の PR で取る）。"""
    return strategy is not None and strategy.approval_target != branch_strategy.PRODUCTION_PR


def received_at(strategy: Optional[Strategy]) -> str:
    """承認を受ける所（`approval.via`）。設定が無ければ NDF の承認ゲート。"""
    return GATE if strategy is None else strategy.approval_via


def issue_wait(project: Mapping[str, Any], base: Optional[str] = None, explicit: bool = False) -> Optional[str]:
    """宛て先 `base`（省けば設定のベースブランチ）への Issue の PR が、マージの前に待つもの（Issue ごとの指定は見ない）。

    `explicit` が真（初期開発のモード）なら、フェーズを見ず、承認の明示の設定があるときだけ承認を待つ。"""
    needed = bool(explicit_approval(project)) if explicit else production_guarded(project)
    strategy = _declared_strategy(project)
    if human_merges(strategy):
        return MERGE
    into_production = strategy is None or (base or strategy.base) == strategy.production
    if not needed or not into_production or approves_at_bump(strategy):
        return None
    return received_at(strategy)


def bump_wait(strategy: Strategy, needed: Callable[[], bool]) -> Optional[str]:
    """版上げの PR が、マージの前に待つもの。`needed` は承認が必要か（人がマージする設定では、マージが承認を兼ねるので読まない）。"""
    if human_merges(strategy):
        return MERGE
    return received_at(strategy) if needed() else None


def _declared_strategy(project: Mapping[str, Any]) -> Optional[Strategy]:
    return branch_strategy.of_project(project) if branch_strategy.SECTION in project else None


# --- 案内（停止理由と、値を替えたときの違い） ---


def issue_route(project: Mapping[str, Any], base: str, explicit: bool = False) -> dict[str, Any]:
    """宛て先 `base` への Issue の PR が、設定のために止まったときの道筋。"""
    return _by_setting(project, lambda given: issue_wait(given, base, explicit))


def release_route(project: Mapping[str, Any]) -> dict[str, Any]:
    """版上げの PR（作らない形では、タグを作るコミット）が、設定のために止まったときの道筋。"""
    return _by_setting(project, _bump_wait_of)


def verify_route(project: Mapping[str, Any], into: str) -> dict[str, Any]:
    """検証ブランチ `into` への PR が、人のマージを待つときの道筋。"""
    return _by_setting(project, lambda given: MERGE if human_merges(_declared_strategy(given), into) else None, into)


def asked_route(source: str) -> dict[str, Any]:
    """Issue の指定（出どころ `source`。ラベルか本文の文）で止まったときの道筋。"""
    return _unmoved_route(GATE, ISSUE, f"{_clipped(source)}で承認を待つ。この Issue の指定なので、{_UNMOVED}")


def person_route(waits_for: str, who: str) -> dict[str, Any]:
    """人の求め（`who`）で版上げが止まったときの道筋。"""
    return _unmoved_route(waits_for, PERSON, f"{who}ので承認を待つ。設定で決まった待ちではないので、{_UNMOVED}")


def always_route(key: str, value: Any, text: str) -> dict[str, Any]:
    """ほかの設定に替えても待ちが残る設定 `key` のために止まったときの道筋。"""
    return {**_unmoved_route(GATE, SETTING, f"{text}。{_UNMOVED}"), "cause": {"kind": SETTING, "key": key, "value": value, "text": text}}


def github_route() -> dict[str, Any]:
    """GitHub が、必須のレビューの不足でマージを断ったときの道筋。"""
    return _unmoved_route(REVIEW, GITHUB, f"GitHub の必須のレビューが足りない。{_UNMOVED}。変えるのは GitHub の ruleset である")


def named_route(approval: str) -> dict[str, Any]:
    """Issue が求める、作る前の承認 `approval`（要求の承認・設計の承認）を待つときの道筋。"""
    return _unmoved_route(GATE, ISSUE, f"{approval}を待つ。この Issue の指定なので、{_UNMOVED}")


def requirement_route(phase: Optional[str], avoidable: bool) -> dict[str, Any]:
    """AI が Issue の種類で求めた、要求の承認を待つときの道筋。`avoidable` は、初期開発なら求めない設定（`features.design_first` が On）か。"""
    text = "Issue の種類から、作る前の要求の承認が必要と判断した"
    if not avoidable or not guarded(phase):
        return _unmoved_route(GATE, ISSUE, f"{text}。{_UNMOVED}")
    then = f"{_meaning(PHASE, INITIAL)}。この種類の Issue に、作る前の要求の承認を求めない"
    found = _unmoved_route(GATE, ISSUE, f"{text}。{_phase_said(phase)}求める")
    return {**found, "changes": [{"key": PHASE, "value": INITIAL, "then": then, "loosens": True}]}


def _unmoved_route(waits_for: str, kind: str, text: str) -> dict[str, Any]:
    """設定のほかの理由の道筋。設定の Skill はまだ無いので、`skill` は null にする。"""
    return {"waits_for": waits_for, "cause": {"kind": kind, "key": None, "value": None, "text": text}, "changes": [], "skill": None}


def _by_setting(project: Mapping[str, Any], wait: Wait, into: Optional[str] = None) -> dict[str, Any]:
    """止まった所の待ちを求める `wait` で、理由の設定と、値を 1 つ替えたときの違いを持つ道筋。文の合計が `LIMIT` 字を超える分の違いは落とす。
    マージ先のブランチの設定に、消した項目がまだ残っていても読む（`branch_strategy.load_at_ref` と同じ）。"""
    project = settings_renames.without_dropped("project", dict(project))
    now = wait(project)
    if now is None:
        raise ValueError("承認もマージも待たない設定に、停止理由は無い")
    cause = _cause(project, now, into)
    found: dict[str, Any] = {**_unmoved_route(now, SETTING, ""), "cause": {"kind": SETTING, **cause._asdict()}}
    left = LIMIT - len(cause.text)
    for change in _changes(project, now, wait):
        left -= len(change["then"])
        if left < 0:
            break
        found["changes"].append(change)
    return found


def _cause(project: Mapping[str, Any], waits_for: str, into: Optional[str]) -> Cause:
    """理由の設定。人のマージ → 本番の環境の `approval` → ブランチが別 → フェーズ、の順で最初に当たったもの。"""
    strategy = _declared_strategy(project)
    if strategy is not None and waits_for == MERGE:
        by_branch = into is not None and any(v["branch"] == into and "merge_actor" in v for v in strategy.verify_branches)
        key = VERIFY_ACTOR.replace("[]", f"[{into}]") if by_branch else ACTOR
        actor = strategy.merge_actor if into is None else strategy.merge_actor_into(into)
        return Cause(key, actor, _meaning(ACTOR, actor))
    if strategy is not None:
        apart = strategy.base != strategy.production
        named = f"開発のブランチ {strategy.base} と本番のブランチ {strategy.production} が別なので、どの phase でも本番へ出す前に承認を待つ"
        for _, env in strategy.environments_of(strategy.production):
            if env.get("approval") is True:
                more = f"。{named}" if apart else ""
                return Cause(_env_key(env), True, f"{_meaning(ENV_APPROVAL, True)}（phase より優先する）{more}")
        if apart:
            return Cause(f"{STRATEGY}.branches", {"production": strategy.production, "base": strategy.base}, named)
    phase = branch_strategy.project_phase(project)
    return Cause(PHASE, phase, f"{_phase_said(phase)}承認を待つ")


def _phase_said(phase: Optional[str]) -> str:
    """フェーズが理由だと言う文の頭。"""
    return "phase が無いので、運用中と同じ扱いで" if phase is None else f"phase が {phase}（{_meaning(PHASE, phase)}）なので"


def _clipped(source: str) -> str:
    """人が書いた長い文を、`route` の字数に収まる長さで切る。"""
    return source if len(source) <= SOURCE_LIMIT else f"{source[: SOURCE_LIMIT - 1]}…"


def _env_key(env: Mapping[str, Any]) -> str:
    return ENV_APPROVAL.replace("[]", f"[{env['name']}]")


def _meaning(key: str, value: Any) -> str:
    """設定のスキーマにある、キー `key` の値 `value` の意味。"""
    return settings.choices_of(key)[settings.choice_name(value)]


class _Edit(NamedTuple):
    """1 つの値の替え方。`key` は人へ見せるキー、`described` は値の意味を引くキー、`project` は替えた後の設定。"""

    key: str
    described: str
    value: Any
    project: dict[str, Any]


def _edits(project: Mapping[str, Any]) -> Iterator[_Edit]:
    """値を 1 つだけ替えた設定。スキーマに書けない組は出さない。"""
    for phase in settings.choices_of(PHASE):
        yield _Edit(PHASE, PHASE, phase, {**project, "phase": phase})
    strategy = _declared_strategy(project)
    if strategy is None:
        return
    at: list[tuple[str, str, tuple[Any, ...], tuple[str | int, ...]]] = [
        (_env_key(env), ENV_APPROVAL, (True, False), (branch_strategy.ENVIRONMENTS, i, "approval"))
        for i, env in strategy.environments_of(strategy.production)
    ]
    at += [(key, key, tuple(settings.choices_of(key)), tuple(key.split(".")[2:])) for key in (VIA, TARGET, ACTOR)]
    at += [
        (
            VERIFY_ACTOR.replace("[]", f"[{row['branch']}]"),
            ACTOR,
            tuple(settings.choices_of(ACTOR)),
            ("branches", "verify", i, "merge_actor"),
        )
        for i, row in enumerate(strategy.verify_branches)
        if "merge_actor" in row
    ]
    for key, described, values, path in at:
        for value in values:
            section = copy.deepcopy(strategy.section)
            holder: Any = section
            for name in path[:-1]:
                holder = holder[name]
            holder[path[-1]] = value
            if not branch_strategy.validate(section):
                yield _Edit(key, described, value, {**project, branch_strategy.SECTION: section})


def _changes(project: Mapping[str, Any], now: str, wait: Wait) -> Iterator[dict[str, Any]]:
    """値を 1 つ替えると、止まった所の待ちの有無か受ける所が変わるもの。"""
    before = _waits_of(project)
    for edit in _edits(project):
        moved = wait(edit.project)
        if moved == now:
            continue
        after = _waits_of(edit.project)
        loosens = moved is None or any(was is not None and to is None for was, to in zip(before, after))
        kept = "。承認の回数は変わらない" if moved is not None and [w is None for w in before] == [w is None for w in after] else ""
        then = f"{_meaning(edit.described, edit.value)}。{_effect(edit, moved, after)}{kept}"
        yield {"key": edit.key, "value": edit.value, "then": then, "loosens": loosens}


def _bump_wait_of(project: Mapping[str, Any]) -> Optional[str]:
    strategy = _declared_strategy(project)
    return None if strategy is None else bump_wait(strategy, lambda: production_guarded(project))


def _waits_of(project: Mapping[str, Any]) -> tuple[Optional[str], ...]:
    """ベースブランチへの Issue の PR の待ちと、版上げを持つ設定なら版上げの PR の待ち。"""
    strategy = _declared_strategy(project)
    released = strategy is not None and branch_strategy.route_of(strategy).release_pr
    return (issue_wait(project), _bump_wait_of(project)) if released else (issue_wait(project),)


def _effect(edit: _Edit, moved: Optional[str], after: tuple[Optional[str], ...]) -> str:
    """値を替えた後の動きの文。"""
    if edit.described != edit.key and edit.described == ACTOR:
        return f"この検証ブランチへの PR は、{_SAYS[moved]}"
    if len(after) == 1:
        return f"Issue の PR は、{_SAYS[after[0]]}"
    if after[0] == after[1]:
        return f"Issue の PR も版上げの PR も、{_SAYS[after[0]]}"
    return f"Issue の PR は、{_SAYS[after[0]]}。版上げの PR は、{_SAYS[after[1]]}"
