"""計画を進める耐久ワークフローの判断（`ndf.progress.plan.run_decide`）が返す手と、知らせの種類・起動のキー（#3097）。

DB も DBOS も読まない値の型だけを持つ。判断の決まりは `run_decide` の docstring にあり、名前は `run_decide` からも読める。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Optional, Union

from ndf.progress.lane.types import PAUSED

# 耐久ワークフローの終わりの語
OUTCOME_COMPLETED, OUTCOME_STOPPED, OUTCOME_CANCEL_FAILED = "completed", "stopped", "cancel_failed"
# 区切りで止めた計画の終わりは、計画の状態と同じ語にする
OUTCOME_PAUSED = PAUSED
# 終えた後に同じ計画で打ち直したら、次の番号の ID で新しく始める終わり（中止を試し直す・再開した計画を続ける）
OUTCOMES_RESTARTABLE = (OUTCOME_CANCEL_FAILED, OUTCOME_PAUSED)
# 待機を出る手が予約を戻した結果のキーと、戻した事由（`standby_returned` の `cause`）。画面へ返送した後に予約の `act` を持つ
# `row_resumed` が無いままラッパーが消えた（`VANISHED`。#5151 の r2-4・r2-5）・一部だけ受領した（`PARTIAL`）。どちらも判断は
# 計画を読み直してから次の手を選ぶ（戻した待ちが写しにまだ載っていない。#5151 の r8-1）
VANISHED, PARTIAL = "vanished", "partial"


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


def instruction_token(sid: Any, seq: Any) -> str:
    """再開の指示の文字列 `<子の ID>:<番号>` を組み立てる。"""
    return f"{sid}:{seq}"


def instruction_sprint(token: str) -> str:
    """再開の指示の文字列 `<子の ID>:<番号>` から子の ID を取り出す。"""
    return token.rsplit(":", 1)[0]


def _of_work(key: str, sid: str) -> bool:
    """起動のキーが、スプリント `sid` の続きの起動（回答の後・中止・目標の再設定・起動し直し）のものか。"""
    exact = (_continue_key(cancel=sid), _continue_key(goal=sid), _continue_key(goal=sid, recovery=True))
    return key.startswith(_next_stem(sid)) or key in exact


@dataclass(frozen=True)
class Launch:
    """レーン `lane` の conductor を、行 `row` を始める入力で起動する手。`cancel` があればそのスプリントを中止する入力、
    `resume` があればそのスプリントへ回答の後の next を打つ入力（`seq` は回答の事象の番号）で起動する。`recovery` は再開の
    指示による起動し直し（#4575）で、`goal` を持つ場合のキーは `recover:<ID>`、ほかのキーは指示の無い起動と同じ。`lost` は待ちが残るまま
    ラッパーが消えた待機レーンへの `/goal` の入れ直し（#5151）で、キーは `goal` の入れ直しと同じ。`recovery` と `lost` の起動は、打つ直前と
    リレーハブの処理の時に対象のラッパーが動いていれば、置き換えも起動もしない（消えた後に利用者が手で戻した conductor を止めない）。"""

    lane: str
    row: str
    cancel: Optional[str] = None
    resume: Optional[str] = None
    seq: int = 0
    halt: bool = False
    goal: Optional[str] = None
    recovery: bool = False
    lost: bool = False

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
class Leave:
    """待機レーン `lane` の行 `row`（スプリント `sprint`）が待機を出る手（#5151）。解けた待ち `covers`（理由, キー）を 1 つの予約で覆い、
    返送か続きの起動を打つ。`requests` は覆う承認のリクエストのキー（計画の並びの順）、`reserved` は引き継ぐ予約の手のキー、`spent` は
    試行が尽きて戻されたキーについての（キー, 戻した予約の手のキー）。`route` は開いた質問へ返送を試すか（`deliver`）、続きの起動だけか
    （`launch`）、`left` はこの手で使える試行の残り（1 以上）、`counted` はこのキーで最後に失敗に数えた試行の `standby_tried` の番号。
    `vanished` は読み直した時にレーンのラッパーが動いていなかったか。真なら続きの起動は消えたラッパーの回復で、ハブが処理する時に
    対象が動いていれば止めも起動もしない（`--if-absent`。予約を戻した後に利用者が手で戻した conductor を止めない。#5151 の r8-2）。

    `key` は (1) `reserved` があればその値、(2) 覆うキーがすべて `spent` に載り、載った手のキーがすべて同じならその値、
    (3) ほかは回答の後の起動のキー（`_next_key(sprint, seq)`）。同じ回答からは同じキーになり、受け入れ条件 9 の重複を防ぐ。"""

    lane: str
    row: str
    sprint: str
    seq: int
    covers: tuple[tuple[str, str], ...]
    requests: tuple[str, ...]
    reserved: Optional[str] = None
    spent: tuple[tuple[str, str], ...] = ()
    route: Literal["deliver", "launch"] = "launch"
    left: int = 1
    counted: Optional[int] = None
    vanished: bool = False

    @property
    def key(self) -> str:
        if self.reserved is not None:
            return self.reserved
        acts = {act for _, act in self.spent}
        if len(acts) == 1 and {key for _, key in self.covers} <= {key for key, _ in self.spent}:
            return next(iter(acts))
        return _next_key(self.sprint, self.seq)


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
# まとめたリリースの承認を利用者へ問うリクエストの種類。中身の `pr`（版上げの PR）・`head`（提示した HEAD）・
# `material_sha256`（承認資料の SHA-256）は、回答の記録（`ndf lanes answer`）が承認の証跡を書くのに読む
RELEASE_READY = "release_ready"
# 最後の行の終わりの後の一覧の作り直しが済んでいないことの知らせ（中身は launch_failed と同じ形で、知らせのキーは `relist:<番号>`）
RELIST_PENDING = "relist_pending"
RELIST_PREFIX = "relist:"
# ディスクの空きが下限を下回り、行を始める起動を待たせていることの知らせ（リクエストの中身の kind と知らせのキーの両方。#5008）
DISK_LOW = "disk_low"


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


# 回答を返送できない（上限の回数まで渡せないか、渡してもレーンが受け取らない）ことを知らせるリクエストの種類（#4304）
DELIVERY_FAILED = "delivery_failed"


@dataclass(frozen=True)
class Deliver:
    """回答か結果を記録したリクエスト `request` を、レーン `lane` の作業 `row`（特定できなければ空の文字列）へ返送する手（#4304）。
    `close` が真なら、受け取った記録（レーンの作業が空なら渡した記録）を確かめて閉じる手。"""

    request: str
    lane: str
    row: str
    close: bool = False


@dataclass(frozen=True)
class Release:
    """PR をマージしたレーン `lane` の作業 `row`（スプリント `sprint_id`）の触る場所を、計画の検査の I13 の比較から外す手（#4304 の I6）。
    `restore` が真なら、外した後に工程を開き直した作業を比較へ戻す手。作業そのものは計画から外さない。"""

    lane: str
    row: str
    sprint_id: str
    restore: bool = False


@dataclass(frozen=True)
class Order:
    """開いている触る場所の重なりの知らせ `request` に、既定の順序（`rules.default_order`）を付ける手（#4304 の決定 10）。"""

    request: str


