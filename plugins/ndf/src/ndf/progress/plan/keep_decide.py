"""見守りプロセス（`ndf lanes keep`。#4304）の判断。ファイルも時計も読まない純粋な関数である。

見守りプロセス（`ndf.progress.plan.keep`）は、見回り 1 回の観測（`Seen`）をこの判断へ渡し、次の手を 1 つ受ける。

- `start`: 子（`ndf lanes run <計画>`）を起動する
- `watch`: 次の見回りまで待つ
- `wait`: 異常に終わった子を起動し直すまで `seconds` 秒待つ。間隔は倍々に広げ、`Policy.max_seconds` で止める
- `migrate`: 導入済みのバージョンの形の番号が自分と同じなので、そのバージョンへ移る
- `tell_format`: 形の番号が違うので移らず、1 回だけ知らせる（I8）
- `give_up`: 同じ失敗が `Policy.attempts` 回続いたので、起動し直しをやめる
- `finish`: 子が計画の終わりの語で終わった

失敗の回数は、子が `Policy.stable_seconds` 以上動き続けた場合だけ 0 に戻す。見回りの間隔より短い値で戻すと、
起動して数分で落ちる子の回数が毎回戻り、起動し直しをやめられない。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import NamedTuple, Optional

from ndf.progress.plan import run_decide

# 耐久ワークフローを起動し直せないこと・形の番号の違いを知らせるリクエストの種類（`gave_up` が起動し直しをやめたかを持つ）
RUN_DOWN = "run_down"
# 起動し直しの間隔と上限を持つ上限の名前（承認の後のマージを実行し直す上限も `attempts` を読む。#5119）
LIMITS = "parallel-run.keep"
# 計画の終わりの語。子がこの語で終わったら起動し直さない
FINAL_OUTCOMES = (
    run_decide.OUTCOME_COMPLETED,
    run_decide.OUTCOME_STOPPED,
    run_decide.OUTCOME_PAUSED,
    run_decide.OUTCOME_CANCEL_FAILED,
)


@dataclass(frozen=True)
class Seen:
    """見回り 1 回の観測。`child` は `none`・`running`・`exited`、`uptime` は子が起動してからの秒。

    `formats` は導入済みのバージョンの形の番号の比べの結果（`same`・`different`・`missing`）。打たなかった・
    読めなかった見回りでは None。
    """

    child: str
    outcome: Optional[str]
    error: Optional[str]
    installed: Optional[str]
    formats: Optional[str]
    uptime: float = 0.0


@dataclass(frozen=True)
class State:
    """判断の状態。`own` は自分のバージョン、`checked` は形の番号を判定できた導入済みのバージョン。"""

    own: str
    failures: int = 0
    last_error: Optional[str] = None
    told_format: bool = False
    checked: Optional[str] = None


class Step(NamedTuple):
    """次の手。`kind` はモジュールの説明の手の名前。"""

    kind: str
    seconds: float = 0.0
    reason: Optional[str] = None


@dataclass(frozen=True)
class Policy:
    """起動し直しの間隔と上限と、失敗の回数を戻すまでに子が動き続ける秒（`contracts/limits/parallel-run.keep.json`）。"""

    seconds: float
    max_seconds: float
    attempts: int
    stable_seconds: float


def needs_probe(state: State, installed: Optional[str]) -> bool:
    """導入済みのバージョンの形の番号を読む必要があるか（自分とも判定済みとも違うときだけ）。"""
    return installed is not None and installed not in (state.own, state.checked)


def decide(policy: Policy, state: State, seen: Seen) -> tuple[Step, State]:
    """見回りの観測から次の手と次の状態を返す。上から順に、最初に当たった条件で決まる。"""
    if seen.child == "none":
        return Step("start"), state
    if seen.child == "exited":
        return _exited(policy, state, seen)
    if seen.installed != state.own and seen.formats is not None:
        return _probed(state, seen)
    return Step("watch"), replace(state, failures=0) if seen.uptime >= policy.stable_seconds else state


def _exited(policy: Policy, state: State, seen: Seen) -> tuple[Step, State]:
    if seen.outcome in FINAL_OUTCOMES:
        return Step("finish"), state
    failed = replace(state, failures=state.failures + 1, last_error=seen.error)
    if failed.failures >= policy.attempts:
        return Step("give_up", reason=seen.error), failed
    seconds = min(policy.seconds * 2**state.failures, policy.max_seconds)
    return Step("wait", seconds=seconds, reason=seen.error), failed


def _probed(state: State, seen: Seen) -> tuple[Step, State]:
    """形の番号を読めた見回り。違う番号の知らせは 1 回だけで、判定したバージョンは打ち直さない。"""
    if seen.formats == "same":
        return Step("migrate"), state
    judged = replace(state, checked=seen.installed)
    if seen.formats == "different" and not state.told_format:
        return Step("tell_format", reason=seen.installed), replace(judged, told_format=True)
    return Step("watch"), judged


def restartable(counted: Sequence[str], gave_up: bool) -> bool:
    """サブコマンドが見守りプロセスを起動し直してよい計画か。

    `counted` は計画を始めた環境にあった秘密の変数の名前（残せないので、違う認証と課金先で起動しうる）、
    `gave_up` は起動し直しをやめた知らせが開いているか。
    """
    return not counted and not gave_up
