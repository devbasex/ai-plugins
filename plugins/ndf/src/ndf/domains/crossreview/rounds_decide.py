"""ラウンドの計画（#4850 の決定 2・4。純粋な関数）。

ラウンドを PR を通して通常ラウンド（`kind: normal`。`--max-rounds` まで）と延長ラウンド（`kind: extension`。予備延長枠まで）で
数える。数は状態ファイルのラウンドの記録から数え直すので、再開でも掛け直しでも戻らない（不変条件 I2）。予備延長枠の大きさは、
上限の設定 `cross-review.extension-rounds` の値に承認ゲートの変更要求の回数を足した数である。

- `plan`: 起動の扱い（設計文書「ラウンドの数え方」の起動の扱いの表を上から当てる）と、PR を通した数
- `next_slot`: 次のラウンドの番号・種類・延長の理由・最後のラウンドか（回せなければ None）
- `critical_like`・`pre_fix`: 修正の前の判定（critical と同じに扱う項目があり、予備延長枠の残らない最後のラウンドは修正担当を起動しない）
- `ending`: ラウンドの終わり方
- `tests_resume`: 止まったラウンドテストから続けるか（決定 6 の「`not_run` の再開」）
- `unreviewed_fix`・`reserve_short`: 最後のラウンドの修正を相手役がまだ読んでおらず、読む延長ラウンドが残らない状態（#5120）
- `normalize_legacy`: 11.0.54 までの状態から移すラウンドに種類を書く（決定 13 の「正規化」）

状態もファイルも読まない。
"""

from __future__ import annotations

import enum
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.domains.crossreview import criteria_decide, fixgate_decide
from ndf.domains.crossreview import finish_decide as fin

# ラウンドの記録のキー（`rounds[].kind`・`extended`・`last`）と状態の変更要求の回数のキー
KIND, EXTENDED, LAST, GATE_REJECTIONS = "kind", "extended", "last", "gate_rejections"
# ラウンドの記録の区分のキー（`--round-pool` の値。無い記録は既定の区分 `""`）
POOL = "pool"
# 修正の前の判定で critical と同じに扱う項目があった最後のラウンドが持つキー（再開でテストから続けたときに延長ラウンドを足すかを決める）
CRITICAL_KEY = "critical_like"
# `rounds[].kind` の値
NORMAL, EXTENSION = "normal", "extension"
# `rounds[].extended` の値（延長ラウンドを足した理由）
RERUN, REJECTED_BY_GATE, RESUMED, CRITICAL_FIXED = "rerun", "rejected", "resume", "critical"
CHANGES_REQUIRED = fixgate_decide.CHANGES_REQUIRED
# 終わった後の掛け直しに当たる、最後のラウンドの判定
_ENDED = (fin.CONVERGED, fin.SIGNED_OFF, fin.MAX_ROUNDS, fin.OSCILLATING, fin.TEST_FAILED)
# ラウンドの記録のテストの修正の並びのキー（#4850 の決定 6）
TEST_FIXES = "test_fixes"
# 修正の記録の、修正担当の後に HEAD がラウンドの読んだ head から進んだかを確かめた結果（偽なら報告のコミットを信じない。#5120）
ADVANCED = "advanced"
# 修正の記録の、この修正の最後のコミット（送れなければ、次の起動はここまでを載せ直す）と、範囲の外のコミットが混ざって
# 送るのをやめた理由（次の起動は載せ直さない。#4912）
LAST_COMMIT = "last_commit"
# 修正の記録に置く、その修正が始まったコミット（送れなかった修正の載せ直しは `START_COMMIT..LAST_COMMIT` に限る。#4912）
START_COMMIT = "start_commit"
WITHHELD = "push_withheld"
# 修正の記録に置く、載せ直す前の範囲に報告のコミットがあると確かめたか（真だけを書く）。載せ直すと範囲の SHA が変わり、報告のコミット（`commit`。
# 書き換えない）とは照らせなくなる（#4912）
COMMIT_CHECKED = "commit_checked"
# ラウンドの記録に置く、修正担当の起動の前後に NDF が読んだ範囲（`START_COMMIT`・`LAST_COMMIT`）。修正担当が終わった直後に保存し、
# 結果を読み込めば修正の記録へ移す。残っていれば、その間で止まった。`FOR_TESTS` はテストの修正の起動か（#4912）
FIX_RANGE = "fix_range"
FOR_TESTS = "for_tests"
# 前回の結果を返せる判定
_REUSABLE = fin.REVIEWED
# 途中で止まったラウンドの判定
_STOPPED = (fin.ERROR, fin.INCOMPLETE_REVIEWERS)


