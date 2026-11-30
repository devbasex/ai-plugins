"""レーンのステートマシンの型（#3097）: 計画のステートマシンとレーンのステートマシンの畳み込みの結果と、行の状態の語。DB を読まない。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

# 計画のステートマシンの中の、計画そのものの行のキー（規則・形の番号を持つ）。レーン名の形に当たらない語にする
PLAN_ROW = "@plan"
# 行の状態の語（コントラクト progress.json の row_states.lane。計画の状態 table_states.plan も同じ語）
PENDING, RUNNING, COMPLETED, CANCELLED = "pending", "running", "completed", "cancelled"
# 計画だけが持つ状態: 区切りで止めた（実行中の行は終わりまで流し、次の行を起動しない。同じ名前で再開できる）
PAUSED = "paused"
DONE_STATES = (COMPLETED, CANCELLED)
# レーンの状態の語のうち、行の状態に無いもの（after 待ち）
WAITING_AFTER = "waiting_after"
# まとめたリリースが止まったことを知らせるリクエストの種類。閉じると `ready` が指すリクエストの起動の記録が空に戻る
RELEASE_STUCK = "release_stuck"


@dataclass(frozen=True)
class LaneSpec:
    """計画のステートマシンのレーンの行。`after` の要素は `<レーン>`（レーンの全行）か `<レーン>/<行のキー>`。

    `sprint_plan` と `goal` は、最初の順番表を作業から作ったレーンが指したスプリント実行計画の名前と目標（#4550）。
    """

    name: str
    machine_id: str
    kind: str
    touches: tuple[str, ...]
    after: tuple[str, ...] = ()
    repo: Optional[str] = None
    sprint_plan: Optional[str] = None
    goal: Optional[str] = None


@dataclass(frozen=True)
class Request:
    """レーンの側からオーガナイザーへのリクエスト（`request_opened`）。閉じたら `closed` に理由を持つ。

    `answer` は回答の記録（`request_answered`。`result`・`reason`・`by`・`row`・`sprint_id`）、`delivered` は回答を渡した記録の
    `via`（`answer_delivered`）、`level` は閉じるときに指定した上げる桁、`dispatched` はマージの起動の記録（`release_dispatched`）。
    """

    key: str
    lane: Optional[str]
    body: dict[str, Any]
    reason: Optional[str]
    closed: Optional[str] = None
    # まとめたリリースの結果（result・version・release・batch。released では store・delivery も）。`release_recorded` か、
    # 回答で閉じた `request_closed` が置く。結果の無いリクエストは None
    release: Optional[dict[str, Any]] = None
    answer: Optional[dict[str, Any]] = None
    delivered: Optional[str] = None
    level: Optional[str] = None
    dispatched: Optional[dict[str, Any]] = None


@dataclass(frozen=True)
class PlanView:
    """計画のステートマシンの畳み込み。"""

    machine_id: str
    name: str
    state: str
    rules: tuple[str, ...]
    formats: dict[str, Any]
    ndf_version: Optional[str]
    lanes: dict[str, LaneSpec] = field(default_factory=dict)
    requests: dict[str, Request] = field(default_factory=dict)
    repo: Optional[str] = None
    # 作成に渡した計画のファイルの種類と要約（created の source。#4550 の前に作った計画は None）
    source: Optional[dict[str, Any]] = None
    # 触る場所を外したレーンの作業（レーン, 行のキー）
    released: frozenset[tuple[str, str]] = frozenset()
    # レーンが自分で決めた質問の記録（`lane_decided` の中身にレーンの名前を足した値）。書いた順
    decided: tuple[dict[str, Any], ...] = ()
    # まとめたリリースの組み立ての開始の記録（`release_assembly_started` の中身）。書いた順
    assemblies: tuple[dict[str, Any], ...] = ()

    def open_requests(self) -> list[Request]:
        return [r for r in self.requests.values() if r.closed is None]

    def lane_repo(self, name: str) -> Optional[str]:
        """レーンが動くリポジトリ。`repo` を定義しないレーンは計画のリポジトリ（`repo`）で動く。

        同じリポジトリかの判定（計画の決まりの検査と起動）はこの値どうしを比べる唯一の規則である。
        """
        declared = self.lanes[name].repo
        return declared if declared is not None else self.repo


@dataclass(frozen=True)
class LaneRow:
    """レーンのステートマシンの行（スプリント 1 つ）。`answered_seq`・`resumed_seq` は回答と next のマーカーの事象の番号、
    `recovery_seq` は最後の再開の指示（`row_recovery_requested`。#4575）の事象の番号で、指示が無ければ 0。

    `work` と `touches` は、スプリント実行計画の作業から作った行の作業の名前と触る場所（#4550。それ以外の行は None）。
    """

    key: str
    input: dict[str, Any]
    state: str
    sprint_id: Optional[str] = None
    reason: Optional[str] = None
    answered_seq: int = 0
    answered_at: Optional[datetime] = None
    resumed_seq: int = 0
    recovery_seq: int = 0
    work: Optional[str] = None
    touches: Optional[tuple[str, ...]] = None

    @property
    def live(self) -> bool:
        return self.state in (PENDING, RUNNING)

    @property
    def active(self) -> bool:
        """スプリントの ID が付いた実行中の行か（動いているスプリントとみなす行）。"""
        return self.state == RUNNING and bool(self.sprint_id)

    @property
    def awaiting_next(self) -> bool:
        """回答が載った後に conductor がまだ `ndf progress next` を打っていない実行中の行か。"""
        return self.state == RUNNING and self.answered_seq > self.resumed_seq

    def stalled(self, now: datetime, grace_seconds: float) -> bool:
        """回答の後の next 待ちのまま、回答が載ってから猶予の秒以上たったか（載った時刻が無ければ 0 秒とみなす）。"""
        if not self.awaiting_next:
            return False
        waited = (now - self.answered_at).total_seconds() if self.answered_at else 0.0
        return waited >= grace_seconds

    @property
    def args(self) -> list[Any]:
        """行の入力の args（無ければ空）。"""
        return list(self.input["args"]) if "args" in self.input else []

    def issues(self) -> set[int]:
        return set(self.input["issues"]) if self.input.get("kind") == "sprint" else set()


@dataclass(frozen=True)
class RowSeed:
    """作成するレーンの最初の行の種。`work` と `touches` は作業から作る行だけが持つ（#4550）。"""

    input: dict[str, Any]
    work: Optional[str] = None
    touches: Optional[tuple[str, ...]] = None


Lanes = Mapping[str, list[LaneRow]]
