"""承認の道筋（#7649）: 停止理由・値を替えたときの違い・設定の説明が、設定とスキーマから決まる。"""

from __future__ import annotations

from typing import Any, Optional

import pytest
from jsonschema import Draft202012Validator
from strategy_fixture import section

from ndf import contracts
from ndf.core import approval_route, approval_wait, settings

ROUTE = Draft202012Validator({**contracts.load_json("schemas/approval-material.schema.json"), "$ref": "#/$defs/route"})
EXPLAINED = (
    approval_route.PHASE,
    approval_route.VIA,
    approval_route.TARGET,
    approval_route.ACTOR,
    approval_route.ENV_APPROVAL,
    f"{approval_route.STRATEGY}.release_strategy",
)


def _project(phase: Optional[str] = None, kind: Optional[str] = None, mark: Optional[bool] = None, **over: Any) -> dict[str, Any]:
    """代表の種類 `kind` の設定。`mark` は本番の環境の `approval`、`over` は `via`・`actor`。"""
    out: dict[str, Any] = {} if phase is None else {"phase": phase}
    if kind is None:
        return out
    strategy = section(kind)
    strategy["deploy_environments"] = [{"name": "prod", "role": "production", "channel": "production"}]
    if mark is not None:
        strategy["deploy_environments"][0]["approval"] = mark
    strategy["approval"]["via"] = over.get("via", "gate")
    strategy["merge"]["actor"] = over.get("actor", "ndf")
    return {**out, "branch_strategy": strategy}


def _changed(route: dict[str, Any]) -> dict[tuple[str, Any], bool]:
    """違いの（キー, 値）→ 承認が減るか。"""
    return {(c["key"], c["value"]): c["loosens"] for c in route["changes"]}


def test_phase_が無くて止まったら_今の扱いと_initial_にしたときの違いが届く() -> None:
    route = approval_route.issue_route({}, "main")
    assert (route["waits_for"], route["cause"]["key"], route["cause"]["value"]) == ("gate", "project.phase", None)
    assert "運用中と同じ扱い" in route["cause"]["text"]
    assert _changed(route) == {("project.phase", "initial"): True}
    assert "承認を待たずに NDF がマージする" in route["changes"][0]["then"]


def test_開発と本番のブランチが別なら_効かない_phase_を違いに出さない() -> None:
    route = approval_route.release_route(_project("production", "web-develop"))
    assert route["cause"]["key"] == "project.branch_strategy.branches"
    assert _changed(route) == {(approval_route.VIA, "review"): False, (approval_route.ACTOR, "human"): False}


def test_本番の環境の_approval_が理由なら_phase_でなくその環境を違いに出す() -> None:
    route = approval_route.issue_route(_project("initial", "web-trunk", True), "main")
    key = "project.branch_strategy.deploy_environments[prod].approval"
    assert (route["cause"]["key"], route["cause"]["value"]) == (key, True)
    assert _changed(route)[(key, False)] is True
    assert not any(k == approval_route.PHASE for k, _ in _changed(route))


@pytest.mark.parametrize(("phase", "loosens"), [("initial", True), ("production", False)])
def test_人のマージを_NDF_に替えて承認が減るのは_承認が不要な設定だけ(phase: str, loosens: bool) -> None:
    route = approval_route.issue_route(_project(phase, "web-trunk", actor="human"), "main")
    assert (route["waits_for"], route["cause"]["key"], route["cause"]["value"]) == ("merge", approval_route.ACTOR, "human")
    assert _changed(route) == {(approval_route.ACTOR, "ndf"): loosens}


def test_受ける所だけを替える値は_承認の回数が変わらないと書く() -> None:
    route = approval_route.issue_route(_project("production", "web-trunk", via="review"), "main")
    gate = next(c for c in route["changes"] if c["key"] == approval_route.VIA)
    assert (route["waits_for"], gate["value"], gate["loosens"]) == ("review", "gate", False)
    assert "承認の回数は変わらない" in gate["then"]


def test_検証ブランチのマージの待ちは_その検証ブランチの設定を理由にする() -> None:
    project = _project("initial", "web-develop")
    project["branch_strategy"]["branches"]["verify"] = [{"branch": "stg", "merge_actor": "human"}]
    route = approval_route.verify_route(project, "stg")
    key = "project.branch_strategy.branches.verify[stg].merge_actor"
    assert (route["waits_for"], route["cause"]["key"], _changed(route)) == ("merge", key, {(key, "ndf"): True})


@pytest.mark.parametrize(
    ("route", "kind", "skill"),
    [
        (approval_route.asked_route("本文の文「" + "あ" * 900 + "」"), "issue", None),
        (approval_route.named_route("設計の承認"), "issue", None),
        (approval_route.requirement_route("production", False), "issue", None),
        (approval_route.requirement_route("initial", True), "issue", None),
        (approval_route.person_route("gate", "人が次の版上げの前に承認を求めた"), "person", None),
        (approval_route.github_route(), "github", "merge-settings"),
    ],
)
def test_設定のほかの理由なら_設定を変えても待ちが無くならないと届き_違いは空(
    route: dict[str, Any], kind: str, skill: Optional[str]
) -> None:
    assert (route["cause"]["kind"], route["cause"]["key"], route["changes"], route["skill"]) == (kind, None, [], skill)
    assert "変えても待ちは無くならない" in route["cause"]["text"]
    _check(route)


def test_AI_が種類で求めた要求の承認は_初期開発なら求めないと届く() -> None:
    route = approval_route.requirement_route(None, True)
    assert (route["cause"]["kind"], _changed(route)) == ("issue", {("project.phase", "initial"): True})
    assert "無くならない" not in route["cause"]["text"]
    _check(route)