class Start(enum.Enum):
    """起動の扱い。"""

    PENDING = "pending"  # 判定待ちのラウンドのやり直し
    FIRST = "first"  # 最初の起動
    REUSE = "reuse"  # 相手役を起動せずに前回の結果を返す
    REJECTED = "rejected"  # 変更要求の後の掛け直し
    RERUN = "rerun"  # 終わった後の掛け直し
    RESUME = "resume"  # 途中で止まった後の再開


class PreFix(enum.Enum):
    """修正の前の判定。"""

    STOP = "stop"  # 修正担当を起動せずに止まる
    FIX = "fix"  # 修正担当が直す
    TEST = "test"  # 修正担当を起動せずにテストへ進む


class Change(enum.Enum):
    """ラウンドに入った変更（ラウンドの終わり方の判定に渡す。#5120）。"""

    NONE = "none"  # 修正のコミットも、相手役が確かめ直すものも無い（全件を見送った・直すものが無かった）
    RECHECK = "recheck"  # 修正のコミットは無いが、確かめ直すものが残る（未解決の指摘・コミットの無い「直した」・CI の失敗）
    FIX = "fix"  # 相手役がまだ読んでいない指摘かテストの修正のコミットがある（責了の判定の対象）


class Slot(NamedTuple):
    """次に回すラウンド。"""

    round: int
    kind: str
    extended: Optional[str]
    last: bool

    def record(self) -> dict[str, Any]:
        """ラウンドの記録に書くキー。"""
        return {KIND: self.kind, LAST: self.last, **({EXTENDED: self.extended} if self.extended else {})}


class Counts(NamedTuple):
    """計画に渡す数。`max_rounds` は `--max-rounds`、`reserve` は予備延長枠の基本の大きさ（`RunConfig.extension_rounds`。#5120）、`rejections` は
    `--gate-rejections` の値（省略は 0）、`recorded_rejections` は状態の `gate_rejections`（無ければ 0）。"""

    max_rounds: int
    reserve: int
    rejections: int
    recorded_rejections: int


class RoundPlan(NamedTuple):
    """PR を通した数。`normal` は `--max-rounds`、`reserve` は予備延長枠の大きさ、`rejections` は状態へ書く変更要求の回数。
    `stopped_kind`・`stopped_extended` は `RESUME` のときの止まったラウンドの `kind` と `extended`。"""

    start: Start
    normal: int
    reserve: int
    rejections: int
    normal_used: int
    extension_used: int
    stopped_kind: Optional[str] = None
    stopped_extended: Optional[str] = None


def kind_of(row: Mapping[str, Any]) -> str:
    """ラウンドの種類。`kind` を持たないラウンド（11.0.54 までの状態のラウンド）は通常ラウンドに数える。"""
    return EXTENSION if row.get(KIND) == EXTENSION else NORMAL


def pool_of(row: Mapping[str, Any]) -> str:
    """ラウンドを数える区分。`pool` を持たない記録は既定の区分 `""` に数える。"""
    pool = row.get(POOL)
    return pool if isinstance(pool, str) else ""


def in_pool(rounds: Sequence[Mapping[str, Any]], pool: str) -> list[Mapping[str, Any]]:
    """同じ区分のラウンドだけを、並びを保って返す。"""
    return [r for r in rounds if isinstance(r, Mapping) and pool_of(r) == pool]


def _count(rounds: Sequence[Mapping[str, Any]], kind: str) -> int:
    return sum(1 for r in rounds if isinstance(r, Mapping) and kind_of(r) == kind)


def _tests_status(row: Mapping[str, Any]) -> Optional[str]:
    tests = row.get(fin.TESTS)
    return str(tests.get("status")) if isinstance(tests, Mapping) else None


def _start(last: Mapping[str, Any]) -> Start:
    """記録の最後のラウンドから決める起動の扱い（ラウンドの記録があり、判定待ちのラウンドが無いとき）。変更要求の後の掛け直しと前回の結果の再利用は `plan` が先に決める。"""
    verdict = last.get("verdict")
    if verdict in _ENDED:
        return Start.RERUN
    if LAST not in last and verdict == CHANGES_REQUIRED and last.get("fix"):
        # 11.0.54 までの状態から移したラウンドは、上限で終わったのか、次のラウンドの前に止まったのかを見分けられない
        return Start.RERUN
    if verdict == CHANGES_REQUIRED or verdict in _STOPPED or _tests_status(last) == fin.TEST_NOT_RUN:
        return Start.RESUME
    return Start.RERUN


