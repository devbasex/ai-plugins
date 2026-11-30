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
- `Assign`: 計画の行で始められるものが無く、マシンに空きがあるとき、空いた時間にやることの一覧の先頭の課題を
  新しいレーンとして足す（#4050 の受け入れ条件 12）。1 回の読み直しで足すのは 1 本で、足したレーンは次の読み直しで起動する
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

全行が終わった後も、終わったレーンのラッパーを止める手を割り当てより先に打つ（上限 1 で最後のラッパーが残ると空きが
0 のまま眠り続けるため。#4050 の決定 26・#4088 の 3 点目）。その後、作り直しの待ちが猶予を越えていれば `relist_pending` を
1 回だけ知らせ、一覧に飛ばさない課題が残れば割り当てる（空きが無ければ眠る）。一覧が空でも作り直しが済んでいなければ眠り、
どちらも無ければ完了にする。断られた割り当ては（課題, 項目の世代）で覚えて飛ばし、項目の世代が進めば候補へ戻す。
再開の指示（#4575）のあった実行中の作業は、写しの `works` に分類（`liveness.classify`）とともに載る。指示は作業と指示の
番号の組（`<子の ID>:<番号>`）で数える。済ませる（`done`）作業は指示を済み（`handled`）にし、以後は指示が無い場合と同じに
候補を作る。持ち越す（`carry`）作業は続きの起動を候補にせず、次の読み直しで分類し直す。消えた（`lost`）作業は、同じ指示で
初めて消えたと分けた読み直しで一度だけ続きの起動の記録を忘れ（`forgotten`）、起動し直しの候補（`Launch.recovery`）を 1 つ
作る。起動し直しが成功すれば指示を済みにし、同じ指示で再び消えても止まりを知らせるだけにする（不変条件 I2・I3）。
前のバージョンの写しは `works` が空なので、操作の列は前と同じになる。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timezone
from typing import Any, NamedTuple, Optional, Union

from ndf.core import loop
from ndf.progress.lane import liveness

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
    そのレーンのためにアカウントを確かめない（尽きた後も毎周 `ndf relay account show` を打たない）。`settled` は済んだ
    再開の指示の `<子の ID>:<番号>` で、読み直しはそれらを分類しない（#4575）。"""

    spent: tuple[str, ...] = ()
    settled: tuple[str, ...] = ()


# `/goal` を入れ直す再起動のキーの接頭辞（キーは `goal:<スプリントの ID>`）
GOAL_PREFIX = "goal:"
NEXT_PREFIX = "next:"
CANCEL_PREFIX = "cancel:"
# 再開の指示による起動し直しのうち、`/goal` の行と続きの入力で起動するもののキーの接頭辞（キーは `recover:<スプリントの ID>`。#4575）
RECOVER_PREFIX = "recover:"


def _next_stem(sid: str) -> str:
    """スプリント `sid` の回答の後の next の起動のキーの、番号より前の部分（`next:<ID>:`）。"""
    return f"{NEXT_PREFIX}{sid}:"


def _next_key(sid: str, seq: int) -> str:
    """スプリント `sid` へ回答（事象の番号 `seq`）の後の next を打つ起動のキー。"""
    return f"{_next_stem(sid)}{seq}"


def _cancel_key(sid: str) -> str:
    """スプリント `sid` を中止する起動のキー。"""
    return f"{CANCEL_PREFIX}{sid}"


def _goal_key(sid: str, recovery: bool = False) -> str:
    """スプリント `sid` へ `/goal` を入れ直す起動のキー。再開の指示による起動し直しなら `recover:<ID>`。"""
    return f"{RECOVER_PREFIX if recovery else GOAL_PREFIX}{sid}"


def _goal_sprint(key: str) -> Optional[str]:
    """`/goal` を入れ直す起動のキー（`goal:<ID>`）ならそのスプリントの ID、ほかのキーなら None。"""
    return key.removeprefix(GOAL_PREFIX) if key.startswith(GOAL_PREFIX) else None


