"""設定（`.ndf/project.json` の `branch_strategy` と `ci.required_checks`）から、NDF が前提にする GitHub の ruleset を組み、
今の ruleset との差を計画にする（#6150）。GitHub へはつながない。読み書きは `protect_cli` が行う。

| ruleset の名前 | 対象 | 規則 | 迂回 |
| --- | --- | --- | --- |
| `protect <本番>` | 本番ブランチ | 削除と強制 push の禁止・PR 必須・必須のチェック・merge queue か最新の要求（`merge.method`） | 管理者の PR の形だけ（`merge.admin` なら常に） |
| `protect release tags` | `release.tag` の形のタグ | 更新と削除の禁止（作るのは CD） | 無し |
| `protect docs` | `docs` ブランチ（`.github/workflows/docs-branch.yml` があるとき） | 作成・更新・削除・強制 push の禁止 | デプロイキー |

既にある ruleset は名前で見分け、足りない規則・条件・迂回と、設定と食い違う値だけを直す。人が足した規則・迂回・ruleset は消さない。
`docs` の ruleset の前に、書き込み権限のデプロイキーを作り、秘密キーを Actions の secret へ置く手順を挟む（CI がそのキーで push する）。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Mapping, Optional

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from ndf.adapters.git import TAGS
from ndf.adapters.git_parse import HEADS
from ndf.adapters.github_rules import PARAMETERS, PULL_REQUEST_RULE, QUEUE_METHOD, QUEUE_RULE, REQUIRED_RULE, REVIEW_COUNT
from ndf.core import canonical_digest
from ndf.core import merge_method as mm
from ndf.core.branch_strategy import PLUGIN_SLOT, VERSION_SLOT, Strategy
from ndf.domains.project.items import obj, seq
from ndf.testing.means import REQUIRED_CHECKS_KEYS
from ndf.values import WORKFLOWS_DIR

TAG_RULESET = "protect release tags"
DOCS_RULESET = "protect docs"
DOCS_REF = HEADS + "docs"
DOCS_WORKFLOW = f"{WORKFLOWS_DIR}/docs-branch.yml"
# docs-branch.yml が push に使う秘密キーの secret の名前と、デプロイキーの題（同じ題のキーを作り直しの対象にする）
DOCS_SECRET = "DOCS_DEPLOY_KEY"
DOCS_KEY_TITLE = "ndf docs branch"
# リポジトリの役割 admin の actor_id（GitHub の固定の値）
ADMIN_ROLE_ID = 5
ACTIVE = "active"
# merge queue を作るときの調整の値（設定で決めない。既にあれば人の値を残す）
QUEUE_DEFAULTS = {
    "grouping_strategy": "ALLGREEN",
    "max_entries_to_build": 5,
    "min_entries_to_merge": 1,
    "max_entries_to_merge": 5,
    "min_entries_to_merge_wait_minutes": 0,
    "check_response_timeout_minutes": 60,
}
# PR の規則を作るときの、設定で決めない値
PULL_REQUEST_DEFAULTS = {
    "dismiss_stale_reviews_on_push": False,
    "require_code_owner_review": False,
    "require_last_push_approval": False,
    "required_review_thread_resolution": False,
}


class Fit(StrEnum):
    """設定から決める値の比べ方。"""

    EQUAL = "equal"  # 同じ値へ直す
    INCLUDE = "include"  # 足りない要素を足す
    AT_LEAST = "at_least"  # 下回れば直す


class Act(StrEnum):
    """計画の 1 手の種類（結果の items の kind）。"""

    CREATE = "create"
    UPDATE = "update"
    NO_CHANGE = "no_change"
    DEPLOY_KEY = "deploy_key"
    REFUSED = "refused"


# GitHub を変えない手
IDLE = (Act.NO_CHANGE, Act.REFUSED)


@dataclass(frozen=True)
class Want:
    """設定から組んだ ruleset。`fits` は規則の種類 → 設定から決めるパラメータ → 比べ方。"""

    name: str
    target: str
    include: tuple[str, ...]
    rules: tuple[dict, ...]
    bypass: tuple[dict, ...] = ()
    fits: Mapping[str, Mapping[str, Fit]] = field(default_factory=dict)

    def body(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "target": self.target,
            "enforcement": ACTIVE,
            "conditions": {"ref_name": {"include": list(self.include), "exclude": []}},
            "rules": copy.deepcopy(list(self.rules)),
            "bypass_actors": copy.deepcopy(list(self.bypass)),
        }


@dataclass(frozen=True)
class Step:
    """計画の 1 手。`body` は送る中身、`ruleset_id` は直す ruleset。"""

    kind: Act
    name: str
    changes: tuple[str, ...] = ()
    body: Optional[dict] = None
    ruleset_id: Optional[int] = None


@dataclass(frozen=True)
class DocsState:
    """docs ブランチの保護の前提。`workflow` は docs-branch.yml の本文（無ければ None）。`key_ids` は同じ題のデプロイキーの id。"""

    workflow: Optional[str]
    key_ids: tuple[int, ...] = ()
    key_writable: bool = False
    secret: bool = False


# ── 設定 → 欲しい ruleset ──


def production_ruleset(strategy: Strategy, checks: list[str]) -> Want:
    """本番ブランチの ruleset。承認の数は承認の手段（gate は 0・review は 1 以上）、マージの方式は `merge.commit` で決める。"""
    review = strategy.approval_via == "review"
    commit = strategy.merge_commit
    pull = {REVIEW_COUNT: 1 if review else 0, **PULL_REQUEST_DEFAULTS, "allowed_merge_methods": [commit]}
    rules: list[dict] = [{"type": "deletion"}, {"type": "non_fast_forward"}, {"type": PULL_REQUEST_RULE, PARAMETERS: pull}]
    fits: dict[str, dict[str, Fit]] = {
        PULL_REQUEST_RULE: {REVIEW_COUNT: Fit.AT_LEAST if review else Fit.EQUAL, "allowed_merge_methods": Fit.INCLUDE}
    }
    if checks:
        params = {
            "strict_required_status_checks_policy": strategy.merge_method == mm.STRICT,
            REQUIRED_RULE: [{"context": c} for c in checks],
        }
        rules.append({"type": REQUIRED_RULE, PARAMETERS: params})
        fits[REQUIRED_RULE] = {REQUIRED_RULE: Fit.INCLUDE, "strict_required_status_checks_policy": Fit.EQUAL}
    if strategy.merge_method == mm.QUEUE:
        rules.append({"type": QUEUE_RULE, PARAMETERS: {QUEUE_METHOD: commit.upper(), **QUEUE_DEFAULTS}})
        fits[QUEUE_RULE] = {QUEUE_METHOD: Fit.EQUAL}
    # 迂回の形（bypass_mode）の PR だけは、規則の種類と同じ語
    mode = "always" if strategy.merge_admin is True else PULL_REQUEST_RULE
    admin = {"actor_id": ADMIN_ROLE_ID, "actor_type": "RepositoryRole", "bypass_mode": mode}
    return Want(f"protect {strategy.production}", "branch", (HEADS + strategy.production,), tuple(rules), (admin,), fits)


def tag_pattern(strategy: Strategy) -> Optional[str]:
    """`release.tag` の書式 → タグの ref の形（`{version}` と、ユニットの名前の無い `{plugin}` は `*`）。タグを作らなければ None。"""
    tag = obj(strategy.section.get("release")).get("tag")
    if not isinstance(tag, str):
        return None
    shape = tag.replace(VERSION_SLOT, "*").replace(PLUGIN_SLOT, strategy.release_plugin or "*")
    while "**" in shape:
        shape = shape.replace("**", "*")
    return TAGS + shape


def docs_ruleset() -> Want:
    rules = ({"type": "creation"}, {"type": "update"}, {"type": "deletion"}, {"type": "non_fast_forward"})
    bypass = ({"actor_id": None, "actor_type": "DeployKey", "bypass_mode": "always"},)
    return Want(DOCS_RULESET, "branch", (DOCS_REF,), rules, bypass)


# ── 必須のチェック ──


def _on_pull_request(on: Any) -> bool:
    if isinstance(on, (str, list)):
        return PULL_REQUEST_RULE in ([on] if isinstance(on, str) else on)
    return isinstance(on, dict) and PULL_REQUEST_RULE in on


def _workflow_doc(yaml: YAML, text: str) -> dict:
    try:
        return obj(yaml.load(text))
    except YAMLError:  # 読めない workflow はチェックの候補にしない（空として扱う）
        return {}


def workflow_checks(texts: Mapping[str, str]) -> list[str]:
    """PR で動く workflow のジョブのチェックの名前（`name` か ID）。マトリクスと式を含む名前は名前を決められないので除く。"""
    yaml = YAML(typ="safe")
    names: set[str] = set()
    for text in texts.values():
        doc = _workflow_doc(yaml, text)
        # YAML 1.1 の読み手は `on` を真偽値の True として読む
        if not _on_pull_request(doc["on"] if "on" in doc else doc.get(True)):
            continue
        for job_id, job in obj(doc.get("jobs")).items():
            job = obj(job)
            name = str(job["name"] if "name" in job else job_id)
            if "matrix" not in obj(job.get("strategy")) and "${{" not in name:
                names.add(name)
    return sorted(names)


def required_checks(project: Mapping[str, Any], workflows: Mapping[str, str]) -> list[str]:
    """必須のチェック。設定（`ci.required_checks`）を先に使い、無ければ PR で動く workflow のジョブから決める。"""
    section, key = REQUIRED_CHECKS_KEYS
    declared = [str(c) for c in seq(obj(project.get(section)).get(key))]
    return declared if declared else workflow_checks(workflows)


def wanted(strategy: Strategy, project: Mapping[str, Any], workflows: Mapping[str, str], docs: bool) -> list[Want]:
    """設定から組んだ ruleset の並び（本番・タグ・docs）。"""
    out = [production_ruleset(strategy, required_checks(project, workflows))]
    pattern = tag_pattern(strategy)
    if pattern is not None:
        out.append(Want(TAG_RULESET, "tag", (pattern,), ({"type": "update"}, {"type": "deletion"})))
    if docs:
        out.append(docs_ruleset())
    return out


# ── 今の ruleset との差 ──


def _entry_of(item: Any) -> Any:
    return item.get("context") if isinstance(item, dict) else item


def _fitted(fit: Fit, have: Any, want: Any) -> Any:
    if fit is Fit.INCLUDE:
        got = list(seq(have))
        seen = {_entry_of(i) for i in got}
        return got + [i for i in seq(want) if _entry_of(i) not in seen]
    if fit is Fit.AT_LEAST:
        return have if isinstance(have, int) and not isinstance(have, bool) and have >= want else want
    return want


def _fix_rule(rules: list, rule: dict, fits: Mapping[str, Fit], changes: list[str]) -> None:
    kind = rule["type"]
    got = next((r for r in rules if isinstance(r, dict) and r.get("type") == kind), None)
    if got is None:
        rules.append(copy.deepcopy(rule))
        changes.append(f"規則 {kind} を足す")
        return
    params = got.setdefault(PARAMETERS, {})
    for key, fit in fits.items():
        new = _fitted(fit, params.get(key), rule[PARAMETERS][key])
        if new != params.get(key):
            params[key] = new
            changes.append(f"{kind}.{key} を {canonical_digest.canonical_json(new)} にする")


def _fix_bypass(actors: list, want: dict, changes: list[str]) -> None:
    got = next((a for a in actors if a.get("actor_type") == want["actor_type"] and a.get("actor_id") == want["actor_id"]), None)
    if got is None:
        actors.append(dict(want))
        changes.append(f"迂回 {want['actor_type']}（{want['bypass_mode']}）を足す")
    elif got.get("bypass_mode") != want["bypass_mode"]:
        changes.append(f"迂回 {want['actor_type']} を {got.get('bypass_mode')} から {want['bypass_mode']} にする")
        got["bypass_mode"] = want["bypass_mode"]


def _fixed_include(body: dict, want: Want, changes: list[str]) -> None:
    ref_name = obj(obj(body["conditions"]).get("ref_name"))
    include = list(seq(ref_name.get("include")))
    for pattern in want.include:
        if pattern not in include:
            include.append(pattern)
            changes.append(f"対象 {pattern} を足す")
    body["conditions"] = {
        **obj(body["conditions"]),
        "ref_name": {**ref_name, "include": include, "exclude": list(seq(ref_name.get("exclude")))},
    }


def ruleset_fix(want: Want, have: Mapping[str, Any]) -> Step:
    """名前の合う今の ruleset を設定へ寄せる 1 手。足りない所と食い違う値だけを直し、ほかは残す。"""
    if have.get("target") != want.target:
        return Step(Act.REFUSED, want.name, (f"同じ名前の ruleset の対象が {have.get('target')} で、{want.target} でない",))
    body = {k: copy.deepcopy(have.get(k)) for k in want.body()}
    changes: list[str] = []
    if body["enforcement"] != ACTIVE:
        changes.append(f"enforcement を {body['enforcement']} から {ACTIVE} にする")
        body["enforcement"] = ACTIVE
    _fixed_include(body, want, changes)
    body["rules"] = list(seq(body["rules"]))
    for rule in want.rules:
        _fix_rule(body["rules"], rule, want.fits[rule["type"]] if rule["type"] in want.fits else {}, changes)
    body["bypass_actors"] = [dict(a) for a in seq(body["bypass_actors"]) if isinstance(a, dict)]
    for actor in want.bypass:
        _fix_bypass(body["bypass_actors"], actor, changes)
    if not changes:
        return Step(Act.NO_CHANGE, want.name)
    return Step(Act.UPDATE, want.name, tuple(changes), body, have.get("id"))


def _ruleset_step(want: Want, have: Optional[Mapping[str, Any]]) -> Step:
    if have is None:
        return Step(Act.CREATE, want.name, ("ruleset を作る",), want.body())
    return ruleset_fix(want, have)


def _docs_steps(state: DocsState, have: Optional[Mapping[str, Any]], want: Want) -> list[Step]:
    """docs の ruleset の前に、デプロイキーと secret をそろえる手を置く。workflow がキーで push しなければ止める。"""
    if state.workflow is None or DOCS_SECRET not in state.workflow:
        reason = f"{DOCS_WORKFLOW} が secret {DOCS_SECRET} のキーで push しない。CI が push できなくなるので ruleset を作らない"
        return [Step(Act.REFUSED, DOCS_RULESET, (reason,))]
    steps = []
    if not (state.key_ids and state.key_writable and state.secret):
        made = f"書き込み権限のデプロイキー「{DOCS_KEY_TITLE}」を作り、秘密キーを secret {DOCS_SECRET} へ置く"
        dropped = [f"同じ題の古いデプロイキー {i} を消す" for i in state.key_ids]
        steps.append(Step(Act.DEPLOY_KEY, DOCS_KEY_TITLE, (made, *dropped), {"title": DOCS_KEY_TITLE, "drop": list(state.key_ids)}))
    steps.append(_ruleset_step(want, have))
    return steps


def protect_steps(wants: list[Want], existing: Mapping[str, Mapping[str, Any]], docs: Optional[DocsState] = None) -> list[Step]:
    """欲しい ruleset と、名前 → 今の ruleset（GET の応答）から計画を組む。名前の合わない今の ruleset には触れない。"""
    steps: list[Step] = []
    for want in wants:
        if want.name == DOCS_RULESET:
            steps += _docs_steps(docs if docs is not None else DocsState(None), existing.get(want.name), want)
        else:
            steps.append(_ruleset_step(want, existing.get(want.name)))
    return steps


def steps_digest(steps: list[Step]) -> str:
    """計画のハッシュ（GitHub を変える手だけ）。示した差分と実行する時の差分が同じかを確かめる。"""
    acts = [[s.kind, s.name, s.body, s.ruleset_id] for s in steps if s.kind not in IDLE]
    return canonical_digest.sha256_of(acts, 16)