def plan(
    rounds: Sequence[Mapping[str, Any]], pending: Optional[Mapping[str, Any]], counts: Counts, reusable: bool, pool: str = ""
) -> RoundPlan:
    """起動の扱いと、`pool` の区分で数えた数。`pending` は判定待ちのラウンドの記録、`reusable` は前回の結果を返す条件を満たすか。
    前回の結果を返す判定だけは PR 全体の最後のラウンドで決める。判定待ちの記録が `kind` を持たなければ `ValueError`。"""
    if pending is not None and KIND not in pending:
        raise ValueError("判定待ちのラウンドの記録がラウンドの種類（kind）を持たない")
    named = bool(pool)
    # 承認ゲートの変更要求の加算は既定の区分だけに認める（名前付きの区分へは足さない）
    counted = 0 if named else max(counts.rejections, counts.recorded_rejections)
    mine = in_pool(rounds, pool)
    used = (_count(mine, NORMAL), _count(mine, EXTENSION))
    base = RoundPlan(Start.FIRST, counts.max_rounds, counts.reserve + counted, counted, *used)
    if pending is not None:
        return base._replace(start=Start.PENDING)
    if not rounds:
        return base
    whole_last = rounds[-1]
    rejected = not named and counts.rejections > counts.recorded_rejections
    if rejected and mine:
        return base._replace(start=Start.REJECTED)
    if not rejected and reusable and whole_last.get("verdict") in _REUSABLE:
        # 前回の結果を返せるかは区分に関わらず PR 全体の最後のラウンドだけで決める（枠切れの区分の古い判定に左右されない）
        return base._replace(start=Start.REUSE)
    if not mine:
        return base  # 区分に記録が無ければ、変更要求が増えていても通常ラウンドから始める
    last = mine[-1]
    start = _start(last)
    if start is not Start.RESUME:
        return base._replace(start=start)
    extended = last.get(EXTENDED)
    stopped = kind_of(last)
    return base._replace(start=start, stopped_kind=stopped, stopped_extended=extended if stopped == EXTENSION else None)


def required_extension(plan_: RoundPlan) -> int:
    """延長ラウンドを 1 回始めるのに要る `limits.extension_rounds` の値。予備延長枠は設定の値に変更要求の回数を足した大きさなので、
    使用済みの延長ラウンドの数に 1 を足し、足された変更要求の回数を引く（1 より小さければ 1）。"""
    return max(1, plan_.extension_used + 1 - plan_.rejections)


def no_reserve_detail(plan_: RoundPlan, pool: str, ignored: bool = False) -> str:
    """延長ラウンドが要るのに予備延長枠が残らない起動の停止の詳細（#4850 の決定 4）。数は実際に使った区分 `pool` のもの。
    設定を直す操作と続け方を載せる（#5120）。`ignored` は、設定がリンクのため `limits` を読まなかった起動か。"""
    advice = (
        "この区分の上限に達したので止めた。承認ゲートの変更要求の回数は、名前付きの区分の予備延長枠には足さない"
        if pool
        else "承認ゲートの変更要求の後なら --gate-rejections に変更要求の回数を渡して打ち直す"
    )
    pool_prefix = f"区分 {pool} の" if pool else "PR を通した"
    again = "同じ区分を指定して `ndf cross-review run` を再実行する" if pool else "`ndf cross-review run` を再実行する"
    linked = (
        "今回は元の clone の `.ndf` か `review.json` がシンボリックリンクのため `limits` を読んでいない。実体にしてから再実行する。"
        if ignored
        else ""
    )
    return (
        f"{pool_prefix}通常ラウンド {plan_.normal_used} と延長ラウンド {plan_.extension_used}"
        f"（予備延長枠 {plan_.reserve}）を使い切ったので、ラウンドを足さずに人へ戻す。{advice}。"
        f"続けるには、worktree を作った元の clone の `.ndf` の `review.json` で `limits.extension_rounds` を {required_extension(plan_)} 以上にする。{linked}"
        f"設定を直した後の続け方: 工程から始めたレビューは、工程の結果の `routes.retry` を実行し、続けて同じステートマシン ID を指定した "
        f"`ndf progress next <machine_id>` を打つ（工程の打ち直しがレビューのステップを通る場合に限る）。単独で始めたレビューは、{again}"
    )