def _continue_key(
    *, goal: Optional[str] = None, recovery: bool = False, cancel: Optional[str] = None, resume: Optional[str] = None, seq: int = 0
) -> Optional[str]:
    """続きの起動（目標の再設定・起動し直し・中止・回答の後の next）のキー。どれにも当たらなければ None。
    `Launch.key` と `_of_work` の両方がここからキーを作る。"""
    if goal:
        return _goal_key(goal, recovery)
    if cancel:
        return _cancel_key(cancel)
    if resume:
        return _next_key(resume, seq)
    return None


@dataclass(frozen=True)
class Launch:
    """レーン `lane` の conductor を、行 `row` を始める入力で起動する手。`cancel` があればそのスプリントを中止する入力、
    `resume` があればそのスプリントへ回答の後の next を打つ入力（`seq` は回答の事象の番号）で起動する。`recovery` は再開の
    指示による起動し直し（#4575）で、`goal` を持つ場合のキーは `recover:<ID>`、ほかのキーは指示の無い起動と同じ。"""

    lane: str
    row: str
    cancel: Optional[str] = None
    resume: Optional[str] = None
    seq: int = 0
    halt: bool = False
    goal: Optional[str] = None
    recovery: bool = False

    @property
    def key(self) -> str:
        if self.halt:
            return f"halt:{self.lane}/{self.row}"
        continued = _continue_key(goal=self.goal, recovery=self.recovery, cancel=self.cancel, resume=self.resume, seq=self.seq)
        return continued if continued is not None else f"{self.lane}/{self.row}"

    @property
    def continues(self) -> bool:
        """動いているレーンの続き（中止・回答の後の next・/goal の入れ直し）か。行を始める起動ではない。"""
        return bool(self.sprint)

    @property
    def sprint(self) -> Optional[str]:
        """続きの起動が対象にするスプリントの ID（行を始める起動と止める手は None）。"""
        return self.goal or self.resume or self.cancel


@dataclass(frozen=True)
class Complete:
    """計画を完了にする手。`skipped` は割り当てを断られた（課題, 失敗を記録した項目の世代）（`RunState.assign_failed` のコピー）で、
    耐久の記録に引数として残るので、再開しても同じ値で完了を確かめる。"""

    skipped: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Assign:
    """空いた時間にやることの一覧の課題 `issue` を新しいレーンとして足す手（#4050 の受け入れ条件 12）。`listed_seq` は写しの一覧の世代
    （最後の `idle_listed`・`idle_adjusted` の番号）、`item_seq` は選んだ項目の世代、`skipped` は飛ばした（課題, 失敗の世代）。"""

    issue: int
    listed_seq: int
    item_seq: int
    skipped: tuple[tuple[int, int], ...] = ()

    @property
    def key(self) -> str:
        return f"{ASSIGN_PREFIX}{self.issue}:{self.item_seq}"


ASSIGN_PREFIX = "assign:"


# 計画のステートマシンのリクエストの中身の kind: 起動できなかったレーン・止まったレーン・終わったのにラッパーを止められないレーン
LAUNCH_FAILED, LANE_STALLED, HALT_FAILED = "launch_failed", "lane_stalled", "halt_failed"
# 最後の行の終わりの後の一覧の作り直しが済んでいないことの知らせ（中身は launch_failed と同じ形で、知らせのキーは `relist:<番号>`）
RELIST_PENDING = "relist_pending"
RELIST_PREFIX = "relist:"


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


@dataclass(frozen=True)
class Touches:
    """レーンの触る場所の観測を 1 周打つ手（#4295）。"""


Act = Union[Observe, Launch, Complete, Assign, Report, Withdraw, Sleep, Touches]


