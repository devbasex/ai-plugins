"""設定の見回りが 1 回に出す質問と Issue を選ぶ処理（#7950）。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any, Optional

import pytest
from ndf.core import setting_decisions as core
from ndf.core import setting_questions, settings
from ndf.core.setting_digest import definition_digest
from ndf.domains.ask.setting_choice import GAPS, GIVEN, SETUP
from ndf.domains.project import phase_facts as pf
from ndf.domains.queue import setting_patrol_pick as pick
from ndf.domains.settings import survey as sv

ALL = [key for key, found in settings.definitions().items() if found.rules.no_decision is None]
REPO = [key for key in ALL if core.record_home(settings.definition(key)) == settings.REPO]
AI_KEYS = [key for key in REPO if core.decider_of(settings.definition(key)) == core.AI]
POLICY, PURPOSE, PLAIN, PHASE = "ask.mode", "mvv.body", "queue.debt_days", "project.phase"
HUMAN_QUESTIONS = {"autonomy", "protected", "checks", "exposure", "intake", "phase", "purpose", "delivery", "docs"}
YES, NO = pick.Setup.YES, pick.Setup.NO


def owner(key: str) -> str:
    return setting_questions.owning_questions(key, setting_questions.question_table().values())[0]


def row(value: core.Value, by: str) -> dict[str, Any]:
    return {"set": value.set, "value": value.value, "by": {"kind": by, "name": "だれか"}, "premises": {}}


def state(key: str, *value: Any, by: Optional[str] = None, decided: bool = False) -> core.Judged:
    """キーの状態。`value` は書いてある値（渡さなければ既定のまま）、`by` は決めた者。"""
    now = core.Value(True, value[0]) if value else core.Value(False, settings.default_of(settings.definition(key)))
    found = core.DECIDED if decided else core.UNDECIDED
    return core.Judged(key, found, core.decider_of(settings.definition(key)), now, row(now, by) if by else None)


def finding(kind: str, *keys: str) -> sv.Finding:
    return sv.Finding(kind, keys, f"{kind}: {keys}")


def undecided(keys: Iterable[str], setup: pick.Setup = YES, **given: Any) -> pick.Given:
    """どのキーもまだ決めていないときの材料。"""
    keys = list(keys)
    return pick.Given([finding(sv.UNDECIDED, key) for key in keys], [state(key) for key in keys], setup, **given)


def one_found(kind: str, one: core.Judged, setup: pick.Setup = YES) -> pick.Picked:
    return pick.pick_round(pick.Given([finding(kind, one.key)], [one], setup))


def issue_keys(picked: pick.Picked) -> tuple[str, ...]:
    return () if picked.issue is None else picked.issue.keys


# --- 設定を行うか ---


def test_setup_is_asked_alone_only_above_limit() -> None:
    assert pick.pick_round(undecided(AI_KEYS[:41], pick.Setup.UNASKED)) == pick.Picked((pick.Ask(SETUP, (), ()),))
    at_limit = pick.pick_round(undecided(AI_KEYS[:40], pick.Setup.UNASKED))
    assert at_limit.asks == () and at_limit.issue is not None


def test_personal_keys_do_not_count_for_setup() -> None:
    personal = [key for key in ALL if key not in REPO]
    picked = pick.pick_round(undecided([*AI_KEYS[:40], *personal], pick.Setup.UNASKED))
    assert SETUP not in {ask.question for ask in picked.asks}


def test_nothing_is_picked_while_setup_waits() -> None:
    assert pick.pick_round(undecided(ALL, pick.Setup.UNASKED, asks=[pick.OpenAsk(SETUP, ())])) == pick.Picked()


def test_started_round_bundles_the_nine_questions_with_human_keys() -> None:
    picked = pick.pick_round(undecided(ALL, pick.Setup.STARTED))
    assert len(picked.asks) == 9 and {ask.question for ask in picked.asks} == HUMAN_QUESTIONS
    assert sorted(key for ask in picked.asks for key in ask.keys) == sorted(set(REPO) - set(AI_KEYS))
    assert picked.issue is not None


def test_started_round_bundles_up_to_eleven_when_human_decided_ai_keys() -> None:
    states = [state(key, by=core.HUMAN) for key in REPO]
    given = pick.Given([finding(sv.REVIEW, key) for key in REPO], states, pick.Setup.STARTED)
    assert len(pick.pick_round(given).asks) == 11
    assert len(pick.pick_round(replace(given, setup=YES)).asks) == 1


@pytest.mark.parametrize("setup", [NO, pick.Setup.WITHDRAWN])
def test_stopped_setup_picks_only_broken_settings_as_question(setup: pick.Setup) -> None:
    assert pick.pick_round(undecided(ALL, setup)) == pick.Picked()
    for kind in (sv.UNRECORDED, sv.REVIEW, sv.UNFINISHED):
        assert one_found(kind, state(PLAIN), setup) == pick.Picked()
    for kind in (sv.MISMATCH, sv.INVALID):
        told = one_found(kind, state(PLAIN), setup)
        assert [ask.keys for ask in told.asks] == [(PLAIN,)] and told.issue is None
    for kind in (sv.OLD_KEY, sv.GONE_KEY, sv.UNKNOWN_KEY):
        told = pick.pick_round(pick.Given([finding(kind, "old.name")], [], setup))
        assert [ask.question for ask in told.asks] == [pick.REPAIR] and told.issue is None


@pytest.mark.parametrize("kind, key", [(sv.INVALID, PLAIN), (sv.OLD_KEY, "old.name")])
def test_stopped_setup_still_repairs_what_human_asked_to_fix(kind: str, key: str) -> None:
    given = undecided(AI_KEYS, NO, answered=[key])
    picked = pick.pick_round(replace(given, findings=[*given.findings, finding(kind, key)]))
    assert picked == pick.Picked((), pick.Issue((key,), (finding(kind, key),)))


# --- 前提 ---


def test_only_key_with_changed_premise_is_picked() -> None:
    now, rows = {}, {}
    for key, premises in {PLAIN: {"tests": [], "ci": []}, "backlog.capacity": {"tests": []}}.items():
        found = settings.definition(key)
        now[key] = core.Now(core.Value(False, settings.default_of(found)), definition_digest(found), False)
        rows[key] = {**row(now[key].value, core.AI), "definition": now[key].definition, "premises": premises}

    def picked_with(ci: Mapping[str, str]) -> pick.Picked:
        facts = {"test_files": pf.Fact({}), "test_workflows": pf.Fact({}), "ci_files": pf.Fact(ci)}
        premises = sv.premise_values(facts)
        states = [core.state_of_key(settings.definition(key), now[key], rows[key], premises) for key in now]
        return pick.pick_round(pick.Given(sv.survey_settings(sv.Given(now=now, rows=rows, facts=facts)), states, YES))

    assert picked_with({}) == pick.Picked()
    assert issue_keys(picked_with({"github": ".github/workflows/ci.yml"})) == (PLAIN,)


def test_decided_value_is_not_picked_again_but_state_mismatch_is() -> None:
    settled = state(PLAIN, 3, by=core.HUMAN, decided=True)
    assert one_found(sv.INVALID, settled) == pick.Picked()
    assert [ask.keys for ask in one_found(sv.MISMATCH, settled).asks] == [(PLAIN,)]


# --- 向かう先 ---


def test_every_kind_has_rank() -> None:
    assert pick.RANKS.keys() == set(sv.KINDS)


@pytest.mark.parametrize("kind", [sv.MISMATCH, sv.INVALID, sv.UNRECORDED, sv.REVIEW, sv.UNFINISHED, sv.UNDECIDED])
def test_finding_goes_to_question_or_issue_by_decider(kind: str) -> None:
    human, by_ai = one_found(kind, state(POLICY)), one_found(kind, state(PLAIN))
    assert [(ask.question, ask.keys) for ask in human.asks] == [("autonomy", (POLICY,))] and human.issue is None
    assert by_ai.asks == () and issue_keys(by_ai) == (PLAIN,)


@pytest.mark.parametrize("kind, asked", [(sv.OLD_KEY, False), (sv.GONE_KEY, True), (sv.UNKNOWN_KEY, True)])
def test_renamed_key_goes_to_issue_and_removed_key_to_question(kind: str, asked: bool) -> None:
    picked = pick.pick_round(pick.Given([finding(kind, "old.name")], []))
    assert ([ask.keys for ask in picked.asks], issue_keys(picked)) == (([("old.name",)], ()) if asked else ([], ("old.name",)))


def test_ai_key_is_asked_when_changing_value_not_decided_by_ai() -> None:
    assert one_found(sv.INVALID, state(PLAIN, 3)).asks[0].question == "workshop"
    assert one_found(sv.REVIEW, state(PLAIN, 3, by=core.HUMAN)).asks[0].question == "workshop"
    assert issue_keys(one_found(sv.INVALID, state(PLAIN, 3, by=core.AI))) == (PLAIN,)
    assert issue_keys(one_found(sv.UNDECIDED, state(PLAIN, 3))) == (PLAIN,)


def test_upgrade_item_without_keys_goes_to_issue_after_removed_keys() -> None:
    item = finding(sv.UNFINISHED)
    assert pick.pick_round(pick.Given([item], [])).issue == pick.Issue((), (item,))
    assert pick.pick_round(pick.Given([item, finding(sv.GONE_KEY, "old.name")], [])).issue is None


@pytest.mark.parametrize(
    "asks, issue",
    [([pick.OpenAsk("autonomy", [])], None), ([pick.OpenAsk(GIVEN, [POLICY])], None), ([], [POLICY])],
    ids=["same-question", "value-given-in-talk", "in-issue"],
)
def test_question_already_open_is_not_picked(asks: list[pick.OpenAsk], issue: Optional[list[str]]) -> None:
    assert pick.pick_round(undecided([POLICY], asks=asks, issue_keys=issue)) == pick.Picked()


def test_no_issue_is_picked_while_one_is_open_or_key_waits_in_question() -> None:
    assert pick.pick_round(undecided(AI_KEYS, issue_keys=[])).issue is None
    assert pick.pick_round(undecided([PLAIN], asks=[pick.OpenAsk(GIVEN, [PLAIN])])).issue is None


def test_phase_mismatch_goes_to_phase_question_once_and_never_to_issue() -> None:
    given = pick.Given([finding(sv.MISMATCH, PHASE)], [state(PHASE, "initial", by=core.HUMAN, decided=True)], YES)
    picked = pick.pick_round(given)
    assert [(ask.question, ask.keys) for ask in picked.asks] == [("phase", (PHASE,))] and picked.issue is None
    assert pick.pick_round(replace(given, asks=[pick.OpenAsk("phase", [PHASE])])) == pick.Picked()
    assert pick.pick_round(replace(given, answered=[PHASE])) == pick.Picked()


# --- 1 回に出す量 ---


def test_ordinary_round_picks_one_question_and_one_issue() -> None:
    picked = pick.pick_round(undecided(REPO))
    assert len(picked.asks) == 1 and picked.issue is not None


def test_no_question_while_bundle_or_three_questions_wait() -> None:
    bundled = pick.pick_round(undecided(REPO, asks=[pick.OpenAsk("phase", [PHASE], bundled=True)]))
    assert bundled.asks == () and bundled.issue is not None
    waiting = [pick.OpenAsk(name, ()) for name in ("phase", "checks", "purpose")]
    assert pick.pick_round(undecided(REPO, asks=waiting)).asks == ()
    assert len(pick.pick_round(undecided(REPO, asks=[*waiting[:2], pick.OpenAsk(GIVEN, ())])).asks) == 1


def test_gaps_are_asked_together_after_other_questions_settle() -> None:
    given = undecided([POLICY, PURPOSE, PLAIN], gaps=[POLICY, PURPOSE, PLAIN])
    picked = pick.pick_round(given)
    assert [(ask.question, set(ask.keys)) for ask in picked.asks] == [(GAPS, {POLICY, PURPOSE, PLAIN})] and picked.issue is None
    assert pick.pick_round(replace(given, asks=[pick.OpenAsk("checks", ())])) == pick.Picked()


def test_personal_leftovers_wait_while_repository_gaps_wait_for_personal_question() -> None:
    """追加の質問が個人の質問の回答を待つ間も、PC と個人の決め忘れはリポジトリのキーが残っているものとして出さない。"""
    given = undecided([POLICY, "kids.kanji"], gaps=[POLICY], asks=[pick.OpenAsk("workload", ())])
    assert pick.pick_round(given).asks == ()
    assert [ask.question for ask in pick.pick_round(replace(given, asks=[])).asks] == [GAPS]
    assert [ask.keys for ask in pick.pick_round(replace(given, asks=[], answered=[POLICY])).asks] == [("kids.kanji",)]


def test_resting_holds_back_personal_keys_even_when_ai_decides() -> None:
    given = undecided(["queue.assignee", "kids.kanji"], resting=["queue.assignee"])
    assert [(ask.keys, ask.decider) for ask in pick.pick_round(given).asks] == [(("kids.kanji",), core.AI)]
    assert pick.pick_round(replace(given, resting=["queue.assignee", "kids.kanji"])) == pick.Picked()


def test_personal_questions_follow_repository_questions() -> None:
    personal = ["queue.assignee", "kids.kanji"]
    assert pick.pick_round(undecided([*personal, PURPOSE])).asks[0].question == "purpose"
    assert pick.pick_round(undecided(personal, asks=[pick.OpenAsk("purpose", ())])) == pick.Picked()
    first = pick.pick_round(undecided(personal))
    assert [(ask.question, ask.keys, ask.decider) for ask in first.asks] == [("workload", ("queue.assignee",), core.HUMAN)]
    last = pick.pick_round(undecided(["kids.kanji"]))
    assert [(ask.question, ask.decider) for ask in last.asks] == [("user", core.AI)] and last.issue is None


def test_rest_is_picked_in_later_rounds_until_nothing_is_left() -> None:
    """すぐに回答して書くと、まとめての 9 件と Issue 6 件で、リポジトリのキーがすべて決まる。"""
    left, answered, asked, issues = set(REPO), [], [], []
    setup = pick.Setup.STARTED
    while left and len(issues) < 10:
        picked = pick.pick_round(undecided([key for key in REPO if key in left], setup, answered=answered))
        asked += [ask.question for ask in picked.asks]
        issues.append(issue_keys(picked))
        # 段階の値は、段階の質問の仕組みが書く
        left -= {*issues[-1], PHASE}
        answered = [key for key in (*answered, *(key for ask in picked.asks for key in ask.keys)) if key in left]
        setup = YES
    assert not left and sorted(asked) == sorted(HUMAN_QUESTIONS)
    assert len(issues) == 6 and max(map(len, issues)) <= 40
    assert set(issues[1]) == set(REPO) - set(AI_KEYS) - {PHASE}


# --- 順 ---


def test_questions_are_ordered_by_kind_then_guarding() -> None:
    left = {sv.MISMATCH: PHASE, sv.INVALID: PURPOSE, sv.REVIEW: "verify.environments", sv.UNDECIDED: POLICY}
    expected, order = list(left.values()), []
    while left:
        given = pick.Given([finding(kind, key) for kind, key in reversed(left.items())], [state(key) for key in left.values()])
        (ask,) = pick.pick_round(given).asks
        order.append(ask.keys[0])
        left = {kind: key for kind, key in left.items() if key != ask.keys[0]}
    assert order == expected
    # 質問の表では後の「受ける Issue」でも、守りに関わるキーは、ほかのキーより先
    mixed = [state(PLAIN, 3, by=core.HUMAN), state("queue.assignee")]
    assert pick.pick_round(pick.Given([finding(sv.REVIEW, one.key) for one in mixed], mixed)).asks[0].keys == ("queue.assignee",)


def test_issue_over_limit_takes_urgent_kinds_first() -> None:
    kinds = [sv.UNDECIDED, sv.REVIEW, sv.INVALID, sv.MISMATCH]
    of_key = {key: kinds[place % 4] for place, key in enumerate(AI_KEYS[:60])}
    given = pick.Given([finding(kind, key) for key, kind in of_key.items()], [state(key) for key in of_key], YES)
    taken = [of_key[key] for key in issue_keys(pick.pick_round(given))]
    assert taken[:30] == [sv.MISMATCH] * 15 + [sv.INVALID] * 15
    assert set(taken[30:]) <= {sv.REVIEW}


# --- Issue に載るキー ---


def test_issue_is_cut_at_forty_keys() -> None:
    speed = [key for key in AI_KEYS if owner(key) == "speed"]
    assert issue_keys(pick.pick_round(undecided(AI_KEYS, answered=speed))) == tuple(speed[:40])


def test_ai_keys_wait_for_answer_or_withdrawal_of_their_question() -> None:
    human, ai = "project.branch_strategy", "project.workflow.regenerate"
    given = undecided([human, ai])
    assert pick.pick_round(given).issue is None
    assert pick.pick_round(replace(given, asks=[pick.OpenAsk("delivery", [human])])).issue is None
    assert issue_keys(pick.pick_round(replace(given, answered=[human]))) == (human, ai)
    withdrawn = pick.pick_round(replace(given, resting=[human]))
    assert withdrawn.asks == () and issue_keys(withdrawn) == (ai,)
