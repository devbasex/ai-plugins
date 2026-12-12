"""プランの遷移の判断（純粋な関数）。

`decide(plan, state, done)` は、前の手の結果 `done` から次の手を 1 つ決める。手は 3 種類ある。

- `RunStep`: ステップを打つ。結果は `Outcome`（`status` と停止理由の種類）
- `Sleep`: 打ち直しの前に待つ（ES2）。待った後に同じステップを打つ。打ち直しはステップの数に数えない
- `AwaitAnswer`: 承認の回答を待つ。回答から `on_answer` のルートへ進む

止まったステップのルートは `ndf.contracts.routing.pick` だけが選ぶ（IS4・IS5）。ルートの選択に `summary` などの文は使わない（IS7）。
ステップの `summary` は、プランが止まるときの説明（`detail`）の末尾へ写すだけである。
ルートを選ぶたび（止まったステップのルート・承認の回答のルート）に、選択（`Choice`）を状態の `choices` へ足す。
書き手（`runner`）が足した分を選択の記録（`ndf.contracts.chosen`）として進捗記録へ 1 件ずつ書く。
ステップの数が上限を超えるか、知らないステップへ進めば必ず終わる。DBOS も入出力も読まない。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import NamedTuple, Optional, Union

from ndf.contracts import causes, chosen, limits, routing
from ndf.contracts.exit_codes import GATE, OK, STOPPED
from ndf.core.loop import Next
from ndf.core.plan.model import CHECK_FIXES, Plan, Step

# 結果の status の語のうち、手の実行が返すもの（OK・GATE・STOPPED のほか）
SLEPT, ANSWERED = "slept", "answered"
# 待ちの上限の名前（利用上限の待ちの頭打ち）
USAGE_WAIT_MAX = "supervise.limit-wait-max"
USAGE_LIMIT = "usage_limit"
# 修正の作業ごとの引き上げの理由（#2944）。作業で理由が決まる作業と、`model.CHECK_FIXES` が引き継ぐ停止理由
FIXED_REASONS = {"fix-push": "push_failed", "fix-base": "base_conflict"}
CHECK_REASONS = ("test_failed", "check_failed", "base_conflict")
# 修正を確かめる検査がこの理由で止まれば、その修正の効果は 0。ほかの理由は検査できていないので指標を書かない
FAILED_CHECKS = (*CHECK_REASONS, causes.PUSH_REJECTED)
# 選択の記録の規則の番号（AI が判断している分岐の一覧。docs/specifications/ndf-rebuild-scripted-flow.md の「洗い出しの一覧」）。
# 止まったプランの再開点（R03）、衝突で止まったときのマージ（R10）、承認の回答の後のルート（R13）
RULE_STOPPED, RULE_CONFLICT, RULE_ANSWER = "R03", "R10", "R13"


class RunStep(NamedTuple):
    """ステップを打つ手。`attempt` は止まった種類での打ち直しの回数、`nth` はそのプランの実行でそのステップを実行した何回目か（最初が 1。#1959）。

    `retry` は同じ理由で同じ修正ステップに 2 回目以降に入った実行の、引き上げの理由（#2944）。
    """

    step: str
    attempt: int
    nth: int = 1
    retry: Optional[str] = None


class Sleep(NamedTuple):
    step: str
    seconds: float


class AwaitAnswer(NamedTuple):
    step: str
    seq: int


Act = Union[RunStep, Sleep, AwaitAnswer]


class Choice(NamedTuple):
    """ルートの選択 1 件。`frm` は選んだときのステップ、`to` はルート（ステップの id か routing の語）。"""

    rule: str
    chooser: str
    frm: str
    to: str
    cause: Optional[str] = None


class Outcome(NamedTuple):
    """手の実行の結果。`kind` は停止理由の種類、`answer` は承認の回答（期限までに無ければ None）、`summary` はステップの説明。"""

    status: str
    kind: Optional[str] = None
    retry_after: Optional[float] = None
    answer: Optional[str] = None
    summary: Optional[str] = None


@dataclass(frozen=True)
class StepState:
    """遷移の状態。`prelude` は開始点の前に通すステップの残り、`retries` は（ステップ, 種類）ごとの打ち直しの回数、
    `runs` はステップごとの実行の回数（打ち直しと、遷移で戻った実行を含む。#1959）。`entries` は（修正ステップ, 理由）ごとの
    入った回数、`retry` は今のステップの手に持たせる引き上げの理由（待った後の打ち直しも同じ。#2944）。"""

    current: Optional[str]
    start: Optional[str]
    prelude: tuple[str, ...] = ()
    count: int = 0
    limit: int = 0
    gates: int = 0
    retries: Mapping[str, int] = field(default_factory=dict)
    runs: Mapping[str, int] = field(default_factory=dict)
    entries: Mapping[str, int] = field(default_factory=dict)
    retry: Optional[str] = None
    status: str = OK
    kind: Optional[str] = None
    detail: Optional[str] = None
    last: Optional[str] = None
    choices: tuple[Choice, ...] = ()