@dataclass(frozen=True)
class Done:
    """手の結果。`Observe` は写し（`snapshot` の形）、`Launch` は `{"ok": 真偽, "detail": 文}`（打ち直しても起動できない
    失敗は `"final": True` を持つ）、`Complete` は真偽、`Assign` は `{"ok": true, "lane": …}`・`{"ok": false, "stale": true}`・
    `{"ok": false, "detail": …}` のどれか、`Report` は開いたリクエストのキー（計画が終わっていて書けなければ None）、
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
    # 読み直しの何回に 1 回、触る場所を観測するか。0 は観測しない（#4295）
    touches_every: int = 0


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
    # フェーズの待ちが解けた行（#4050）。待ちを持つ前のバージョンが記録した写しには無いので、空で補って読む
    released: list[Any] = field(default_factory=list)
    # 空いた時間にやることの一覧の（課題, 項目の世代）・一覧の世代・作り直しの待ち（`pending`・`ended`・`overdue`・`detail`）・
    # マシンの空き（#4050 の Task 12）。前のバージョンが記録した写しには無いので、空・0・None・None で補う
    idle: list[Any] = field(default_factory=list)
    listed_seq: int = 0
    relist: Optional[dict[str, Any]] = None
    free: Optional[int] = None
    # 一覧から割り当てて、まだ行を始めていないレーン（#4050 の Task 12）。前のバージョンが記録した写しには無いので、空で補う
    assigned: list[Any] = field(default_factory=list)
    # 再開の指示のある実行中の作業（#4575）。1 件は {lane, row, sid, seq, awaiting, answered_seq, kind}。前のバージョンの写しには無い
    works: list[Any] = field(default_factory=list)
    # 触る場所の観測を読み直しのたびに打つか（`lane.observation_urgent`。#4295）。前のバージョンの写しには無いので、偽で補う
    urgent: bool = False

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
    （レーン, 行, 起動のキー, 起動できたか, 詳細）の並び（止まりの知らせに試みの回数と最後の結果を載せる）。
    `handled` は済んだ再開の指示、`forgotten` は前の起動の記録を忘れた再開の指示の `<子の ID>:<番号>`（#4575）。"""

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
    # 割り当てを断られた（課題, 失敗を記録した項目の世代）。観測ごとに空にしない（#4050 の Task 12）
    assign_failed: tuple[tuple[int, int], ...] = ()
    outcome: Optional[str] = None
    errors: tuple[str, ...] = field(default=())
    handled: tuple[str, ...] = ()
    forgotten: tuple[str, ...] = ()
    # 読み直しの回数と、最後に観測を打った読み直しの回数（#4295）
    observed: int = 0
    touched: int = -1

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


def with_released(snap: dict[str, Any], released: Sequence[tuple[str, str, str, int]]) -> dict[str, Any]:
    """写しへ、フェーズの待ちが解けてまだフェーズに入っていない行の（レーン, 行, スプリントの ID, 待ちの事象の番号）を載せる（#4050）。"""
    return replace(Snapshot.of(snap), released=[list(r) for r in released]).as_dict()


def with_urgent(snap: dict[str, Any], urgent: bool) -> dict[str, Any]:
    """写しへ、触る場所の観測を読み直しのたびに打つかを載せる（#4295）。"""
    return replace(Snapshot.of(snap), urgent=urgent).as_dict()


def with_idle(
    snap: dict[str, Any],
    items: Sequence[tuple[int, int]],
    listed_seq: int,
    free: Optional[int],
    relist: Optional[dict[str, Any]] = None,
    assigned: Sequence[str] = (),
) -> dict[str, Any]:
    """写しへ、空いた時間にやることの一覧の（課題, 項目の世代）・一覧の世代・マシンの空き・作り直しの待ち・一覧から割り当てて
    まだ行を始めていないレーンを載せる（#4050 の Task 12）。"""
    snapshot = Snapshot.of(snap)
    got = replace(snapshot, idle=[list(i) for i in items], listed_seq=listed_seq, free=free, relist=relist, assigned=list(assigned))
    return got.as_dict()


