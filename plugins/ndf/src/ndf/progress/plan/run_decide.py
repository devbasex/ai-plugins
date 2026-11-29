"""計画を進める耐久ワークフローの判断（#3097）。DB も DBOS も読まない純粋な関数である。

耐久ワークフロー（`ndf.progress.plan.run`）は、計画とレーンのステートマシンを読んだ写し（`Observe` の結果）を
この判断へ渡し、次の手を 1 つ受ける。手は 5 つある。

- `Observe`: 計画とレーンのステートマシンを読み直す
- `Launch`: 止まっているレーンの conductor を起動する。`cancel` があれば、止めた計画で実行中のスプリントを
  中止させる入力で起動する。`resume` があれば、回答が載った後に next が打たれていない実行中の行（3346-5）を、
  回答の後の `ndf progress next` を打つ入力で起動する。耐久ワークフローは conductor へメッセージを送らず、起動するだけである。
  `halt` なら起動せずに、最後の行が終わったレーンのまだ動いているラッパーを止める（#3173）。`goal` があれば、認証の
  失敗で `/goal` が外れた（判定が `stalled`）レーンを、`/goal` を入れ直してそのスプリントを続ける入力で再起動する（#3243）
- `Complete`: 全レーンの行が終わり、回答していないリクエストが無いので計画を完了にする（I16）
- `Report`: 起動できなかったレーンと、止まったレーン（生死の判定が `stalled`・`ended`・`idle_conductor`。`ndf.progress.lane.liveness`）を、
  計画のステートマシンのリクエスト（`request_opened`）としてオーガナイザーへ知らせる
- `Withdraw`: 止まりを知らせたリクエストのうち、レーンが動き出した（判定が止まりでなくなった）ものを閉じる（#2585）
- `Sleep`: 次に読み直すまで待つ

回答の後の再起動のキーは回答の事象の番号を含む。同じ回答では 1 回だけ起動し、次の回答が載れば新しいキーで起動する。

同じ読み直しの間に同じレーンの行を 2 回起動しない。起動したレーンの行は、行が実行中になるか終わるまで
再起動しない（`launched`）。ただし起動してから期限（`Policy.up` の秒）までに行が実行中にならなければ
（conductor が `row start` に着く前に落ちた・`row start` が断った など）、起動の失敗の 1 回として数える。
起動の失敗は読み直すたびに打ち直し、回数が尽きたら（打ち直しても起動できない失敗 `final` ならその場で）`failed` に
残し、`Report` で計画のステートマシンへ書いて `ndf lanes wait` に届ける（知らせる前の起動は `unreported`）。オーガナイザーが
そのリクエストを閉じたら（写しの `reported` から消えたら）、打ち直せば起動できる失敗は `failed` と回数から外して起動の候補へ
戻す。`final` の失敗は打ち直しても同じ失敗になるので `failed` に残し、行が動くか中止されるまで起動しない。

止まりの知らせのキーはレーン・行・判定の種類から作り（`liveness.notice_key`）、同じキーでは 1 回だけ知らせる（`noticed`）。
動いている行の続き（回答の後の next・`/goal` の入れ直し）を起動した直後の読み直しでは、ラッパーの一覧に前の起動の
止まった姿が残りうるので、その行の止まりを知らせない（#2629）。次の読み直しでも止まっていれば知らせる。
承認ゲートや質問の回答を待つ行は判定が止まりにならないので知らせない。止まりの知らせには、最後に動いた時刻と、
その行の起動の試みの回数と最後の結果（`history`）を載せる（#2585）。止まりは経過の秒でなく状態で決めるので、
再起動が失敗していた時間を数えない。知らせた後にレーンが動き出せば（判定を読めた読み直しで、そのキーの止まりが
消えたら）リクエストを閉じ（`Withdraw`）、同じキーがまた止まりになれば知らせ直す。

行を始める起動がマシン全体のプランの本数の上限で待たされた（結果に `waiting` を持つ。#2999）ときは、起動の失敗に
数えず、その読み直しでは打ち直さない。次の読み直しで数え直して起動する。

認証の失敗で `/goal` が外れたレーン（`stalled`）は、子を起動するアカウントが使えれば（写しの `relaunch`）止まりとして
知らせずに `/goal` を入れ直して再起動する（#3243）。同じスプリントで再起動できるのは `Policy.attempts` 回までで、
尽きたら（または再起動の起動が尽きたら）止まりとして知らせる。アカウントが使えなければ写しに載らず、知らせる。

区切りで止めた計画（`paused`）では次の行を起動しない。実行中の行は終わりまで流すので、回答の後の再起動は
続ける。実行中の行が無くなれば `paused` で終える。起動できなかった起動は、計画が再開してから知らせる。実行中の行の
生死は止める前と同じに判定し、止まり（`lane_stalled`）は止めた計画でも知らせ、動き出したら閉じる（`WATCHED_STATES`。
知らせないと実行中の行が残り続け、`paused` で終われない）。

止めた計画のステートマシンは終わっていてリクエストを書けないので、中止の起動が尽きても `Report` を打たない。実行中の行の中止を
すべて起動できなくなったら、`failed` と `errors` を載せて `cancel_failed` で終える。

最後の行が終わった（未着手と実行中の行が無い）レーンのラッパーがまだ動いていれば、止める（`halt`。#3173）。計画を
完了にする前と、耐久ワークフローを終える前にも先に止める。止める手も起動と同じに回数を数え、尽きたら（計画が動いて
いれば）`halt_failed` のリクエストで知らせ、打ち直さない（オーガナイザーが手で止めてリクエストを閉じれば、計画は完了できる）。
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timezone
from typing import Any, NamedTuple, Optional, Union

from ndf.core import loop

# 計画の状態（コントラクト progress.json の table_states.plan）は、レーンの行の状態と同じ語の定数を使う
from ndf.progress.lane.types import CANCELLED, COMPLETED, PAUSED, RUNNING

# 耐久ワークフローの終わりの語
OUTCOME_COMPLETED, OUTCOME_STOPPED, OUTCOME_CANCEL_FAILED = "completed", "stopped", "cancel_failed"
# 区切りで止めた計画の終わりは、計画の状態と同じ語にする
OUTCOME_PAUSED = PAUSED
# 終えた後に同じ計画で打ち直したら、次の番号の ID で新しく始める終わり（中止を試し直す・再開した計画を続ける）
OUTCOMES_RESTARTABLE = (OUTCOME_CANCEL_FAILED, OUTCOME_PAUSED)


@dataclass(frozen=True)
class Observe:
    """計画とレーンのステートマシンを読み直す手。`spent` は `/goal` の再起動を使い切ったスプリントの ID で、読み直しは
    そのレーンのためにアカウントを確かめない（尽きた後も毎周 `ndf relay account show` を打たない）。"""

    spent: tuple[str, ...] = ()


# `/goal` を入れ直す再起動のキーの接頭辞（キーは `goal:<スプリントの ID>`）
GOAL_PREFIX = "goal:"
NEXT_PREFIX = "next:"


@dataclass(frozen=True)
class Launch:
    """レーン `lane` の conductor を、行 `row` を始める入力で起動する手。`cancel` があればそのスプリントを中止する入力、
    `resume` があればそのスプリントへ回答の後の next を打つ入力（`seq` は回答の事象の番号）で起動する。

    `due` は、この手を作った読み直しで、耐久ワークフローが続きの起動を打つ（打ち直す）レーンの名前（`continuing`）である。起動の許可が
    上限の待ちの内訳を書くときに、起動を決める側と同じ規則で「続きの起動が予定されている」レーンを見分けるために渡す（#4575 の決定 6）。
    `spent` は、続きの起動が打ち直しの回数を使い切ったか打ち直しても起動できない失敗になったレーンの名前（`exhausted`）で、続きの
    入力がまだ届いていない。中止した計画では、この耐久ワークフローの間は中止を打ち直さない。上限の待ちの内訳で、中止を打ち直さない
    レーンと、登録簿に別の席が残るレーンを見分けるために渡す。`final` は `spent` のうち、打ち直しても起動できない失敗（`RunState.final`）で
    止まったレーンの名前で、リクエストを閉じても打ち直されない。上限の待ちの理由で、閉じる案内と再開の指示の案内を分けるために渡す。
    `keys` は `spent` のレーンの（レーン, 使い切った起動のキー）で、上限の待ちの理由に、閉じるリクエストを特定する起動のキーと
    リクエストの ID を載せるために渡す。同じレーンに古い `/goal` の失敗と今の next の失敗のリクエストが並んでも取り違えないためである。
    `pending` は `keys` のキーのうち、今回の失敗の知らせをまだ書いていない（`RunState.unreported` にある）もので、同じキーの過去の
    閉じたリクエストを今回の失敗のリクエストとして案内しないために渡す。どれも手の同一性（比較とキー）には含めない。"""

    lane: str
    row: str
    cancel: Optional[str] = None
    resume: Optional[str] = None
    seq: int = 0
    halt: bool = False
    goal: Optional[str] = None
    due: tuple[str, ...] = field(default=(), compare=False)
    spent: tuple[str, ...] = field(default=(), compare=False)
    final: tuple[str, ...] = field(default=(), compare=False)
    keys: tuple[tuple[str, str], ...] = field(default=(), compare=False)
    pending: tuple[str, ...] = field(default=(), compare=False)

    @property
    def key(self) -> str:
        if self.halt:
            return f"halt:{self.lane}/{self.row}"
        if self.goal:
            return f"{GOAL_PREFIX}{self.goal}"
        if self.cancel:
            return f"cancel:{self.cancel}"
        if self.resume:
            return f"{NEXT_PREFIX}{self.resume}:{self.seq}"
        return f"{self.lane}/{self.row}"

    @property
    def continues(self) -> bool:
        """動いているレーンの続き（中止・回答の後の next・/goal の入れ直し）か。行を始める起動ではない。"""
        return any((self.cancel, self.resume, self.goal))


@dataclass(frozen=True)
class Complete:
    """計画を完了にする手。"""


# 計画のステートマシンのリクエストの中身の kind: 起動できなかったレーン・止まったレーン・終わったのにラッパーを止められないレーン
LAUNCH_FAILED, LANE_STALLED, HALT_FAILED = "launch_failed", "lane_stalled", "halt_failed"


@dataclass(frozen=True)
class Report:
    """レーン `lane` の知らせ `key` を、詳細 `detail` を添えてオーガナイザーへ知らせる手。`kind` はリクエストの中身の種類。"""

    lane: str
    key: str
    detail: str
    kind: str = LAUNCH_FAILED
    # リクエストの中身へ足す項目（止まりの知らせの最後に動いた時刻・起動の試みの回数と最後の結果。#2585）
    facts: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True)
class Withdraw:
    """止まりを知らせたリクエスト `request`（知らせのキー `key`）を、レーン `lane` が動き出したので閉じる手（#2585）。"""

    lane: str
    request: str
    key: str


