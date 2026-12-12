"""レーンの生死の判定（#3097・N3）: 実行中の行を持つレーンが動いているか・正常に待っているか・止まったかを 1 つに決める。

DB もプロセスも読まない純粋な関数である。材料は 3 つで、読むのは呼び手（耐久ワークフローの読み直しと `ndf lanes status`）:

- レーンのステートマシンの行（`LaneRow`）: 実行中か・回答が載った後に next を待っているか
- スプリントのステートマシンの待ち（`ndf progress wait <ID> --timeout 0` の結果）: 承認ゲートの回答を待っている（`gate`）・
  工程を流す作業が動いている（`working`）・conductor の手を待っている（`idle`）・読めない（`unknown`）
- ラッパーの一覧の行（`ndf relay ls` の 1 行）: 動いているか・ラッパーの状態（`running`・`waiting`・`stalled`）と理由・
  止まりの原因（`stall`。質問の止まりは `ask`）。
  一覧を読めなかった回は `listed` を偽にする

判定の規則（上から先に当たったもの）:

1. 実行中の行が無い → `idle`（判定しない）
2. 回答が載った後に next が打たれていない → `resuming`（耐久ワークフローが conductor を再起動する。止まりにしない）
2a. フェーズの待ちが解けていない（`LaneRow.holding`） → `held`（正常な待ち。スプリントもラッパーも読まず、止まりとして知らせない。#4050）
3. ラッパーが動いていて、質問の止まり（`stall` が `ask`。載せられない質問か拒否が続いた質問で子を止めた）→ `ask_stalled`
   （#4304 の I4。承認ゲートの待ちより先に判定する。`/goal` の入れ直しの対象にしない）
4. スプリントが承認ゲートや質問の回答を待っている → `waiting_answer`（正常な待ち。止まりとして知らせない）
5. ラッパーの一覧を読めなかった・スプリントの待ちを読めなかった → `unknown`（一覧に無いことを止まりと読まない）
6. ラッパーが動いていて状態が `stalled`（認証の失敗で `/goal` が外れた など） → `stalled`（ラッパーの理由を添える）
7. ラッパーが動いていて、conductor が応答を終え、バックグラウンドの作業が無いまま `parallel-run.idle` の秒を過ぎた → `idle_conductor`
   （#4036。活動（`Activity`）を読めなければ当たらない）
8. ラッパーが動いている → `alive`
9. スプリントの工程を流す作業が動いている → `working`（conductor が落ちても作業は続く。終わってから止まりになる）
10. ほか（ラッパーが一覧に無い・止まっていて、スプリントは conductor の手を待つ） → `ended`

止まりとして知らせるのは `stalled`・`ask_stalled`・`ended`・`idle_conductor` だけである（`STALL_KINDS`）。

`stalled`（認証の失敗で `/goal` が外れた）のレーンは、子を起動するアカウントが使える（`Probes.account_ok`）なら、
耐久ワークフローが `/goal` を入れた入力で再起動する（#3243）。使えなければ止まりとして知らせる。

再開の指示（#4575）のあった実行中の作業は、生死の判定と別に `classify` で済ませる（`done`）・持ち越す（`carry`）・
消えた（`lost`）に分ける。当てる順と結果の区分が生死の判定と違うため、別の関数にする。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, NamedTuple, Optional

from ndf.contracts import causes, limits, result
from ndf.progress.lane.types import LaneRow

# 判定の種類
IDLE, RESUMING, WAITING_ANSWER, UNKNOWN, STALLED, ALIVE, WORKING, ENDED = (
    "idle",
    "resuming",
    "waiting_answer",
    "unknown",
    "stalled",
    "alive",
    "working",
    "ended",
)
IDLE_CONDUCTOR = "idle_conductor"
ASK_STALLED = "ask_stalled"
# フェーズの待ちの行（#4050）。待ちが解けて行がフェーズに入るまで、止まりとして知らせない
HELD = "held"
# 止まりとして知らせる判定
STALL_KINDS = (STALLED, ASK_STALLED, ENDED, IDLE_CONDUCTOR)
# 何もしていないとみなすまでの秒を持つ方針（`contracts/limits/parallel-run.idle.json`）
IDLE_POLICY = "parallel-run.idle"
# スプリントのステートマシンの待ち（`sprint_state_of` が `ndf progress wait` の結果から決める）
SPRINT_GATE, SPRINT_WORKING, SPRINT_IDLE, SPRINT_UNKNOWN = "gate", "working", "idle", "unknown"
# ラッパーの状態のうち、止まりと読むもの（`ndf relay ls` の `state`）と、質問の止まりの原因（`stall`）
WRAPPER_STALLED = "stalled"
WRAPPER_STALL_ASK = "ask"
# 再開の指示のあった作業の分類（`classify`）: 済ませる・持ち越す・消えた
DONE, CARRY, LOST = "done", "carry", "lost"


@dataclass(frozen=True)
class Liveness:
    """1 本のレーンの判定。`kind` は判定の種類、`reason` は人が読む理由、`row` と `sprint_id` は判定した行。"""

    kind: str
    reason: str
    row: Optional[str] = None
    sprint_id: Optional[str] = None
    # `idle_conductor` のときだけ入る: 最後に動いた時刻（UNIX 時刻）と、まだ走っているとみなすバックグラウンドの作業の数
    moved_at: Optional[float] = None
    background: Optional[int] = None

    @property
    def stall(self) -> bool:
        return self.kind in STALL_KINDS

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "reason": self.reason,
            "row": self.row,
            "sprint_id": self.sprint_id,
            "stall": self.stall,
            "moved_at": self.moved_at,
            "background": self.background,
        }


@dataclass(frozen=True)
class Activity:
    """conductor の活動（#4036）。`turn_done` は最後の応答が終わったか、`moved` は最後の応答と終わったバックグラウンドの作業の
    時刻のうち最も遅いもの（UNIX 時刻）、`background` は終わったバックグラウンドの作業を除いた数（確かめられなければ None）。"""

    turn_done: bool
    moved: Optional[float]
    background: Optional[int]


def idle_after() -> float:
    """何もしていないとみなすまでの秒（`contracts/limits/parallel-run.idle.json`）。"""
    return limits.seconds(IDLE_POLICY)


def _idle_for(activity: Optional[Activity], now: float) -> Optional[float]:
    """応答を終え、バックグラウンドの作業が無いまま閾値を過ぎていれば、最後に動いてからの秒。当たらなければ None。"""
    if activity is None or not activity.turn_done or activity.background != 0 or activity.moved is None:
        return None
    quiet = now - activity.moved
    return quiet if quiet >= idle_after() else None


def working_result(out: Mapping[str, Any]) -> bool:
    """`ndf progress wait <ID> --timeout 0` の結果が、工程の処理がまだ動いていることを表すか（停止で、停止理由が `wait_timeout`）。

    この条件はここだけに書く（生死の判定と再開の指示の分類が同じ条件を使う）。"""
    return out.get("status") == result.STOPPED and causes.kind_of(out.get("cause")) == "wait_timeout"


def sprint_state_of(out: Optional[Mapping[str, Any]]) -> str:
    """`ndf progress wait <ID> --timeout 0` の結果 JSON から、スプリントの待ちの種類を決める。読めなければ `unknown`。"""
    if not out:
        return SPRINT_UNKNOWN
    status = out.get("status")
    if status == result.GATE:
        return SPRINT_GATE
    if working_result(out):
        return SPRINT_WORKING
    return SPRINT_IDLE if status in (result.OK, result.STOPPED) else SPRINT_UNKNOWN


def wrapper_running(row: Optional[Mapping[str, Any]]) -> bool:
    """ラッパーの一覧（`ndf relay ls`）の行が動いているか（一覧に無ければ None で、動いていない）。"""
    return bool(row and row.get("running"))


def _before_wait(row: LaneRow, wrapper: Optional[Mapping[str, Any]]) -> Optional[Liveness]:
    """スプリントの待ちより先に決まる判定（`judge` の順 2・2a・3）。当たらなければ None。"""
    key, sid = row.key, row.sprint_id
    if row.awaiting_next:
        return Liveness(RESUMING, "回答が載った後の next を conductor が打つのを待つ（耐久ワークフローが再起動する）", key, sid)
    if row.holding:
        return Liveness(HELD, "行がフェーズの待ちにいる（待つ先が終われば耐久ワークフローが起動し直す）", key, sid)
    if wrapper_running(wrapper) and wrapper is not None and wrapper.get("stall") == WRAPPER_STALL_ASK:
        return Liveness(ASK_STALLED, f"conductor のラッパーが質問で止まっている: {wrapper.get('reason') or '理由の記録が無い'}", key, sid)
    return None


def judge(
    row: Optional[LaneRow],
    sprint: str,
    wrapper: Optional[Mapping[str, Any]],
    listed: bool,
    activity: Optional[Activity] = None,
    now: Optional[float] = None,
) -> Liveness:
    """1 本のレーンの生死を決める。`row` はレーンの実行中の行（無ければ None）、`sprint` は `sprint_state_of` の値、
    `wrapper` はラッパーの一覧の行（一覧に無ければ None）、`listed` は一覧を読めたか、`activity` は conductor の活動
    （読まなければ None）、`now` は判定の時刻（省けば今の時刻）。"""
    if row is None:
        return Liveness(IDLE, "実行中の行が無い")
    key, sid = row.key, row.sprint_id
    early = _before_wait(row, wrapper)
    if early is not None:
        return early
    if sprint == SPRINT_GATE:
        return Liveness(WAITING_ANSWER, "スプリントが承認ゲートか質問の回答を待っている", key, sid)
    if not listed or sprint == SPRINT_UNKNOWN:
        return Liveness(UNKNOWN, "ラッパーの一覧かスプリントの待ちを読めない", key, sid)
    running = wrapper_running(wrapper)
    if running and wrapper is not None and wrapper.get("state") == WRAPPER_STALLED:
        return Liveness(STALLED, f"conductor のラッパーが止まっている: {wrapper.get('reason') or '理由の記録が無い'}", key, sid)
    quiet = _idle_for(activity, time.time() if now is None else now) if running else None
    if quiet is not None and activity is not None:
        reason = f"conductor が応答を終えてから {int(quiet // 60)} 分、バックグラウンドの作業が無いまま動いていない"
        return Liveness(IDLE_CONDUCTOR, reason, key, sid, activity.moved, activity.background)
    if running:
        return Liveness(ALIVE, "conductor のラッパーが動いている", key, sid)
    if sprint == SPRINT_WORKING:
        return Liveness(WORKING, "conductor のラッパーは無いが、スプリントの工程を流す作業が動いている", key, sid)
    return Liveness(ENDED, "conductor のラッパーが動いておらず、スプリントは conductor の手を待っている", key, sid)


def notice_prefix(lane: str, row: Optional[str]) -> str:
    """レーン `lane` の行 `row` の止まりの知らせのキーの接頭辞（判定の種類を除いた部分）。"""
    return f"stall:{lane}/{row}:"


def notice_key(lane: str, verdict: Liveness) -> str:
    """止まりの知らせのキー。同じレーン・同じ行・同じ判定では 1 回だけ知らせ、行か判定が変われば新しいキーになる。"""
    return f"{notice_prefix(lane, verdict.row)}{verdict.kind}"


class Materials(NamedTuple):
    """再開の指示のあった作業 1 つの分類の材料。`listed` はラッパーの一覧を読めたか、`running` は期待する名前のラッパーが
    動いているか、`cancelled` は計画が中止か、`awaiting` は回答の後の続きを待つ作業か（`LaneRow.awaiting_next`）、`asking` は
    そのレーンの質問かリリース承認のリクエストが開いているか、`sprint` は順 4 の値（`SPRINT_UNKNOWN`・`SPRINT_WORKING`・
    `SPRINT_IDLE`）を返す引数なしの関数（順 1〜3 で決まれば呼ばない）。"""

    listed: bool
    running: bool
    cancelled: bool
    awaiting: bool
    asking: bool
    sprint: Callable[[], str]


def classify(m: Materials) -> str:
    """再開の指示のあった作業を、上から先に当たった区分へ分ける（#4575 の設計書「指示のあった作業の分類」）。

    1. ラッパーの一覧を読めない → `carry`
    2. 期待する名前のラッパーが動いている → `done`
    3. 計画が中止でなく、回答の後の続きを待つ作業でもなく、そのレーンの質問かリリース承認のリクエストが開いている → `carry`
    4. スプリントの記録を読めない。または、計画が中止でなく、工程の処理が動いている → `carry`
    5. ほか → `lost`

    中止した計画に順 3 と順 4 の「動いている」を当てないのは、中止が残った作業を止める操作で、終わった計画には回答も
    リクエストを閉じる事象も書けないためである。"""
    if not m.listed:
        return CARRY
    if m.running:
        return DONE
    if not m.cancelled and not m.awaiting and m.asking:
        return CARRY
    sprint = m.sprint()
    if sprint == SPRINT_UNKNOWN or (not m.cancelled and sprint == SPRINT_WORKING):
        return CARRY
    return LOST


def running_row(rows: list[LaneRow]) -> Optional[LaneRow]:
    """レーンの実行中の行（スプリントの ID が付いたもの）。無ければ None。"""
    return next((r for r in rows if r.active), None)


@dataclass(frozen=True)
class Probes:
    """判定の材料を読む口。`wrapper_name` はレーン名からラッパーの名前、`wrappers` はラッパーの一覧（読めなければ None）、
    `sprint` はスプリントの ID から `ndf progress wait --timeout 0` の結果（読めなければ None）、`account_ok` は
    子を起動するアカウントが使えるか（`stalled` のレーンを再起動するか。#3243）、`activity` はレーン名から conductor の
    活動（読まなければ None。#4036）。"""

    wrapper_name: Callable[[str], str]
    wrappers: Callable[[], Optional[Mapping[str, Mapping[str, Any]]]]
    sprint: Callable[[str], Optional[Mapping[str, Any]]]
    account_ok: Callable[[], bool] = lambda: False
    activity: Callable[[str], Optional[Activity]] = lambda _: None


def judge_lanes(lanes: Mapping[str, list[LaneRow]], probes: Probes, now: Optional[float] = None) -> dict[str, Liveness]:
    """全レーンの判定。材料（ラッパーの一覧・スプリントの待ち）は、判定に要るレーンがあるときだけ読む。
    活動は、活動を見ずに `alive` と決まるレーン（ラッパーが動いている）だけ読む。"""
    rows = {name: running_row(r) for name, r in lanes.items()}
    needs = [name for name, row in rows.items() if row is not None and not row.awaiting_next and not row.holding]
    table = probes.wrappers() if needs else {}
    out: dict[str, Liveness] = {}
    for name, row in rows.items():
        if row is None or name not in needs or row.sprint_id is None:
            out[name] = judge(row, SPRINT_UNKNOWN, None, False)
            continue
        sprint = sprint_state_of(probes.sprint(row.sprint_id))
        wrapper = table.get(probes.wrapper_name(name)) if table is not None else None
        verdict = judge(row, sprint, wrapper, table is not None)
        out[name] = judge(row, sprint, wrapper, True, probes.activity(name), now) if verdict.kind == ALIVE else verdict
    return out