def still_skipped(items: Sequence[Sequence[int]], failed: Sequence[Sequence[int]]) -> set[int]:
    """一覧の項目の（課題, 項目の世代）と、割り当ての失敗の（課題, 失敗を記録した項目の世代）から、まだ飛ばす課題を返す。

    失敗の世代が項目の世代以上の課題だけを飛ばす（一覧を作り直したか、その課題の調整が書かれたら候補へ戻す）。
    DB を読まない純粋な関数で、判断・割り当ての耐久ステップ・計画の完了が同じこの関数を読む。"""
    worst: dict[int, int] = {}
    for issue, seq in failed:
        worst[int(issue)] = max(worst[int(issue)], int(seq)) if int(issue) in worst else int(seq)
    return {int(issue) for issue, seq in items if int(issue) in worst and worst[int(issue)] >= int(seq)}


def not_skipped(items: Sequence[Sequence[int]], failed: Sequence[Sequence[int]]) -> list[tuple[int, int]]:
    """一覧の項目の（課題, 項目の世代）のうち、`still_skipped` で飛ばす課題を除いた残り（一覧の順）。

    DB を読まない純粋な関数で、判断・割り当ての耐久ステップ・計画の完了が同じこの関数を読む。"""
    skip = still_skipped(items, failed)
    return [(int(i), int(s)) for i, s in items if int(i) not in skip]


def _assignable(snap: Snapshot, acts: list[Launch], failed: Sequence[tuple[int, int]]) -> Optional[Assign]:
    """手が 1 つも無く、計画が動いていて、マシンの空きが 1 以上なら、一覧のうち飛ばさない最初の課題を足す手（#4050 の受け入れ条件 12）。

    前に一覧から割り当てたレーンがまだ行を始めていなければ足さない。足すレーンの `after` は終わっていないレーンのすべてで、
    空きが 2 未満のあいだは前のレーンと同じく空きで絞られる（決定 15）ので、足しても始まらず、読み直しのたびに一覧の課題が
    未着手のレーンとして積み上がる。"""
    if acts or snap.state != RUNNING or snap.free is None or snap.free < 1 or snap.assigned:
        return None
    left = not_skipped(snap.idle, failed)
    if not left:
        return None
    issue, item_seq = left[0]
    skip = still_skipped(snap.idle, failed)
    skipped = tuple((int(i), int(s)) for i, s in failed if int(i) in skip)
    return Assign(issue, snap.listed_seq, item_seq, skipped)


class Recovered(NamedTuple):
    """再開の指示（#4575）のある作業を、生死の判定の後に計画とレーンの順番表を 1 回読み直して分類した結果。読むのは耐久
    ワークフロー（`ndf.progress.plan.run`）で、`with_recovery` が写しへ載せる。

    `works` は写しの `works` の並び、`answered` は子の ID → この読みの回答の項目（レーン, 行, 子の ID, 回答の番号。回答の後の
    続きを待たない作業は None）、`ended` は判定の前の読みの対象のうち、この読みで実行中でなくなった作業の子の ID、`lanes` は
    この読みの計画のレーンの順、`state` はこの読みの計画の状態、`wakeable` はこの読みの起動できる未着手の作業の（レーン, 行）
    （計画が実行中でなければ空）。"""

    works: list[dict[str, Any]]
    answered: dict[str, Optional[tuple[Any, ...]]]
    ended: tuple[str, ...]
    lanes: tuple[str, ...]
    state: str
    wakeable: list[tuple[str, str]]


def with_recovery(snap: dict[str, Any], rec: Recovered) -> dict[str, Any]:
    """写しへ、生死の判定の後に読み直した 1 回の読み（`rec`）を載せる（#4575）。

    指示のある作業（`rec.works`）を載せ、判定の間に終わった作業（`rec.ended`）を回答の後・目標の再設定・中止の起動の元の
    並びから除く。回答は `rec.answered` の項目へ差し替え（None なら除き）、まだ無い項目は足して、計画のレーンの順（`rec.lanes`）に
    並べ直す（起動の候補は並びの順に作るので、末尾に足すと回答の後の起動の順が変わる）。計画の状態と起動できる未着手の作業も
    この読みの値にし、分類と候補の選択が同じ計画の状態を使うようにする。ほかの項目は変えない。"""
    got = Snapshot.of(snap)
    ended = set(rec.ended)
    answered = {a[2]: list(a) for a in got.answered if a[2] not in ended}
    for sid, item in rec.answered.items():
        if item is None:
            answered.pop(sid, None)
        else:
            answered[sid] = list(item)
    return replace(
        got,
        works=[dict(w) for w in rec.works],
        answered=sorted(answered.values(), key=lambda a: _lane_order(rec.lanes, a[0])),
        relaunch=[r for r in got.relaunch if r[2] not in ended],
        running=[r for r in got.running if r[2] not in ended],
        state=rec.state,
        wakeable=[list(w) for w in rec.wakeable],
    ).as_dict()