@dataclass(frozen=True)
class Sleep:
    """`seconds` 秒待つ手。"""

    seconds: float


Act = Union[Observe, Launch, Complete, Report, Withdraw, Sleep]


@dataclass(frozen=True)
class Done:
    """手の結果。`Observe` は写し（`snapshot` の形）、`Launch` は `{"ok": 真偽, "detail": 文}`（打ち直しても起動できない
    失敗は `"final": True` を持つ）、`Complete` は真偽、`Report` は開いたリクエストのキー（計画が終わっていて書けなければ None）、
    `Withdraw` は閉じたら真（計画が動いていないかリクエストが既に閉じていれば None）。"""

    act: Act
    value: Any = None


@dataclass(frozen=True)
class Policy:
    """読み直しの間隔の秒と、レーン 1 つの起動を打つ回数（最初の 1 回を含む）。"""

    poll: float
    attempts: int
    # 起動してから行が実行中になるまでを待つ秒。越えたら起動の失敗の 1 回として数える
    up: float = float("inf")


@dataclass(frozen=True)
class Snapshot:
    """`Observe` の結果の写し（判断の内側で読む形）。耐久の記録との境界では `as_dict` の辞書（`snapshot` の形）にする。
    項目の並びは辞書のキーの並びと同じで、値は JSON にできるリストのまま持つ。"""

    state: str
    complete: bool
    wakeable: list[Any]
    running: list[Any]
    reported: list[Any]
    # 回答の後の再起動（3346-5）より前のバージョンが記録した写しには無いので、空で補って読む
    answered: list[Any] = field(default_factory=list)
    stalls: list[Any] = field(default_factory=list)
    unknown: list[Any] = field(default_factory=list)
    judged: bool = False
    relaunch: list[Any] = field(default_factory=list)
    stall_requests: list[Any] = field(default_factory=list)
    halts: list[Any] = field(default_factory=list)

    @classmethod
    def of(cls, doc: dict[str, Any]) -> Snapshot:
        """耐久の記録の辞書から写しを作る（知らないキーは読まない）。"""
        return cls(**{f.name: doc[f.name] for f in fields(cls) if f.name in doc})

    def as_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


