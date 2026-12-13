"""計画を進める耐久ワークフローの判断の状態（`RunState`）と、その設定（`Policy`）・記録の行（`LaunchTry`・`Stall`）（#3097）。

`run_decide` と、そこから切り出した判断（`deliver_decide`）がともに読む。どちらも相手を読むと import の輪になるので、
共通の型と読み口をここに置く。DB も DBOS も読まない。判断のモジュールからも同じ名前で読める。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, NamedTuple, Optional

from ndf.progress.lane.types import PAUSED, RUNNING
from ndf.progress.plan.run_acts import Report
from ndf.progress.plan.run_snapshot import Snapshot

# 結果の項目名: 起動したレーン（耐久ワークフローの結果と、待機を出る手の結果が使う）
LAUNCHED = "launched"


@dataclass(frozen=True)
class Policy:
    """読み直しの間隔の秒と、レーン 1 つの起動を打つ回数（最初の 1 回を含む）。"""

    poll: float
    attempts: int
    # 起動してから行が実行中になるまでを待つ秒。越えたら起動の失敗の 1 回として数える
    up: float = float("inf")
    # 読み直しの何回に 1 回、触る場所を観測するか。0 は観測しない（#4295）
    touches_every: int = 0
    # 返送を打つ回数（失敗がこの回数に達したら `delivery_failed` で知らせる）と、渡してから受け取った記録を待つ秒（#4304）
    deliver_attempts: int = 3
    deliver_grace: float = float("inf")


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
    # 返送の（リクエスト, 失敗の回数, 渡してからの観測の回数）（#4304）
    delivered: tuple[tuple[str, int, int], ...] = ()
    # まとめたリリースの手（組み立て・承認の後）が続けて失敗した回数。2 つの手は同じ観測で出ないので 1 つで数える
    assemble_fails: int = 0
    # この観測の後に `Lift` を打ったか（#5298）
    lifted: bool = False
    # この周に待機を出る手が稼働上限（`machine-lanes`・`machine-total`）で待ったか（#5151）。読み直しで偽に戻す。排他の待ち・確認の待ちでは立てない
    standby_waited: bool = False
    # 待機を出る手のキーごとに、最後に失敗に数えた試行の `standby_tried` の番号（#5151）。同じ試行を 2 回数えないために使う
    unreceived: tuple[tuple[str, int], ...] = ()
    # この読み直しでディスクの空きのために待たせた行を始める起動のキー（#5008）。読み直しで空に戻す
    disk_waits: tuple[str, ...] = ()

    def count(self, key: str) -> int:
        return next((n for k, n in self.attempts if k == key), 0)

    def delivery(self, request: str) -> tuple[int, int]:
        """返送の（失敗の回数, 渡してからの観測の回数）。数えていなければ (0, 0)。"""
        return next(((f, w) for r, f, w in self.delivered if r == request), (0, 0))

    def as_result(self) -> dict[str, Any]:
        return {"outcome": self.outcome, LAUNCHED: list(self.started), "failed": list(self.failed), "errors": list(self.errors)}


def _snap(state: RunState) -> Snapshot:
    if state.snapshot is None:
        raise TypeError("読み直しの前に写しを使った（判断の誤り）")
    return state.snapshot


# 実行中の行の生死を判定し、止まりの知らせを書いて閉じる計画の状態（区切りで止めた計画も実行中の行を流す）
WATCHED_STATES = (RUNNING, PAUSED)