def _lane_order(lanes: tuple[str, ...], name: str) -> int:
    """計画のレーンの順での位置。計画の読みに無いレーンは末尾に置く。"""
    return lanes.index(name) if name in lanes else len(lanes)


def instruction_token(sid: Any, seq: Any) -> str:
    """再開の指示の文字列 `<子の ID>:<番号>` を組み立てる。"""
    return f"{sid}:{seq}"


def instruction_sprint(token: str) -> str:
    """再開の指示の文字列 `<子の ID>:<番号>` から子の ID を取り出す。"""
    return token.rsplit(":", 1)[0]


def _instruction(work: dict[str, Any]) -> str:
    """再開の指示の数え方（作業と指示の番号の組）。"""
    return instruction_token(work["sid"], work["seq"])


def _of_work(key: str, sid: str) -> bool:
    """起動のキーが、スプリント `sid` の続きの起動（回答の後・中止・目標の再設定・起動し直し）のものか。"""
    exact = (_continue_key(cancel=sid), _continue_key(goal=sid), _continue_key(goal=sid, recovery=True))
    return key.startswith(_next_stem(sid)) or key in exact


def _open_works(state: RunState) -> list[dict[str, Any]]:
    """写しの指示のある作業のうち、指示がまだ済んでいないもの。"""
    return [w for w in _snap(state).works if _instruction(w) not in state.handled]


def _recoveries(state: RunState) -> list[Launch]:
    """消えた作業の起動し直しの手（1 作業に 1 つ）。中止した計画は中止させる入力、回答の後の続きを待つ作業は回答の後の
    入力、ほかは `/goal` の行と続きの入力（目標の再設定のアカウントの確認と回数の上限は当てない）。"""
    cancelling = _snap(state).state == CANCELLED
    acts = []
    for w in _open_works(state):
        if w["kind"] != liveness.LOST:
            continue
        lane, row, sid = w["lane"], w["row"], w["sid"]
        if cancelling:
            acts.append(Launch(lane, row, cancel=sid, recovery=True))
        elif w["awaiting"]:
            acts.append(Launch(lane, row, resume=sid, seq=w["answered_seq"], recovery=True))
        else:
            acts.append(Launch(lane, row, goal=sid, recovery=True))
    return acts


def _forget(state: RunState, work: dict[str, Any]) -> RunState:
    """消えた作業の続きの起動の記録（`launched`・`waits`・`tried`・`attempts`・`failed`・`final`・`unreported`・`reported`）と、
    その作業の止まりの知らせのキー（`noticed`）を取り除く。`history` は目標の再設定の起動の回数の元なので変えない。"""
    sid, stall = work["sid"], liveness.notice_prefix(work["lane"], work["row"])

    def keep(items: tuple[Any, ...], key: Callable[[Any], str] = lambda k: k) -> tuple[Any, ...]:
        return tuple(i for i in items if not _of_work(key(i), sid))

    return replace(
        state,
        launched=keep(state.launched),
        waits=keep(state.waits, lambda w: w[0]),
        tried=keep(state.tried),
        attempts=keep(state.attempts, lambda a: a[0]),
        failed=keep(state.failed),
        final=keep(state.final),
        unreported=keep(state.unreported, lambda u: u.key),
        reported=keep(state.reported),
        noticed=tuple(k for k in state.noticed if not k.startswith(stall)),
    )