class LaunchTry(NamedTuple):
    """打った起動の 1 回（レーン, 行, 起動のキー, 起動できたか, 詳細）。タプルのまま持つ。"""

    lane: str
    row: str
    key: str
    ok: bool
    detail: str


class Stall(NamedTuple):
    """コピーの止まり 1 つ（レーン, 知らせのキー, 理由, 最後に動いた時刻, 行, バックグラウンドの作業の数）。コピーでは JSON の list のまま持ち、
    読む所で包む。最後に動いた時刻は ISO 8601 の文字列か UNIX 時刻の数。バックグラウンドの作業の数の既定の None は、#4036 の前に書かれた
    5 つの組のコピーを読み直しの途中で包むためである。"""

    lane: str
    key: str
    reason: str
    moved: Optional[str | float]
    row: str
    background: Optional[int] = None


@dataclass(frozen=True)
class RunState:
    """判断の状態。`launched` は起動して行の始まりを待つ起動、`waits` は起動してから読み直した回数、
    `started` は起動できた起動のすべて、`tried` は今の読み直しで打った起動、`attempts` は失敗した起動の回数、
    `final` は打ち直しても起動できない失敗、`unreported` はまだ知らせていない知らせ、
    `reported` はリクエストで知らせた起動、`noticed` は知らせると決めた止まりのキー、`history` は打った起動の
    （レーン, 行, 起動のキー, 起動できたか, 詳細）の並び（止まりの知らせに試みの回数と最後の結果を載せる）。"""

    snapshot: Optional[Snapshot] = None
    launched: tuple[str, ...] = ()
    waits: tuple[tuple[str, int], ...] = ()
    started: tuple[str, ...] = ()
    tried: tuple[str, ...] = ()
    attempts: tuple[tuple[str, int], ...] = ()
    failed: tuple[str, ...] = ()
    final: tuple[str, ...] = ()
    unreported: tuple[Report, ...] = ()
    reported: tuple[str, ...] = ()
    noticed: tuple[str, ...] = ()
    history: tuple[LaunchTry, ...] = ()
    outcome: Optional[str] = None
    errors: tuple[str, ...] = field(default=())

    def count(self, key: str) -> int:
        return next((n for k, n in self.attempts if k == key), 0)

    def as_result(self) -> dict[str, Any]:
        return {"outcome": self.outcome, "launched": list(self.started), "failed": list(self.failed), "errors": list(self.errors)}