def first_extend(plan_: RoundPlan, last: Mapping[str, Any]) -> Optional[str]:
    """起動の最初の `next_slot` に渡す延長ラウンドの理由（`next_slot` の事前条件）。止まったラウンドが critical と同じに扱う項目を
    直していれば（修正の記録と `critical_like` を持つ）`critical`。critical の無い修正の後で止まったラウンド（送れなかった・テストの
    途中で止まった）は、止まったラウンドの種類どおりに続ける（`last` だけで critical を直したとみなさない）。"""
    if plan_.start is Start.RERUN:
        return RERUN
    if plan_.start is Start.REJECTED:
        return REJECTED_BY_GATE
    if plan_.start is not Start.RESUME:
        return None
    if fixed_critical(last):
        return CRITICAL_FIXED
    return plan_.stopped_extended if plan_.stopped_kind == EXTENSION else None


def latest_fix(row: Mapping[str, Any]) -> Any:
    """ラウンドの最後の修正の記録（テストの修正があればその最後。無ければ指摘の修正か None）。"""
    tests = row.get(TEST_FIXES)
    return tests[-1] if isinstance(tests, list) and tests else row.get("fix")


def unreviewed_fix(row: Mapping[str, Any]) -> bool:
    """ラウンドに、相手役がまだ読んでいない修正のコミットが残っているか。指摘の修正とテストの修正（`test_fixes`）の、修正担当が
    報告したコミット（`commit`）か実際に送ったコミット（`pushed`）のどれかが、ラウンドの読んだ `head` と違えば残っている。
    報告が空か `head` のままでも、送ったコミットがあれば残っている。HEAD が進まなかったと確かめた修正（`ADVANCED` が偽）は、
    過去の SHA を報告していても残っていない。全件を見送ってコミットが進まず、何も送らなかったラウンドは、
    `fix` の記録を持っても残っていない。延長ラウンドの事前の判定（`reserve_short`）と、ラウンドの終わり方の判定が共有する（#5120）。"""
    fixes = [row.get("fix"), *(row.get(TEST_FIXES) if isinstance(row.get(TEST_FIXES), list) else ())]
    head = row.get("head")
    shas = (fix.get(key) for fix in fixes if isinstance(fix, Mapping) for key in _sha_keys(fix))
    return any(isinstance(sha, str) and sha and sha != head for sha in shas)


def _sha_keys(fix: Mapping[str, Any]) -> tuple[str, ...]:
    """修正の記録のうち、読まれていない修正の根拠にするコミットのキー。HEAD が進まなかったと確かめた記録（`ADVANCED` が偽）は、
    報告のコミット（`commit`）を使わず、送ったコミット（`pushed`）だけを見る（過去の SHA を報告しただけでは修正にしない）。"""
    return ("pushed",) if fix.get(ADVANCED) is False else ("commit", "pushed")


def fixed_critical(row: Mapping[str, Any]) -> bool:
    """ラウンドが critical と同じに扱う項目を修正担当に直させ、その修正を相手役がまだ読んでいないか。"""
    return unreviewed_fix(row) and bool(row.get(CRITICAL_KEY))


def _extension_left(plan_: RoundPlan, done: Sequence[Mapping[str, Any]]) -> int:
    """予備延長枠の残り。`done` の延長ラウンドの数を予備延長枠の大きさから引く。"""
    return plan_.reserve - _count(done, EXTENSION)


def reserve_short(plan_: RoundPlan, done: Sequence[Mapping[str, Any]]) -> bool:
    """区分の最後のラウンド自身にレビュー待ちの critical の修正があり、それを読む延長ラウンドが残らないか。`done` は区分の記録。
    前の修正を読む延長ラウンドで修正が無くテストだけが止まった記録は偽（テストの再開で収束できる）。判定待ちのラウンドの再開は対象外。"""
    if plan_.start is Start.PENDING or not done:
        return False
    return fixed_critical(done[-1]) and _extension_left(plan_, done) <= 0


def next_slot(plan_: RoundPlan, done: Sequence[Mapping[str, Any]], number: int, extend: Optional[str]) -> Optional[Slot]:
    """次のラウンド。回せなければ None。`extend` が `critical` で予備延長枠が残らず、最後のラウンドが critical と同じに扱う項目を
    直した `changes_required` なら、`pre_fix` を通さずに修正担当を起動した誤りとして `ValueError`。"""
    normal_left = plan_.normal - _count(done, NORMAL)
    if extend is None and normal_left > 0:
        return Slot(number, NORMAL, None, normal_left == 1)
    reason = RESUMED if extend is None else extend
    if _extension_left(plan_, done) > 0:
        return Slot(number, EXTENSION, reason, True)
    last = done[-1] if done else {}
    if reason == CRITICAL_FIXED and last.get("verdict") == CHANGES_REQUIRED and fixed_critical(last):
        raise ValueError(f"round {number - 1} で critical を直したが、その修正を読む延長ラウンドが残らない")
    return None