def _settle(state: RunState) -> RunState:
    """読み直しの直後に、指示を済ませる作業を `handled` に足し、初めて消えたと分けた指示の前の起動の記録を忘れる。"""
    for work in _open_works(state):
        token = _instruction(work)
        if work["kind"] == liveness.DONE:
            state = replace(state, handled=(*state.handled, token))
        elif work["kind"] == liveness.LOST and token not in state.forgotten:
            state = replace(_forget(state, work), forgotten=(*state.forgotten, token))
    return state


def _skip(state: RunState) -> set[str]:
    return set(state.launched) | set(state.tried) | set(state.failed)


def _snap(state: RunState) -> Snapshot:
    if state.snapshot is None:
        raise TypeError("読み直しの前に写しを使った（判断の誤り）")
    return state.snapshot


def _launches(snap: Snapshot) -> list[Launch]:
    """写しから作る起動の手。終わったレーンのラッパーを止める手・起動できる行を始める手・回答の後の next を打たせる手と
    待ちが解けた行を起動し直す手・実行中のスプリントを中止させる手（それぞれ計画の並びの順）。

    待ちが解けた行の起動し直しは、回答の後の next と同じ続きの起動（行を始めた席のまま。上限の判定を通さない）で、
    キーは待ちの事象の番号を含む。同じスプリントに回答の後の next があれば作らない（1 行に続きの手は 1 つ。#4050 の I10）。"""
    starts = [Launch(lane, row) for lane, row in snap.wakeable]
    resumes = [Launch(lane, row, resume=sid, seq=seq) for lane, row, sid, seq in snap.answered]
    answered = {sid for _, _, sid, _ in snap.answered}
    resumes += [Launch(lane, row, resume=sid, seq=seq) for lane, row, sid, seq in snap.released if sid not in answered]
    halts = [Launch(lane, row, halt=True) for lane, row in snap.halts]
    goals = [Launch(lane, row, goal=sid) for lane, row, sid in snap.relaunch]
    return halts + starts + resumes + goals + [Launch(lane, row, cancel=sid) for lane, row, sid in snap.running]


def _relaunchable(state: RunState, act: Launch, policy: Policy) -> bool:
    """`/goal` を入れ直す再起動が、まだ打てるか（同じスプリントで起動できた回数が `Policy.attempts` 未満で、尽きていない）。"""
    done = sum(1 for h in state.history if h.key == act.key and h.ok)
    return act.key not in state.failed and done < policy.attempts


def _candidates(state: RunState, policy: Policy) -> list[Launch]:
    """起動してよいレーンの手（計画の並びの順）。止めた計画では、実行中のスプリントを中止させる手になる。

    指示がまだ済んでいない作業（#4575）は、回答の後・目標の再設定・中止の起動を候補にせず、消えた作業にだけ起動し直しの手を
    末尾に足す。"""
    snap = _snap(state)
    cancelling = snap.state == CANCELLED
    pending = {w["sid"] for w in _open_works(state)}
    acts = [a for a in _launches(snap) if a.halt or ((a.cancel is not None) == cancelling and a.sprint not in pending)]
    skip = _skip(state)
    acts += _recoveries(state)
    return [a for a in acts if a.key not in skip and (a.goal is None or a.recovery or _relaunchable(state, a, policy))]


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
        return first if first is not None else _after_all_ended(state, snap, policy)
    gone = _withdrawable(snap) if snap.state in WATCHED_STATES else []
    if gone:
        return loop.Next.step(gone[0], state)
    notices = _reportable(state, snap)
    if notices:
        return loop.Next.step(notices[0], state)
    if found:
        return loop.Next.step(found[0], state)
    assign = _assignable(snap, found, state.assign_failed)
    if assign is not None:
        return loop.Next.step(assign, state)
    if snap.state == CANCELLED and _cancels_given_up(state, snap):
        return _finish(state, OUTCOME_CANCEL_FAILED)
    if _touches_due(state, snap, policy):
        return loop.Next.step(Touches(), state)
    return loop.Next.step(Sleep(policy.poll), state)