def snapshot(
    state: str,
    complete: bool,
    wakeable: list[tuple[str, str]],
    running: list[tuple[str, str, str]],
    reported: Sequence[str] = (),
    answered: Sequence[tuple[str, str, str, int]] = (),
) -> dict[str, Any]:
    """`Observe` の結果の形（耐久の記録へ書くので JSON にできる値だけにする）。`running` は（レーン, 行, スプリントの ID）、
    `reported` は計画のステートマシンに開いている、起動できなかった知らせのリクエストの起動のキー、`answered` は回答が載った後に next が
    打たれていない実行中の行の（レーン, 行, スプリントの ID, 回答の事象の番号）。止まったレーンは空で、`with_stalls` が、
    開いている止まりの知らせのリクエストは `with_stall_requests` が載せる。"""
    return Snapshot(
        state=state,
        complete=complete,
        wakeable=[list(w) for w in wakeable],
        running=[list(r) for r in running],
        reported=list(reported),
        answered=[list(a) for a in answered],
    ).as_dict()


def with_stalls(
    snap: dict[str, Any],
    stalls: Sequence[Sequence[Any]],
    unknown: Sequence[str] = (),
    judged: bool = True,
    relaunch: Sequence[tuple[str, str, str]] = (),
) -> dict[str, Any]:
    """コピーへ生死の判定を載せる。`stalls` は止まったレーンの（レーン, 知らせのキー, 理由, 最後に動いた時刻, 行, バックグラウンドの作業の数）、
    `unknown` は判定が unknown のレーン、`judged` はこの読み直しで判定したか（判定しなければリクエストを閉じない）、
    `relaunch` は `/goal` を入れ直して再起動できる（アカウントが使える）止まったレーンの（レーン, 行, スプリントの ID）。"""
    judged_part = {"unknown": list(unknown), "judged": judged, "relaunch": [list(r) for r in relaunch]}
    return replace(Snapshot.of(snap), stalls=[list(t) for t in stalls], **judged_part).as_dict()


def with_stall_requests(snap: dict[str, Any], requests: Sequence[tuple[str, str, str]]) -> dict[str, Any]:
    """写しへ、開いている止まりの知らせのリクエストの（リクエストのキー, レーン, 知らせのキー）を載せる（#2585）。"""
    return replace(Snapshot.of(snap), stall_requests=[list(r) for r in requests]).as_dict()


def with_halts(snap: dict[str, Any], halts: Sequence[tuple[str, str]]) -> dict[str, Any]:
    """写しへ、最後の行が終わったのにラッパーが動いているレーンの（レーン, 最後の行）を載せる（#3173）。"""
    return replace(Snapshot.of(snap), halts=[list(h) for h in halts]).as_dict()


def _skip(state: RunState) -> set[str]:
    return set(state.launched) | set(state.tried) | set(state.failed)


def _snap(state: RunState) -> Snapshot:
    if state.snapshot is None:
        raise TypeError("読み直しの前に写しを使った（判断の誤り）")
    return state.snapshot


def _launches(snap: Snapshot) -> list[Launch]:
    """写しから作る起動の手。終わったレーンのラッパーを止める手・起動できる行を始める手・回答の後の next を打たせる手・
    実行中のスプリントを中止させる手（それぞれ計画の並びの順）。"""
    starts = [Launch(lane, row) for lane, row in snap.wakeable]
    resumes = [Launch(lane, row, resume=sid, seq=seq) for lane, row, sid, seq in snap.answered]
    halts = [Launch(lane, row, halt=True) for lane, row in snap.halts]
    goals = [Launch(lane, row, goal=sid) for lane, row, sid in snap.relaunch]
    return halts + starts + resumes + goals + [Launch(lane, row, cancel=sid) for lane, row, sid in snap.running]


def _relaunchable(state: RunState, act: Launch, policy: Policy) -> bool:
    """`/goal` を入れ直す再起動が、まだ打てるか（同じスプリントで起動できた回数が `Policy.attempts` 未満で、尽きていない）。"""
    done = sum(1 for h in state.history if h.key == act.key and h.ok)
    return act.key not in state.failed and done < policy.attempts


def _eligible(state: RunState, policy: Policy) -> list[Launch]:
    """計画の状態に合う起動の手（計画の並びの順）。止めた計画では、実行中のスプリントを中止させる手になる。`/goal` の入れ直しは、
    まだ打てるものだけを残す。今の読み直しで打ったかどうかは見ない（`_candidates` が除く）。"""
    snap = _snap(state)
    cancelling = snap.state == CANCELLED
    acts = [a for a in _launches(snap) if a.halt or (a.cancel is not None) == cancelling]
    return [a for a in acts if a.goal is None or _relaunchable(state, a, policy)]


def continuing(state: RunState, eligible: Sequence[Launch]) -> tuple[str, ...]:
    """耐久ワークフローが続きの起動（中止・回答の後の next・/goal の入れ直し）を打つ、または打ち直すレーンの名前（計画の並びの順）。

    `eligible` は `_candidates` が作った計画の状態に合う手（`_eligible`）で、作り直さない（`/goal` の打てる回数を起動の履歴から
    数え直さない）。そこから、打ち直しの回数を使い切った起動と打ち直しても起動できない失敗（`failed`）を除く。使い切った起動は、
    実行中か区切りで止めた計画ではオーガナイザーが「起動に失敗した」のリクエストを閉じるまで打たれず（`_reopen_closed`）、中止した
    計画ではリクエストを書かないので、この耐久ワークフローの間は打たれない（`cancel_failed` で終えた後に `ndf lanes run` を打ち直すと
    試し直す）。どちらも予定に数えない。今の読み直しで打った起動（`tried`）と、起動して行の始まりを待つ起動（`launched`）は残す。
    上限の待ちは失敗に数えないので次の読み直しで打ち直し、起動できた起動はラッパーが動いているためである。起動の許可が上限の待ちの
    内訳を書くときに使う（`Launch.due`）。"""
    failed = set(state.failed)
    return tuple(dict.fromkeys(a.lane for a in eligible if a.continues and a.key not in failed))