@dataclass(frozen=True)
class Lift:
    """既定の順序が足した `after` のうち、外せるものを外す手（#5298）。何を外すかは書き込みの側がロックの下で決める。"""


# まとめたリリースの進み（`release_assemble.PHASES`）のうち、組み立てを進める語（組み立ての前で対象がある・組み立て中）
PHASE_NONE, PHASE_ASSEMBLING = "none", "assembling"
ASSEMBLE_PHASES = (PHASE_NONE, PHASE_ASSEMBLING)


@dataclass(frozen=True)
class Assemble:
    """まとめたリリースの組み立てを 1 つ進める手（#4304 の決定 11）。`batch` は観測の時点の組み立ての並び（`release_assemble.phase`）。
    `failure` があれば、進めずに打ち切る（続いた失敗の最後の 1 回の結果を `release_stuck` に載せる）。"""

    batch: tuple[str, ...]
    failure: Optional[dict[str, Any]] = None


# まとめたリリースの進みのうち、承認の質問と承認の後の手を進める語（質問を出している間・回答の後で結果の記録の前・記録の後でクローズか
# 片付けの前）。質問の間も観測のたびに、まとめたスプリントの PR の HEAD を照らす（#5119 の I6）
PHASE_READY, PHASE_ANSWERED, PHASE_SETTLING = "ready", "answered", "settling"
SETTLE_PHASES = (PHASE_READY, PHASE_ANSWERED, PHASE_SETTLING)
# 写しの `release` の、質問の間（`ready`）に HEAD を照らす PR（開始の記録の `prs`）がある世代かのキー。無ければ `Settle` を出さない
WATCHED = "watched"


@dataclass(frozen=True)
class Settle:
    """回答を記録した `release_ready`（キー `ready`）の、マージの起動・結果の記録・片付けを 1 つ進める手（#4304 の決定 11）。
    `failure` があれば、進めずに知らせる（続いた失敗の最後の 1 回の結果を `release_waiting` に載せる）。"""

    ready: str
    failure: Optional[dict[str, Any]] = None


@dataclass(frozen=True)
class CloseDisk:
    """開いている `disk_low` のリクエストを、空きの待ちが無くなったので閉じる手（#5008）。"""


@dataclass(frozen=True)
class Touches:
    """レーンの触る場所の観測を 1 周打つ手（#4295）。"""


Act = Union[
    Observe, Launch, Leave, Complete, Assign, Report, Withdraw, CloseDisk, Deliver, Release, Order, Lift, Assemble, Settle, Touches, Sleep
]