def _touches_due(state: RunState, snap: Snapshot, policy: Policy) -> bool:
    """この読み直しで観測を打つか（最初の読み直しを含み `touches_every` 回に 1 回。写しの `urgent` が真なら毎回。同じ
    読み直しでは 1 回だけ）。"""
    every = policy.touches_every
    if not every or snap.state not in WATCHED_STATES or state.touched == state.observed:
        return False
    return snap.urgent or (state.observed - 1) % every == 0


def _after_touches(state: RunState, value: dict[str, Any], policy: Policy) -> loop.Next[Act, RunState]:
    """観測の後は読み直しの間隔の残りを待つ。その周で計画を完了できると分かれば、待たずに読み直す。"""
    state = replace(state, touched=state.observed)
    if value.get("completable"):
        return loop.Next.step(_observe(state, policy), state)
    elapsed = float(value["elapsed"]) if "elapsed" in value else 0.0
    return loop.Next.step(Sleep(max(0.0, policy.poll - elapsed)), state)


def _after_all_ended(state: RunState, snap: Snapshot, policy: Policy) -> loop.Next[Act, RunState]:
    """全行が終わり、終わったレーンのラッパーを止め終えた後の手（#4050 の決定 26・I7）。

    (1) 作り直しの待ちが猶予を越えていれば知らせを 1 回だけ打つ (2) 一覧に飛ばさない課題が残れば割り当てるか眠る
    (3) 一覧が空でも作り直しが済んでいなければ眠る (4) どれでもなければ完了にする。"""
    notice = _relist_notice(state, snap)
    if notice is not None:
        return loop.Next.step(notice, replace(state, noticed=(*state.noticed, notice.key)))
    if not_skipped(snap.idle, state.assign_failed):
        assign = _assignable(snap, [], state.assign_failed)
        return loop.Next.step(assign if assign is not None else Sleep(policy.poll), state)
    if snap.relist is not None and snap.relist.get("pending"):
        return loop.Next.step(Sleep(policy.poll), state)
    return loop.Next.step(Complete(skipped=state.assign_failed), state)


def _relist_notice(state: RunState, snap: Snapshot) -> Optional[Report]:
    """作り直しの待ちが猶予を越えた知らせ（開いた知らせと、知らせると決めたキーでは 2 回打たない）。"""
    got = snap.relist
    if got is None or not got.get("pending") or not got.get("overdue"):
        return None
    key = f"{RELIST_PREFIX}{got['ended']}"
    if key in state.noticed or key in snap.reported:
        return None
    return Report("", key, str(got.get("detail") or "最後の行の後の一覧の作り直しが済んでいない"), RELIST_PENDING)


def _after_assign(state: RunState, act: Assign, value: dict[str, Any], policy: Policy) -> loop.Next[Act, RunState]:
    """割り当ての結果。足せた・写しが古い（観測の後に一覧の調整か計画の停止が書かれた）なら読み直す。断られたら
    （課題, 項目の世代）を覚えて飛ばし、同じ世代では 1 回だけ知らせる。"""
    if value.get("ok") or value.get("stale"):
        return loop.Next.step(_observe(state, policy), state)
    state = replace(state, assign_failed=(*state.assign_failed, (act.issue, act.item_seq)))
    error = f"{act.key}: {value.get('detail')}"
    state = replace(state, errors=(*state.errors, error))
    if act.key not in state.noticed:
        notice = Report(f"i{act.issue}", act.key, f"一覧の課題 #{act.issue} をレーンとして足せない: {value.get('detail')}", LAUNCH_FAILED)
        state = replace(state, unreported=(*state.unreported, notice), noticed=(*state.noticed, act.key))
    pending = [u for u in state.unreported if u.key == act.key]
    if pending:
        return loop.Next.step(pending[0], state)
    return loop.Next.step(_observe(state, policy), state)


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
    """いま書く知らせ。動いている計画ではすべて、区切りで止めた計画では止まりと、前の起動の記録を忘れた再開の指示を持つ
    作業の続きの起動の失敗（#4575）だけ（ほかの起動できなかった起動は再開してから）。"""
    if snap.state == RUNNING:
        return list(state.unreported)
    if snap.state == PAUSED:
        sids = {instruction_sprint(t) for t in state.forgotten}
        instructed = [u for u in state.unreported if u.kind == LAUNCH_FAILED and any(_of_work(u.key, s) for s in sids)]
        return [u for u in state.unreported if u.kind == LANE_STALLED or u in instructed]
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