class Exhausted(NamedTuple):
    """続きの起動を使い切ったレーン（`lanes`）と、そのうち打ち直しても起動できない失敗で止まったレーン（`final`）。どちらも計画の並びの順。
    `keys` は（レーン, 使い切った起動のキー）の並びで、`lanes` のレーンごとに 1 つ。`pending` は `keys` のキーのうち、今回の失敗の
    知らせをまだ書いていないもの（`RunState.unreported`。区切りで止めた計画では再開まで書かない）。"""

    lanes: tuple[str, ...]
    final: tuple[str, ...]
    keys: tuple[tuple[str, str], ...] = ()
    pending: tuple[str, ...] = ()


def _resumed(state: RunState) -> set[str]:
    """`/goal` の入れ直しを最後に打った後に、回答の後の next が起動できたスプリントの ID。

    起動できていれば、その作業は後続の起動で進行を再開したので、古い `/goal` の失敗をそのレーンに当てない。起動の履歴を先頭から
    1 回だけ走査し、スプリントごとに最後の `/goal` と成功した next の順序を求める（判定する作業ごとに走査し直さない）。"""
    found: set[str] = set()
    for h in state.history:
        if h.key.startswith(GOAL_PREFIX):
            found.discard(h.key.removeprefix(GOAL_PREFIX))
        elif h.ok and h.key.startswith(NEXT_PREFIX):
            # next のキーは `next:<スプリントの ID>:<回答の番号>`
            found.add(h.key.removeprefix(NEXT_PREFIX).rpartition(":")[0])
    return found


def exhausted(state: RunState, eligible: Sequence[Launch], due: Collection[str]) -> Exhausted:
    """続きの起動（中止・回答の後の next・/goal の入れ直し）が `failed` に入ったレーンの名前（計画の並びの順）。`continuing` が予定から
    外したレーンで、続きの入力がまだ届いていない。中止した計画ではリクエストを書かないので、この耐久ワークフローの間は打ち直されず、
    `cancel_failed` で終えた後に `ndf lanes run` を打ち直すと試し直す。実行中か区切りで止めた計画では「起動に失敗した」のリクエストを
    閉じるまで打たれない。どちらの計画でも、起動の許可は登録簿に別の席が残るかをこのレーンでも確かめる（席の確かめで断られて使い切った
    レーンを、自力で枠を空けるレーンに数えないため）。`eligible` は `continuing` と同じ手を使う。

    失敗した `/goal` の入れ直しは、`_eligible` が打てる回数で除き、次の読み直しでは生死の判定も再起動の候補に載せないので、`eligible`
    には現れない。そのため、失敗した `/goal` のキー（`goal:<スプリントの ID>`）を写しの実行中の作業のスプリントの ID と照らし、
    そのレーンも返す。中止した計画では `/goal` を入れ直さず、中止の起動が続きを受け持つので照らさない。

    いま続きの起動が予定されたレーン（`due`。`continuing` が同じ `eligible` から求めた値で、ここでは求め直さない）は返さない。
    たとえば前に `/goal` の入れ直しに失敗したスプリントに回答が載ると、回答の後の next が予定に入る。過去の失敗でそのレーンを
    使い切ったと数えると、上限の待ちの内訳が自動で進む起動を「リクエストを閉じるまで打ち直されない」と案内してしまうためである。

    失敗した `/goal` のキーは、そのレーンに `eligible` の続きの起動（今の回答に対応する next など）が無いときだけ使う。続きの起動が
    あれば、そのキーで分類する。前に打ち直しても起動できない失敗で止まった `/goal` が残っていても、今の next が打ち直せる失敗で
    使い切ったなら、リクエストを閉じれば打ち直されるためである。

    失敗した `/goal` の後に同じスプリントの回答の後の next が起動できていれば（`_resumed`）、その作業は進行を再開しているので、
    古い `/goal` のキーを使わない。起動できた next は回答を `row_resumed` で済ませるので、そのスプリントは `Snapshot.answered` から外れ、
    `eligible` に続きの起動が無くなる。古い失敗を当てると、作業中のレーンを使い切ったと数え、待てば進む上限の待ちの対処を `recover` と
    誤るためである。

    `final` には、使い切った起動のキーが打ち直しても起動できない失敗（`RunState.final`）のレーンを入れる。`_reopen_closed` はその
    キーを候補に戻さないので、リクエストを閉じる案内と分けるためである。

    `pending` には、使い切った起動のキーのうち、今回の失敗の知らせをまだ書いていない（`RunState.unreported`）ものを入れる。閉じた
    リクエストを打ち直した後に同じキーが区切りで止めた計画で再び失敗すると、知らせは再開まで書かれず、同じキーの閉じたリクエストは
    前の失敗のものになるためである。"""
    failed, final, scheduled = set(state.failed), set(state.final), set(due)
    ahead = [a for a in eligible if a.continues]
    current = {a.lane for a in ahead}
    keys = [(a.lane, a.key) for a in ahead if a.key in failed]
    snap = state.snapshot
    if snap is not None and snap.state != CANCELLED:
        stale = [(lane, sid) for lane, _row, sid in snap.running if lane not in current and f"{GOAL_PREFIX}{sid}" in failed]
        # 起動の履歴は、古い `/goal` の失敗を当てる候補があるときだけ、判定ごとに 1 回走査する
        resumed = _resumed(state) if stale else set()
        keys += [(lane, f"{GOAL_PREFIX}{sid}") for lane, sid in stale if sid not in resumed]
    gave_up = [(lane, key) for lane, key in keys if lane not in scheduled]
    first = tuple(dict.fromkeys(lane for lane, _key in gave_up))
    picked = dict(reversed(gave_up))
    chosen = tuple((lane, picked[lane]) for lane in first)
    waiting = {u.key for u in state.unreported}
    return Exhausted(
        first,
        tuple(dict.fromkeys(lane for lane, key in gave_up if key in final)),
        chosen,
        tuple(key for _lane, key in chosen if key in waiting),
    )


