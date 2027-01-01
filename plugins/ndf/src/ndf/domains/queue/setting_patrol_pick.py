"""設定の見回りが、この回に出す質問と Issue を選ぶ（#7950。設計は issues/7718/design.md の「1 回に出す量」）。

見つけたこと・キーの状態・「NDF の設定を行うか」への回答・開いている Issue と質問は、呼び手が `Given` で渡す。ここは何も読み書きせず、AI も
呼ばない。同じキーは、リポジトリの質問・Issue のどちらか片方にだけ向かう。
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from enum import Enum, auto
from functools import cached_property
from itertools import groupby
from typing import NamedTuple, Optional

from ndf.contracts import limits
from ndf.core import setting_decisions as core
from ndf.core import setting_questions, settings
from ndf.core.approval_route import PHASE
from ndf.domains.ask.setting_choice import GAPS, GIVEN, SETUP
from ndf.domains.settings import survey

# Issue 1 件に載せるキーの上限。決めていないキーがこれを超えたら「NDF の設定を行うか」を聞く
ISSUE_LIMIT = "queue.setting-issue"
ASKS_LIMIT = "queue.setting-asks"
BUNDLE_LIMIT = "queue.setting-bundle"
# 質問の表のどの質問にも属さないもの（外したキー・知らないキーなど）を、直すかの質問
REPAIR = "repair"
# 選ぶ順。小さいほど先
_STALE = (survey.OLD_KEY, survey.GONE_KEY, survey.UNKNOWN_KEY, survey.INVALID)
_MISSED = (survey.UNFINISHED, survey.UNDECIDED)
RANKS = {
    survey.MISMATCH: 0,
    **dict.fromkeys(_STALE, 1),
    **dict.fromkeys((survey.UNRECORDED, survey.REVIEW), 2),
    **dict.fromkeys(_MISSED, 3),
}
_LAST = max(RANKS.values())
# 「行わない」の後も知らせるもの
_TOLD_WHEN_STOPPED = (survey.MISMATCH, *_STALE)
# 直すには、今の値を変えるもの
_CHANGES = (survey.MISMATCH, survey.INVALID)
# キーの多い質問「費用と速さ」は、モデルと考える深さのキー（名前の最後がこのどれか）と、ほかに分けて Issue に載せる
_SPLIT, _MODEL_NAMES = "speed", ("model", "effort")


class Setup(Enum):
    """「NDF の設定を行うか」への回答。`STARTED` は「行う」の回答を受けた回だけ、`WITHDRAWN` は取り下げか、どちらでもない文での回答。"""

    UNASKED = auto()
    STARTED = auto()
    YES = auto()
    NO = auto()
    WITHDRAWN = auto()

    @property
    def stopped(self) -> bool:
        return self in (Setup.NO, Setup.WITHDRAWN)


class OpenAsk(NamedTuple):
    """回答を待つ設定の質問。`question` は質問の表の ID か `SETUP`・`GAPS`・`GIVEN`・`REPAIR`、`bundled` は「行う」の回にまとめて出したか。"""

    question: str
    keys: Collection[str]
    bundled: bool = False


class Ask(NamedTuple):
    """出す質問 1 件。`decider` が `ai` なら、PC と個人の設定の AI が決めるキーで、人へ出さずに AI の呼び出し 1 回で決める。"""

    question: str
    keys: tuple[str, ...]
    findings: tuple[survey.Finding, ...]
    decider: str = core.HUMAN


class Issue(NamedTuple):
    """作る Issue 1 件に載せるキーと、見つけたこと。"""

    keys: tuple[str, ...]
    findings: tuple[survey.Finding, ...]


class Picked(NamedTuple):
    """この回に出すもの。"""

    asks: tuple[Ask, ...] = ()
    issue: Optional[Issue] = None


@dataclass(frozen=True)
class Given:
    """選ぶ材料。どれも呼び手が読んで渡す。

    `findings` は設定の調べの結果、`states` はキーごとの状態。`issue_keys` は開いている設定の Issue に載ったキー（Issue が無ければ None）。
    `answered` は、人の回答から値が決まり、まだ書いていないキー（「行わない」の後に「直す」と回答したキーも）。`gaps` は、人へ 1 回だけまとめて
    聞き直すキー（回答から値が決まらなかったキーと、記録なしで閉じた Issue に載っていたキー）。`resting` は、質問が回答なしで取り下げられたか
    値が決まらず、そのときから前提の変わっていないキー（PC と個人の、AI が値を決められなかったキーも）。"""

    findings: Sequence[survey.Finding]
    states: Sequence[core.Judged]
    setup: Setup = Setup.UNASKED
    asks: Sequence[OpenAsk] = ()
    issue_keys: Optional[Collection[str]] = None
    answered: Sequence[str] = ()
    gaps: Collection[str] = ()
    resting: Collection[str] = ()

    @cached_property
    def by_key(self) -> dict[str, core.Judged]:
        return {one.key: one for one in self.states}

    @cached_property
    def waiting_keys(self) -> set[str]:
        return {key for ask in self.asks for key in ask.keys}

    @cached_property
    def waiting(self) -> list[OpenAsk]:
        """上限に数える、回答待ちの質問。会話で人が指定した値の質問は数えない。"""
        return [ask for ask in self.asks if ask.question != GIVEN]

    @cached_property
    def waiting_questions(self) -> set[str]:
        return {ask.question for ask in self.waiting}

    @cached_property
    def taken(self) -> set[str]:
        """もう質問か Issue に載ったか、回答で値が決まったキー。"""
        return {*self.waiting_keys, *(() if self.issue_keys is None else self.issue_keys), *self.answered}


class _Spot(NamedTuple):
    """キー 1 つと、それについて見つけたこと。`asked` は、Issue でなく質問へ向かうか。"""

    key: str
    findings: tuple[survey.Finding, ...]
    rank: int
    question: str
    decider: str
    personal: bool

    @property
    def asked(self) -> bool:
        return self.personal or self.decider == core.HUMAN


def pick_round(given: Given) -> Picked:
    """この回に出す質問と Issue。残りは、次の回に同じ材料を読み直して選ぶ。"""
    if any(ask.question == SETUP for ask in given.asks):
        return Picked()
    if given.setup is Setup.UNASKED and _undecided_in_repo(given.states) > limits.value(ISSUE_LIMIT, "count"):
        return Picked((Ask(SETUP, (), ()),))
    spots = _open_spots(given)
    asks = _pick_asks(given, spots)
    return Picked(asks, _pick_issue(given, spots, {ask.question for ask in (*given.asks, *asks)}))


def faults_of(given: Given) -> tuple[survey.Finding, ...]:
    """「行わない」の後も知らせるもの（食い違い・値の誤り・古いキー）。質問を出さないサブリポジトリで、オーガナイザーへ渡す。"""
    return _findings_of(_open_spots(replace(given, setup=Setup.NO)))


def _undecided_in_repo(states: Iterable[core.Judged]) -> int:
    return sum(one.state == core.UNDECIDED and not is_personal(one.key) for one in states)


def is_personal(key: str) -> bool:
    """PC か個人の設定に置くキーか。旧いキーのように、もう設定のキーでない名前は、リポジトリのものとみなす。"""
    return key in settings.definitions() and core.record_home(settings.definition(key)) != settings.REPO


# --- 見つけたことの向かう先 ---


def _open_spots(given: Given) -> list[_Spot]:
    """選ぶ候補（選ぶ順）。"""
    found: dict[str, list[survey.Finding]] = {}
    for finding in given.findings:
        for key in _open_keys(given, finding):
            found.setdefault(key, []).append(finding)
    return sorted((_spot_of(given, key, tuple(rows)) for key, rows in found.items()), key=_pick_order)


def _open_keys(given: Given, finding: survey.Finding) -> list[str]:
    """見つけたことのうち、決め直すキー。もう決めてあるキーは、開発の状況と食い違うときだけ決め直す。"""
    if given.setup.stopped and finding.kind not in _TOLD_WHEN_STOPPED:
        return []
    decided = {key for key in finding.keys if key in given.by_key and given.by_key[key].state == core.DECIDED}
    return [key for key in finding.keys if finding.kind == survey.MISMATCH or key not in decided]


def _spot_of(given: Given, key: str, findings: tuple[survey.Finding, ...]) -> _Spot:
    one = given.by_key[key] if key in given.by_key else None
    owners = setting_questions.owning_questions(key, setting_questions.question_table().values()) if one is not None else []
    return _Spot(
        key,
        findings,
        min(RANKS[finding.kind] for finding in findings),
        GAPS if key in given.gaps else next(iter(owners), REPAIR),
        core.HUMAN if given.setup.stopped or key in given.gaps or _needs_human(one, {f.kind for f in findings}) else core.AI,
        is_personal(key),
    )


def _needs_human(one: Optional[core.Judged], kinds: Collection[str]) -> bool:
    """人に聞くか。設定のキーでない名前（`one` が None）は、書いてあるものを消すか直すときに聞く。"""
    if one is None:
        return not {survey.GONE_KEY, survey.UNKNOWN_KEY, survey.INVALID}.isdisjoint(kinds)
    after = one.now if set(_CHANGES).isdisjoint(kinds) else core.Value(False, None)
    return core.ai_refusal(settings.definition(one.key), after, core.Prior(one.now, one.row, True), [one.row]) is not None


def _pick_order(spot: _Spot) -> tuple[int, bool, int, bool]:
    """選ぶ順: 見つけたことの種類、守りに関わるもの（人が決めるキー）、質問の表の順、モデルと考える深さ。"""
    questions = list(setting_questions.question_table())
    guarding = spot.key in settings.definitions() and core.decider_of(settings.definition(spot.key)) == core.HUMAN
    place = questions.index(spot.question) if spot.question in questions else len(questions)
    other = spot.question == _SPLIT and spot.key.rpartition(".")[2] not in _MODEL_NAMES
    return spot.rank, not guarding, place, other


def _findings_of(spots: Iterable[_Spot]) -> tuple[survey.Finding, ...]:
    """重ねずに並べた、見つけたこと。"""
    found: list[survey.Finding] = []
    for spot in spots:
        found += [finding for finding in spot.findings if finding not in found]
    return tuple(found)


# --- 質問 ---


def _pick_asks(given: Given, spots: Sequence[_Spot]) -> tuple[Ask, ...]:
    if any(ask.bundled for ask in given.asks):
        return ()
    free = _askable(given, spots)
    if given.setup is Setup.STARTED:
        table = setting_questions.question_table()
        return _asks_by_question(spot for spot in free if spot.question in table and not spot.personal)[
            : int(limits.value(BUNDLE_LIMIT, "count"))
        ]
    if len(given.waiting) >= limits.value(ASKS_LIMIT, "pending"):
        return ()
    return _asks_by_question(free)[: int(limits.value(ASKS_LIMIT, "count"))]


def _askable(given: Given, spots: Sequence[_Spot]) -> list[_Spot]:
    """今出せる質問のキー。PC と個人の決め忘れは、リポジトリの質問の回答がそろってから出す。"""
    left = _unasked(given, spots)
    personal = {name for name, question in setting_questions.question_table().items() if question["kind"] == "personal"}
    repo_left = any(not spot.personal for spot in left) or not given.waiting_questions <= personal
    if given.waiting_questions:
        left = [spot for spot in left if spot.question != GAPS]
    return [spot for spot in left if not (repo_left and spot.personal and spot.rank == _LAST)]


def _unasked(given: Given, spots: Sequence[_Spot]) -> list[_Spot]:
    """質問へ向かうキーのうち、まだ質問に出しておらず、取り下げられたままでもないもの。"""
    return [
        spot
        for spot in spots
        if spot.asked
        and spot.key not in given.taken
        and spot.question not in given.waiting_questions
        and not ((spot.personal or spot.decider == core.HUMAN) and spot.key in given.resting)
    ]


def _asks_by_question(spots: Iterable[_Spot]) -> tuple[Ask, ...]:
    """同じ質問のキーを 1 件にまとめる。順は、質問ごとにいちばん先のキーの順。"""
    groups: dict[tuple[str, str], list[_Spot]] = {}
    for spot in spots:
        groups.setdefault((spot.question, spot.decider), []).append(spot)
    return tuple(Ask(name, tuple(s.key for s in rows), _findings_of(rows), decider) for (name, decider), rows in groups.items())


# --- Issue ---


def _pick_issue(given: Given, spots: Sequence[_Spot], asked: Collection[str]) -> Optional[Issue]:
    """`asked` は、回答待ちの質問とこの回に出す質問。属するキーは、回答を材料に決めるので、まだ載せない。"""
    if given.issue_keys is not None:
        return None
    # 段階の回答は、調べの側が同じ Issue に足すので 1 個分を空ける
    limit = int(limits.value(ISSUE_LIMIT, "count")) - (PHASE in given.answered)
    keys = _keys_up_to_limit(_issue_chunks(given, spots, asked), limit)
    findings = (*_findings_of(spot for spot in spots if spot.key in keys), *_keyless(given))
    return Issue(tuple(keys), findings) if keys or findings else None


def _issue_chunks(given: Given, spots: Sequence[_Spot], asked: Collection[str]) -> Iterator[list[str]]:
    """Issue に載せるキーのまとまり（載せる順）。回答で値が決まったキーが先で、AI が決めるキーは選ぶ順の同じものを 1 つにまとめる。"""
    # 段階の回答は調べの側が足し、PC と個人の値は PR を使わない
    yield [key for key in given.answered if key != PHASE and not is_personal(key)]
    free = [spot for spot in spots if not spot.asked and spot.key not in given.taken and spot.question not in asked]
    for _, rows in groupby(free, key=_pick_order):
        yield [spot.key for spot in rows]


def _keys_up_to_limit(chunks: Iterable[Sequence[str]], limit: int) -> list[str]:
    """まとまりを分けずに、上限まで順に詰めたキー。後のまとまりが先のものを追い越さないよう、入りきらない所で止める。"""
    keys: list[str] = []
    for chunk in chunks:
        if keys and len(keys) + len(chunk) > limit:
            break
        keys += chunk[:limit]
    return keys


def _keyless(given: Given) -> list[survey.Finding]:
    """決めるキーの残っていない、途中で終わった設定（対応の項目など）。外したキーが残る間は、その質問の回答を先に待つ。"""
    if given.setup.stopped or any(finding.kind == survey.GONE_KEY for finding in given.findings):
        return []
    return [finding for finding in given.findings if finding.kind == survey.UNFINISHED and not _open_keys(given, finding)]