# 動いている行の続きの起動（回答の後の next・/goal の入れ直し・再開の指示による起動し直し）のキーの接頭辞
CONTINUE_PREFIXES = (NEXT_PREFIX, GOAL_PREFIX, RECOVER_PREFIX)


def _continued(state: RunState) -> frozenset[tuple[str, str]]:
    """前の読み直しの後に起動できた、動いている行の続きの起動の（レーン, 行）。"""
    last = {h.key: h for h in state.history if h.key in state.tried}
    return frozenset((h.lane, h.row) for h in last.values() if h.ok and h.key.startswith(CONTINUE_PREFIXES))


def _notice_stalls(state: RunState, policy: Policy, continued: frozenset[tuple[str, str]] = frozenset()) -> RunState:
    """写しの止まりのうち、まだ知らせると決めていないものを知らせる前の知らせ（`unreported`）に置く。

    `/goal` を入れ直して再起動できるレーン（#3243）と、再開の指示で起動し直すレーン（#4575）は、起動し直しが尽きるまで
    知らせない。続きを起動した直後の読み直しでは、ラッパーの一覧に前の起動の止まった姿が残るので、その行の止まりを
    知らせない（`continued`。#2629）。次の読み直しでも止まっていれば知らせる。
    """
    snap = _snap(state)
    goals = (Launch(lane, row, goal=sid) for lane, row, sid in snap.relaunch)
    relaunching = {a.lane for a in goals if _relaunchable(state, a, policy)}
    relaunching |= {a.lane for a in _recoveries(state) if a.key not in state.failed}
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
        if act.recovery:
            # 起動し直しが成功した（ラッパーが既に動いていて打たなかった場合も含む）。同じ指示では起動し直さない（I2）
            done = [_instruction(w) for w in _open_works(state) if w["sid"] == act.sprint]
            state = replace(state, handled=(*state.handled, *done))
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
    """読み直しの手。`/goal` の再起動を使い切ったスプリントを `spent` に載せ（アカウントを確かめ直さない）、済んだ再開の
    指示を `settled` に載せる（分類し直さない）。"""
    goals = dict.fromkeys(sid for h in state.history if (sid := _goal_sprint(h.key)) is not None)
    return Observe(tuple(sid for sid in goals if not _relaunchable(state, Launch("", "", goal=sid), policy)), state.handled)


def decide(policy: Policy, state: RunState, done: Optional[Done]) -> loop.Next[Act, RunState]:
    """前の手の結果を受けて次の手を返す。"""
    if done is None or isinstance(done.act, Sleep):
        return loop.Next.step(_observe(state, policy), state)
    if isinstance(done.act, Observe):
        snap = Snapshot.of(done.value)
        continued = _continued(state)
        reread = replace(_reopen_closed(state, snap), snapshot=snap, tried=(), observed=state.observed + 1)
        fresh = _expire_launched(_settle(reread), policy)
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
    if isinstance(done.act, Assign):
        return _after_assign(state, done.act, done.value, policy)
    if isinstance(done.act, Complete):
        # 完了を書けなかった（排他の中の読み直しで、一覧か作り直しの待ちが残った）ら、次の観測までの間を置く
        return _finish(state, OUTCOME_COMPLETED) if done.value else loop.Next.step(Sleep(policy.poll), state)
    if isinstance(done.act, Touches):
        return _after_touches(state, done.value, policy)
    raise TypeError(f"知らない手: {done.act!r}")