def _candidates(state: RunState, policy: Policy) -> list[Launch]:
    """起動してよいレーンの手（計画の並びの順）。止めた計画では、実行中のスプリントを中止させる手になる。どの手にも、続きの起動を
    打つレーン（`continuing`）と続きの起動を使い切ったレーン（`exhausted`）を載せる。計画の状態に合う手は 1 回だけ作り、候補と予定の
    両方に使う。"""
    skip = _skip(state)
    eligible = _eligible(state, policy)
    due = continuing(state, eligible)
    spent = exhausted(state, eligible, due)
    return [
        replace(a, due=due, spent=spent.lanes, final=spent.final, keys=spent.keys, pending=spent.pending)
        for a in eligible
        if a.key not in skip
    ]


def _finish(state: RunState, outcome: str) -> loop.Next[Act, RunState]:
    return loop.Next.finish(replace(state, outcome=outcome))


# 起動の候補を探す計画の状態
OBSERVED_STATES = (RUNNING, PAUSED, CANCELLED, COMPLETED)
# 実行中の行の生死を判定し、止まりの知らせを書いて閉じる計画の状態（区切りで止めた計画も実行中の行を流す）
WATCHED_STATES = (RUNNING, PAUSED)


def _end_of(snap: Snapshot) -> Optional[str]:
    """写しの計画が耐久ワークフローを終える状態なら、終わりの語。"""
    if snap.state == COMPLETED:
        return OUTCOME_COMPLETED
    if snap.state == CANCELLED and not snap.running:
        return OUTCOME_STOPPED
    if snap.state == PAUSED and not snap.running:
        return OUTCOME_PAUSED
    return None


def _after_observe(state: RunState, policy: Policy) -> loop.Next[Act, RunState]:
    snap = _snap(state)
    running = snap.state == RUNNING
    found = _candidates(state, policy) if snap.state in OBSERVED_STATES else []
    # 終わったレーンのラッパーは、計画を完了にする前と耐久ワークフローを終える前に止める（#3173）
    end = _end_of(snap)
    if end is not None:
        first = _before_end(state, snap, found, policy)
        return first if first is not None else _finish(state, end)
    if running and snap.complete:
        first = _before_end(state, snap, found, policy)
        return first if first is not None else loop.Next.step(Complete(), state)
    gone = _withdrawable(snap) if snap.state in WATCHED_STATES else []
    if gone:
        return loop.Next.step(gone[0], state)
    notices = _reportable(state, snap)
    if notices:
        return loop.Next.step(notices[0], state)
    if found:
        return loop.Next.step(found[0], state)
    if snap.state == CANCELLED and _cancels_given_up(state, snap):
        return _finish(state, OUTCOME_CANCEL_FAILED)
    return loop.Next.step(Sleep(policy.poll), state)


def _before_end(state: RunState, snap: Snapshot, found: list[Launch], policy: Policy) -> Optional[loop.Next[Act, RunState]]:
    """計画を完了にする前・耐久ワークフローを終える前に打つ手（#3173）。無ければ None。

    終わったレーンのラッパーを止める。止める手が失敗して回数が残っていれば、読み直して止め直すまで完了も終わりも
    しない。尽きた止める手の知らせ（`halt_failed`）は、計画が動いていれば完了より先に書く（リクエストが開けば完了しない）。
    """
    halts = [a for a in found if a.halt]
    if halts:
        return loop.Next.step(halts[0], state)
    notices = [u for u in state.unreported if u.kind == HALT_FAILED] if snap.state == RUNNING else []
    if notices:
        return loop.Next.step(notices[0], state)
    retrying = {a.key for a in _launches(snap) if a.halt} & set(state.tried)
    if retrying - set(state.launched) - set(state.failed):
        return loop.Next.step(Sleep(policy.poll), state)
    return None


def _reportable(state: RunState, snap: Snapshot) -> list[Report]:
    """いま書く知らせ。動いている計画ではすべて、区切りで止めた計画では止まりだけ（起動できなかった起動は再開してから）。"""
    if snap.state == RUNNING:
        return list(state.unreported)
    if snap.state == PAUSED:
        return [u for u in state.unreported if u.kind == LANE_STALLED]
    return []