def start_state(plan: Plan, start: Optional[str], prelude: Sequence[str] = ()) -> StepState:
    """遷移の初めの状態。`start` が無ければ先頭、`end`・`stop` なら前置きの後に流さずに終わる（#3086）。"""
    first = plan.order[0] if start is None else start
    if first in (routing.END, routing.STOP):
        first = None
    return StepState(current=None, start=first, prelude=tuple(prelude), limit=plan.limit)


def retry_reason(work: Optional[str], kind: Optional[str]) -> Optional[str]:
    """修正の作業 `work` と、入った元の停止理由 `kind` から、引き上げの理由（`--retry` の値）を返す。当てはまらなければ None。"""
    if work in FIXED_REASONS:
        return FIXED_REASONS[work]
    return kind if work in CHECK_FIXES and kind in CHECK_REASONS else None


def _entered(state: StepState, step: Step) -> StepState:
    """ステップ `step` へ入る。修正ステップは理由ごとに数え、2 回目以降だけ理由を持たせる。

    理由の元は直前に止まった種類で、通ったステップ（失敗の集計 `test-repeat`・`repeat-check`）を挟んでも残る。
    """
    reason = retry_reason(step.work, state.kind)
    if reason is None:
        return replace(state, retry=None)
    key = _retry_key(step.id, reason)
    n = (state.entries[key] if key in state.entries else 0) + 1
    return replace(state, entries={**state.entries, key: n}, retry=reason if n > 1 else None)


def _retry_key(step: str, kind: str) -> str:
    return f"{step}:{kind}"


def _ran_again(state: StepState, step: str) -> StepState:
    """ステップ `step` の実行の回数を 1 増やした状態。"""
    return replace(state, runs={**state.runs, step: (state.runs[step] if step in state.runs else 0) + 1})


def _finish(state: StepState, status: str, kind: Optional[str], detail: Optional[str]) -> Next:
    return Next.finish(replace(state, status=status, kind=kind, detail=detail))


def _run(plan: Plan, state: StepState, target: Optional[str]) -> Next:
    """`target` を打つ手。None か `end` なら終わる。知らないステップ・上限を超えたら止まる。"""
    if target is None or target == routing.END:
        return _finish(state, OK, None, None)
    if target == routing.STOP:
        return _finish(state, STOPPED, "refused", f"ステップ {state.last} のルートが stop")
    step = plan.step(target)
    if step is None:
        return _finish(state, STOPPED, "invalid", f"知らないステップ: {target}")
    if state.count + 1 > state.limit:
        return _finish(state, STOPPED, "fix_limit", f"ステップの数が上限 {state.limit} を超えた")
    nxt = _entered(_ran_again(replace(state, current=target, last=target, count=state.count + 1), target), step)
    return Next.step(RunStep(target, 0, nxt.runs[target], nxt.retry), nxt)


def _after_ok(plan: Plan, state: StepState, step: Step) -> Next:
    """ステップが通った後のルート。前置きの中なら前置きの次か開始点、そうでなければ next か並びの次。"""
    if state.prelude and state.prelude[0] == step.id:
        rest = state.prelude[1:]
        return _run(plan, replace(state, prelude=rest), rest[0] if rest else state.start)
    target = step.next if step.next is not None else plan.following(step.id)
    return _run(plan, state, target)


def _policy(step: Step, kind: str) -> Optional[limits.Policy]:
    return step.retry[kind] if kind in step.retry else causes.policy_of(kind)


def _used(state: StepState, step_id: str, kind: str) -> int:
    """ステップ `step_id` を種類 `kind` で打ち直した回数。"""
    key = _retry_key(step_id, kind)
    return state.retries[key] if key in state.retries else 0