def _check(route: dict[str, Any]) -> None:
    assert len(route["cause"]["text"]) + sum(len(c["then"]) for c in route["changes"]) <= 600
    assert contracts.validator_errors(ROUTE, route) == []


@pytest.mark.parametrize("kind", [None, "web-trunk", "web-develop", "mobile", "docs", "plugin"])
@pytest.mark.parametrize("phase", [None, "initial", "early", "production"])
@pytest.mark.parametrize("mark", [None, True, False])
def test_止まるどの組み合わせでも_道筋は上限と形を守り_書いた違いのとおりに動く(
    kind: Optional[str], phase: Optional[str], mark: Optional[bool]
) -> None:
    for via, actor in (("gate", "ndf"), ("review", "ndf"), ("gate", "human")):
        project = _project(phase, kind, mark, via=via, actor=actor)
        base = "main" if kind is None else project["branch_strategy"]["branches"]["base"]
        if approval_route.issue_wait(project, base) is not None:
            route = approval_route.issue_route(project, base)
            _check(route)
            assert route["changes"], route
        if kind is not None and actor == "human":
            _check(approval_route.release_route(project))


def test_理由と違いの文は_スキーマの説明を引く(monkeypatch: pytest.MonkeyPatch) -> None:
    choices = {"initial": "説明を替えた", "early": "early の説明", "production": "production の説明"}
    known = settings.choices_of
    monkeypatch.setattr(settings, "choices_of", lambda key: choices if key == approval_route.PHASE else known(key))
    route = approval_route.issue_route({"phase": "production"}, "main")
    assert "production の説明" in route["cause"]["text"]
    assert "説明を替えた" in route["changes"][0]["then"]


@pytest.mark.parametrize("key", EXPLAINED)
def test_承認に関わる項目は_困りごとと_値すべての意味を持つ(key: str) -> None:
    found = next(d for d in settings.definitions_of(key) if d.key == key)
    values = found.schema["enum"] if "enum" in found.schema else [True, False]
    assert found.rules.trouble
    assert set(settings.choices_of(key)) == {settings.choice_name(v) for v in values}
    assert all(settings.choices_of(key).values())


@pytest.mark.parametrize(
    ("over", "waits", "skill"),
    [
        ({}, "gate", "approval-settings"),
        ({"via": "review"}, "review", "approval-settings"),
        ({"actor": "human"}, "merge", "merge-settings"),
    ],
)
def test_設定で止まったら_待つものに合う設定の_Skill_が届く(over: dict[str, str], waits: str, skill: str) -> None:
    route = approval_route.issue_route(_project("production", "web-trunk", **over), "main")
    assert (route["waits_for"], route["skill"]) == (waits, skill)


def test_GitHub_の承認で受ける値を示すときは_作成者が承認できないことと代わりの値も届く() -> None:
    route = approval_route.issue_route(_project("production", "web-trunk"), "main")
    review = next(c for c in route["changes"] if (c["key"], c["value"]) == (approval_route.VIA, "review"))
    assert "作成者は自分の PR を承認できない" in review["then"] and "merge.actor を human" in review["then"]
    assert (approval_route.ACTOR, "human") in _changed(route)


@pytest.mark.parametrize("kind", [None, "web-trunk", "web-develop", "mobile", "docs", "plugin"])
@pytest.mark.parametrize("phase", [None, "initial", "production"])
@pytest.mark.parametrize("mark", [None, True, False])
def test_今の設定の一覧は_実際の判定と_hook_の判定と同じ待ちを返す(kind: Optional[str], phase: Optional[str], mark: Optional[bool]) -> None:
    for via, actor in (("gate", "ndf"), ("review", "ndf"), ("gate", "human")):
        project = _project(phase, kind, mark, via=via, actor=actor)
        issue, bump = approval_route.current_routes(project)
        assert (issue["name"], bump["name"]) == ("issue_pr", "release_pr")
        assert issue["waits_for"] == approval_route.issue_wait(project)
        assert approval_wait.wait_of(project) == (issue["waits_for"] or bump["waits_for"])  # hook が見る待ちも同じ
        assert issue["merged_by"] == ("human" if kind is not None and actor == "human" else "ndf")
        for row in (issue, bump):
            assert row["cause"]["key"].startswith("project.") and row["cause"]["text"] and row["skill"]


@pytest.mark.parametrize(
    ("project", "issue_key", "bump_key"),
    [
        ({}, "project.phase", "project.branch_strategy"),
        (_project("initial", "web-trunk"), "project.phase", approval_route.TARGET),
        (_project("production", "web-trunk", False), approval_route.ENV_APPROVAL.replace("[]", "[prod]"), approval_route.TARGET),
        (_project("production", "web-develop"), "project.branch_strategy.branches", "project.branch_strategy.branches"),
        (_project("production", "plugin"), approval_route.TARGET, "project.phase"),
        (_project("production", "web-trunk", actor="human"), approval_route.ACTOR, approval_route.TARGET),
    ],
    ids=["設定が無い", "初期開発", "環境が承認を求めない", "ブランチが別", "版上げで承認", "人のマージ"],
)
def test_今の設定の一覧は_待つときも待たないときも_理由の設定を返す(project: dict[str, Any], issue_key: str, bump_key: str) -> None:
    issue, bump = approval_route.current_routes(project)
    assert (issue["cause"]["key"], bump["cause"]["key"]) == (issue_key, bump_key)


def test_ブランチ戦略が無ければ_版上げを出せないことと_リリースの形の_Skill_を返す() -> None:
    _, bump = approval_route.current_routes({"phase": "initial"})
    assert (bump["waits_for"], bump["changes"], bump["skill"]) == (None, [], "release-settings")
    assert "使えない" in bump["cause"]["text"]