def _withdrawable(snap: Snapshot) -> list[Withdraw]:
    """開いている止まりの知らせのうち、判定を読めた読み直しでそのキーの止まりが消えたもの（レーンが動き出した）。"""
    if not snap.judged:
        return []
    now = {Stall(*s).key for s in snap.stalls}
    unknown = set(snap.unknown)
    return [Withdraw(lane, req, key) for req, lane, key in snap.stall_requests if key not in now and lane not in unknown]


def _cancels_given_up(state: RunState, snap: Snapshot) -> bool:
    """止めた計画で、実行中の行の中止の起動がすべて尽きたか（もう起動できる中止が無い）。"""
    keys = {a.key for a in _launches(snap) if a.cancel is not None}
    return bool(keys) and keys <= set(state.failed)


def _reopen_closed(state: RunState, snap: Snapshot) -> RunState:
    """知らせたリクエストをオーガナイザーが閉じた起動を、`failed` と回数から外して起動の候補へ戻す。

    打ち直しても起動できない失敗（`final`）は戻さない。戻すと同じ失敗でリクエストが開き直し、閉じるたびに起動続ける。
    """
    still = set(snap.reported)
    closed = {k for k in state.reported if k not in still}
    if not closed:
        return state
    back = closed - set(state.final)
    return replace(
        state,
        failed=tuple(k for k in state.failed if k not in back),
        attempts=tuple((k, n) for k, n in state.attempts if k not in back),
        reported=tuple(k for k in state.reported if k not in closed),
    )


def _fail(state: RunState, act: Launch, detail: str, policy: Policy, final: bool) -> RunState:
    """起動の失敗を 1 回数える。回数が尽きたか打ち直しても起動できない失敗なら `failed` に残し、計画が動いていれば
    知らせる前の起動（`unreported`）に置く（止めた計画のステートマシンへはリクエストを書けない）。"""
    lane, key = act.lane, act.key
    count = state.count(key) + 1
    attempts = tuple((k, n) for k, n in state.attempts if k != key) + ((key, count),)
    error = f"{key}: {detail}"
    state = replace(state, attempts=attempts, errors=(*state.errors, error))
    if count < policy.attempts and not final:
        return state
    # 尽きた止める手は打ち直さない（オーガナイザーが手で止めてリクエストを閉じる。閉じた後に止め直してリクエストを開き直さない）
    gave_up = final or act.halt
    state = replace(state, failed=(*state.failed, key), final=(*state.final, key) if gave_up else state.final)
    if _snap(state).state == CANCELLED:
        return state
    kind = HALT_FAILED if act.halt else LAUNCH_FAILED
    return replace(state, unreported=(*state.unreported, Report(lane, key, error, kind)))


def _stall_report(state: RunState, stall: Stall) -> Report:
    """止まりの知らせ。最後に動いた時刻と、その行の起動の試みの回数と最後の結果を本文と中身に載せる（#2585）。

    最後に動いた時刻が UNIX 時刻の数なら ISO 8601 の文字列（UTC）へ直す。バックグラウンドの作業の数（#4036）も中身に載せる。"""
    moved = stall.moved
    if isinstance(moved, (int, float)):
        moved = datetime.fromtimestamp(moved, timezone.utc).isoformat()
    tries = [h for h in state.history if h.lane == stall.lane and h.row == stall.row]
    latest = tries[-1] if tries else None
    last = None if latest is None else ("起動できた" if latest.ok else f"起動できなかった: {latest.detail}")
    detail = f"{stall.reason}（最後に動いた時刻 {moved or '不明'}・起動の試み {len(tries)} 回・最後の結果 {last or '無し'}）"
    facts = (("moved", moved), ("launches", len(tries)), ("last_launch", last), ("background", stall.background))
    return Report(stall.lane, stall.key, detail, LANE_STALLED, facts)


# 動いている行の続きの起動（回答の後の next・/goal の入れ直し）のキーの接頭辞
CONTINUE_PREFIXES = (NEXT_PREFIX, GOAL_PREFIX)


def _continued(state: RunState) -> frozenset[tuple[str, str]]:
    """前の読み直しの後に起動できた、動いている行の続きの起動の（レーン, 行）。"""
    last = {h.key: h for h in state.history if h.key in state.tried}
    return frozenset((h.lane, h.row) for h in last.values() if h.ok and h.key.startswith(CONTINUE_PREFIXES))


def _notice_stalls(state: RunState, policy: Policy, continued: frozenset[tuple[str, str]] = frozenset()) -> RunState:
    """写しの止まりのうち、まだ知らせると決めていないものを知らせる前の知らせ（`unreported`）に置く。

    `/goal` を入れ直して再起動できるレーン（#3243）は、再起動が尽きるまで知らせない。続きを起動した直後の
    読み直しでは、ラッパーの一覧に前の起動の止まった姿が残るので、その行の止まりを知らせない（`continued`。#2629）。
    次の読み直しでも止まっていれば知らせる。
    """
    snap = _snap(state)
    goals = (Launch(lane, row, goal=sid) for lane, row, sid in snap.relaunch)
    relaunching = {a.lane for a in goals if _relaunchable(state, a, policy)}
    stalls = [Stall(*s) for s in snap.stalls]
    fresh = [s for s in stalls if s.key not in state.noticed and s.lane not in relaunching and (s.lane, s.row) not in continued]
    if not fresh:
        return state
    queued = tuple(_stall_report(state, s) for s in fresh)
    return replace(state, unreported=(*state.unreported, *queued), noticed=(*state.noticed, *(s.key for s in fresh)))