def reserve_left(plan_: RoundPlan, done: Sequence[Mapping[str, Any]], slot: Slot) -> int:
    """この修正を相手役が読む延長ラウンドを、今のラウンドの後にあといくつ回せるか。`done` は今のラウンドを含まない記録。"""
    return _extension_left(plan_, done) - (1 if slot.kind == EXTENSION else 0)


def critical_like(open_: Sequence[Mapping[str, Any]], handed: Sequence[Any]) -> bool:
    """critical と同じに扱う項目（critical・重要度の無いか尺度に無い指摘・まだ決めていない足すべき内容）があるか（決定 3）。"""
    if handed:
        return True
    heaviest = criteria_decide.heaviest()
    return any(criteria_decide.severity_of(row.get("severity")) in (None, heaviest) for row in open_)


def pre_fix(slot: Slot, reserve_left_: int, critical: bool, needs_fix: bool) -> PreFix:
    """修正の前の判定。上から当てる: 1. 最後のラウンドで critical があり予備延長枠が残らない 2. 直すものがある 3. どれも無い。"""
    if slot.last and critical and reserve_left_ <= 0:
        return PreFix.STOP
    if critical or needs_fix:
        return PreFix.FIX
    return PreFix.TEST


def ending(slot: Slot, pre: PreFix, critical: bool, change: Change, tests: str, self_review: bool) -> Optional[str]:
    """ラウンドの終わり方（`finish_decide` の FINALS）か、次へ進むなら None。`change` はラウンドに入った変更（`Change`）、`tests` は
    ラウンドテストの `status`、`self_review` は修正担当が自己レビューを書いたか。最後のラウンドで critical の無い修正が入れば責了
    （`signed_off`）で、自己レビューが無ければ `errored`（設計文書「最後のラウンドと責了」の表。#4850 の決定 3・不変条件 I4）。
    修正のコミットは無いが確かめ直すものが残れば（`Change.RECHECK`）、収束にも責了にもせず次へ進む（#5120）。"""
    if pre is PreFix.STOP:
        return fin.MAX_ROUNDS
    if tests == fin.TEST_FAILURE:
        return fin.TEST_FAILED
    if change is Change.NONE:
        return fin.CONVERGED
    if change is Change.RECHECK or not slot.last or critical:
        return None
    return fin.SIGNED_OFF if self_review else fin.ERROR


def tests_resume(last: Mapping[str, Any], head: str, same_conditions: bool) -> bool:
    """止まったラウンドテストから続けるか（最後のラウンドがテストを実行できずに止まり、今の HEAD がそのテストの HEAD で、
    レビューの条件も同じ）。"""
    tests = last.get(fin.TESTS)
    if last.get("verdict") != fin.ERROR or not isinstance(tests, Mapping) or tests.get("status") != fin.TEST_NOT_RUN:
        return False
    return tests.get("head") == head and same_conditions


def resumed_slot(last: Mapping[str, Any]) -> Slot:
    """記録済みのラウンドをそのままやり直すときの番号・種類（判定待ちのラウンドのやり直しと、止まったテストからの再開）。"""
    extended = last.get(EXTENDED)
    number = last.get("round")
    return Slot(number if type(number) is int else 0, kind_of(last), extended if isinstance(extended, str) else None, bool(last.get(LAST)))


def normalize_legacy(rounds: list[dict[str, Any]], pending: Optional[dict[str, Any]], max_rounds: int) -> None:
    """11.0.54 までの状態を、旧い規則で回った通常ラウンドの並びにする（その場で書き換える。`last` はラウンドに書かない）。
    判定待ちの記録は、先行するラウンドの数と `max_rounds` から種類と最後のラウンドかを決める（決定 13 の「正規化」の表）。"""
    for row in rounds:
        row[KIND] = NORMAL
    if pending is None:
        return
    done = len(rounds)
    if done >= max_rounds:
        pending.update({KIND: EXTENSION, EXTENDED: RESUMED, LAST: True})
        return
    pending[KIND] = NORMAL
    if done == max_rounds - 1:
        pending[LAST] = True