def _retry_state(step: Step, state: StepState, done: Outcome) -> routing.RetryState:
    used = _used(state, step.id, done.kind)
    cap = limits.seconds(USAGE_WAIT_MAX) if done.kind == USAGE_LIMIT else None
    return routing.RetryState(used, _policy(step, done.kind), done.retry_after, cap)


def _chose(state: StepState, choice: Choice) -> StepState:
    return replace(state, choices=(*state.choices, choice))


def _taken(route: routing.Route, in_prelude: bool) -> str:
    """選んだルートのうち、実際に進む先。前置きの中でステップへ進む選択は、止まって conductor へ戻る。"""
    if route.to == routing.STEP:
        return route.target if not in_prelude else routing.CONDUCTOR
    return route.to


def _after_stop(plan: Plan, state: StepState, step: Step, done: Outcome) -> Next:
    """止まったステップのルート（IS4・IS5）。前置きの中で止まれば、そのステップの結果で終わる。

    打ち直し・ステップ・終わり・conductor・人のどれへ進むかを、プランの設定と停止理由の表から選び、選択を残す。
    """
    kind = done.kind if done.kind is not None else "unknown"
    done = done._replace(kind=kind)
    route = routing.pick(kind, on_cause=step.on_cause, on_fail=step.on_fail, retry=_retry_state(step, state, done))
    rule = RULE_CONFLICT if kind == "base_conflict" else RULE_STOPPED
    state = _chose(state, Choice(rule, chosen.Chooser.SCRIPT, step.id, _taken(route, bool(state.prelude)), kind))
    detail = f"ステップ {step.id} が {kind} で止まった"
    if route.to == routing.RETRY:
        retries = {**state.retries, _retry_key(step.id, kind): _used(state, step.id, kind) + 1}
        return Next.step(Sleep(step.id, route.wait), replace(state, retries=retries, kind=kind))
    if route.to == routing.END:
        return _finish(state, OK, None, None)
    if route.to == routing.STEP and not state.prelude:
        return _run(plan, replace(state, kind=kind), route.target)
    # stop・conductor・human と、前置きの中の止まりは、その種類で止まる（ルートは停止理由の表が持つ）
    return _finish(state, STOPPED, kind, f"{detail}: {done.summary}" if done.summary else detail)


def _after_gate(state: StepState, step: Step, summary: Optional[str] = None) -> Next:
    """承認ゲートを返したステップ。ルートの表があれば回答を待ち、無ければプランを承認ゲートで終える。

    終えるときの要約に、止まったステップの要約（worker が判断を求めた理由など）を含める（#4513）。
    """
    if not step.on_answer:
        said = f"ステップ {step.id} が承認ゲートで止まった"
        return _finish(state, GATE, None, f"{said}: {summary}" if summary else said)
    nxt = replace(state, gates=state.gates + 1)
    return Next.step(AwaitAnswer(step.id, nxt.gates), nxt)


def _after_answer(plan: Plan, state: StepState, step: Step, done: Outcome) -> Next:
    """回答を受けた後。回答が無ければ待ち直し、表に無い回答は止める。"""
    if done.answer is None:
        return Next.step(AwaitAnswer(step.id, state.gates), state)
    if done.answer not in step.on_answer:
        return _finish(state, STOPPED, "invalid", f"ステップ {step.id} の知らない回答: {done.answer}")
    target = step.on_answer[done.answer]
    choice = Choice(RULE_ANSWER, chosen.chooser(None, (), answered_by_human=True), step.id, target if target else routing.END)
    return _run(plan, _chose(state, choice), target)


def decide(plan: Plan, state: StepState, done: Optional[Outcome]) -> Next:
    """前の手の結果から次の手か終わりを決める。初めの呼び出しの `done` は None。"""
    if done is None:
        first = state.prelude[0] if state.prelude else state.start
        return _run(plan, state, first)
    step = plan.step(state.current)
    if done.status == SLEPT:
        nxt = _ran_again(state, step.id)
        attempt = state.retries[_retry_key(step.id, state.kind)]
        return Next.step(RunStep(step.id, attempt, nxt.runs[step.id], nxt.retry), nxt)
    if done.status == ANSWERED:
        return _after_answer(plan, state, step, done)
    if done.status == OK:
        return _after_ok(plan, state, step)
    if done.status == GATE:
        return _after_gate(state, step, done.summary)
    return _after_stop(plan, state, step, done)