def _expire_launched(state: RunState, policy: Policy) -> RunState:
    """起動したマーカーのうち、まだ起動したまま待っている行（まだ起動できる行に残っているもの）だけを残し、読み直しの回数を
    1 つ進める。期限（`Policy.up`）までに行が実行中にならなかった起動は、起動の失敗の 1 回として数える。"""
    waiting = {a.key: a for a in _launches(_snap(state))}
    kept, waits, expired = _tick_waits(state, waiting, policy)
    state = replace(state, launched=tuple(kept), waits=tuple(waits))
    for act in expired:
        state = _fail(state, act, _expiry_reason(act, policy), policy, False)
    return state


def _tick_waits(state: RunState, waiting: dict[str, Launch], policy: Policy) -> tuple[list[str], list[tuple[str, int]], list[Launch]]:
    """起動したマーカーのうち、まだ起動できる行に残るものの読み直しの回数を 1 つ進め、待ち続けるマーカー（と回数）と期限切れに分ける。"""
    counts = dict(state.waits)
    kept: list[str] = []
    waits: list[tuple[str, int]] = []
    expired: list[Launch] = []
    for key in state.launched:
        if key not in waiting:
            continue
        n = counts[key] + 1 if key in counts else 1
        if n * policy.poll >= policy.up:
            expired.append(waiting[key])
        else:
            kept.append(key)
            waits.append((key, n))
    return kept, waits, expired


def _expiry_reason(act: Launch, policy: Policy) -> str:
    """期限までに行が実行中にならなかった（止める手なら、ラッパーが止まらなかった）起動の失敗の文面。"""
    why = "止めたラッパーが {:g} 秒たっても動いている" if act.halt else "起動した conductor が {:g} 秒の間に行を始めない"
    return why.format(policy.up)


def _after_launch(state: RunState, act: Launch, value: dict[str, Any], policy: Policy) -> RunState:
    state = replace(state, tried=(*state.tried, act.key))
    if value.get("waiting"):
        # マシンの上限で待たされた起動は失敗でも起動でもない（次の読み直しで数え直す）
        return state
    if not act.halt:
        state = replace(state, history=(*state.history, LaunchTry(act.lane, act.row, act.key, bool(value["ok"]), str(value["detail"]))))
    if value["ok"]:
        # 止める手は起動していないので `started`（起動した起動）に数えず、止まるのを待つマーカーだけを残す
        started = state.started if act.halt else (*state.started, act.key)
        return replace(state, launched=(*state.launched, act.key), started=started)
    return _fail(state, act, value["detail"], policy, bool(value.get("final")))


def _after_withdraw(state: RunState, act: Withdraw, value: Any, policy: Policy) -> loop.Next[Act, RunState]:
    """閉じた止まりの知らせを写しとマーカーから外す。同じキーがまた止まりになれば知らせ直す。"""
    snap = _snap(state)
    left = [r for r in snap.stall_requests if r[0] != act.request]
    state = replace(
        state,
        snapshot=replace(snap, stall_requests=left),
        noticed=tuple(k for k in state.noticed if k != act.key),
        reported=tuple(k for k in state.reported if k != act.key),
    )
    if value is None:
        # 計画が動いていないか、リクエストが既に閉じていた（写しが古い）。読み直して従う
        return loop.Next.step(_observe(state, policy), state)
    return _after_observe(state, policy)


def _observe(state: RunState, policy: Policy) -> Observe:
    """読み直しの手。`/goal` の再起動を使い切ったスプリントを `spent` に載せる（アカウントを確かめ直さない）。"""
    goals = dict.fromkeys(h.key.removeprefix(GOAL_PREFIX) for h in state.history if h.key.startswith(GOAL_PREFIX))
    return Observe(tuple(sid for sid in goals if not _relaunchable(state, Launch("", "", goal=sid), policy)))


def decide(policy: Policy, state: RunState, done: Optional[Done]) -> loop.Next[Act, RunState]:
    """前の手の結果を受けて次の手を返す。"""
    if done is None or isinstance(done.act, Sleep):
        return loop.Next.step(_observe(state, policy), state)
    if isinstance(done.act, Observe):
        snap = Snapshot.of(done.value)
        continued = _continued(state)
        fresh = _expire_launched(replace(_reopen_closed(state, snap), snapshot=snap, tried=()), policy)
        return _after_observe(_notice_stalls(fresh, policy, continued), policy)
    if isinstance(done.act, Launch):
        return _after_observe(_after_launch(state, done.act, done.value, policy), policy)
    if isinstance(done.act, Report):
        rest = replace(state, unreported=tuple(u for u in state.unreported if u.key != done.act.key))
        if done.value is None:
            # 計画が終わっていてリクエストを書けなかった（写しが古い）。読み直して計画の状態に従う
            return loop.Next.step(_observe(rest, policy), rest)
        return _after_observe(replace(rest, reported=(*rest.reported, done.act.key)), policy)
    if isinstance(done.act, Withdraw):
        return _after_withdraw(state, done.act, done.value, policy)
    if isinstance(done.act, Complete):
        return _finish(state, OUTCOME_COMPLETED) if done.value else loop.Next.step(_observe(state, policy), state)
    raise TypeError(f"知らない手: {done.act!r}")
