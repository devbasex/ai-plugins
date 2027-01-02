"""`ndf run --stop <番号>...`: 流している Issue を、外から番号を指して止める（#5874）。

止める側（別のプロセス）と進める側（Issue を流している `ndf run`）は、記録の保存先のファイルだけでつなぐ:

- 止める側は `halts/<Issue の番号>.json` に止める求めを書き、その Issue の子の組（`children`）を止める。
  `--detach` のセッションのマーカーからその番号を外し、外して空になったセッションは、進める側が止まりを記録して抜けるのを待ってから閉じる
- 進める側は、工程の境目・直す工程の前・工程が失敗したときに求めを読み、あればその Issue だけを `stopped_by_user` で止めて求めを消す。
  求めのある Issue の子は、起動した直後にその場で止める（`children.launches`）。ほかの Issue は同じプロセスのまま続ける
- 求めには書いた側（コマンド・PID・会話）を残し、止まりの記録の `halted_by` に写す。求めが消えた・読めない・書いた側の無い求めは、
  人が止めたと確かめられないので `stopped_by_user` にせず、理由を添えた `stopped` で止める（#6397）
- 記録の `step` は止まった工程のままなので、同じ番号でもう一度実行すると止まった工程から続く。もう一度実行したときは前の求めを消してから始める
- 緊急停止（`--stop --now`。#6425）は工程の境目を待たない。止める側が、求めに緊急停止したこと（`now`）・止めた工程（`step`）・時刻を書き、
  流している `ndf run` のプロセスと子を止める（`stop.stop_now`）。進める側は求めを読まずに終わるので、止まりの記録（`stops`）にも残す
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from ndf.contracts import limits
from ndf.core.json_files import delete_by_number, path_by_number, write_json

FOLDER = "halts"
LIMIT = "run.stop"
# 記録の状態と結果の items の result: 人が `--stop` で止めた
USER_STOP = "stopped_by_user"
REASON = "人が ndf run --stop で止めた。同じ番号でもう一度実行すると、止まった工程から続く"
# 止める求めはあったが、消えた・読めない・書いた側が無いときの止まりの理由（人が止めたとは記録しない。#6397）
UNKNOWN_REASON = (
    "止める求めを読めない（消えた・壊れている・書いた側が無い）ので、だれが止めたか分からない。"
    "人の ndf run --stop とは確かめられない。同じ番号でもう一度実行すると、止まった工程から続く"
)
# `ndf supervisor --pause` の中断で止めた理由。計画はこの理由で個別の `--stop` と見分け、再開で続きを起動する（#5974）
PAUSE_REASON = "ndf supervisor --pause の中断で止めた。ndf supervisor --resume で、止まった工程から続く"
# `ndf supervisor --hold` で人が Issue を保留して止めた理由（#6986）
HOLD_REASON = "人が ndf supervisor --hold で保留した。ndf supervisor --unhold で、止まった工程から続く"
# `ndf supervisor --transfer` で別のセッションへ渡すために止めた理由（#7593）
TRANSFER_REASON = "ndf supervisor --transfer で別のセッションへ渡した。ndf supervisor --take-back で戻すと、止まった工程から続く"
# 緊急停止（工程の境目を待たずにプロセスごと止めた。#6425）の理由。人の `--stop --now`・中断と停止の `--within` 切れ・進まない `ndf run`
NOW_REASON = (
    "人が ndf run --stop --now で、工程の境目を待たずに止めた（緊急停止）。同じ番号でもう一度実行すると、止めた工程の頭からやり直す"
)
# 中断・停止の緊急停止は、中断で止めたもの（`PAUSE_REASON`）と同じく、計画が再開で続きを起動する
PAUSE_NOW_REASON = (
    "ndf supervisor の中断・停止で --within の秒を過ぎても工程の境目に来ないので、工程の境目を待たずに止めた（緊急停止）。"
    "ndf supervisor --resume で、止めた工程の頭から続く"
)
# 計画が止まりにせず続きを起動する止まりの理由: 中断と、止まる前に外した保留・取り戻した引き渡し
RESUMED = (PAUSE_REASON, PAUSE_NOW_REASON, HOLD_REASON, TRANSFER_REASON)
STALL_NOW_REASON = (
    "ndf supervisor が止める求めを書いてから決まった秒を過ぎても工程の境目に来ないので、工程の境目を待たずに止めた（緊急停止）。"
    "同じ番号でもう一度実行すると、止めた工程の頭からやり直す"
)
# `--stop` の結果の items の result（止めたものは USER_STOP）: 求めは書いたが待ちの上限までに止まりを確かめられない・動いていない
REQUESTED, NOT_RUNNING = "requested", "not_running"


class Halted(Exception):
    """外から止める求め（`ndf run --stop`）で、次の工程を始めずに止まった（`keeping.check_halt` が上げる）。"""


def with_why(reason: str, why: Optional[str]) -> str:
    """止まりの理由 `reason` に、人が添えた止めた理由 `why` を続けた 1 行の文。`ndf supervisor` は、`why` が挙げる Issue がすべて閉じたら流し直しを頼む（#7242）。"""
    return reason if why is None else f"{reason}。止めた理由: {' '.join(why.split())}"


def writer() -> dict[str, Any]:
    """求めを書いた側: このプロセスのコマンド・PID・Claude の会話（会話の外なら None）。"""
    session = os.environ.get("CLAUDE_CODE_SESSION_ID") or None  # noqa: NDF501 利用者の入力: 空の CLAUDE_CODE_SESSION_ID は会話の外と同じ
    return {"command": shlex.join(sys.argv), "pid": os.getpid(), "session": session}


def request(folder: Path, number: int, reason: str = REASON, **extra: Any) -> None:
    """Issue `number` を止める求めを、書いた側（`writer`）を添えて書く。`reason` は止まりの記録に残る理由、`extra` は緊急停止の値。

    書き直しても、最初に求めた時刻（`since`）は残す（`ndf supervisor` が緊急停止へ切り替える時を数える。#6425）。"""
    at = time.time()
    since = requested_since(folder, number)
    write_json(
        path_by_number(folder / FOLDER, number),
        {"issue": number, "at": at, "since": at if since is None else since, "reason": reason, "by": writer(), **extra},
    )


def requested_since(folder: Path, number: int) -> Optional[float]:
    """Issue `number` を最初に止めると求めた時刻（`time.time`）。求めが無い・読めなければ None。"""
    try:
        return float(json.loads(path_by_number(folder / FOLDER, number).read_text(encoding="utf-8"))["since"])
    except (OSError, ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 消えた・壊れた求めは、書いた時刻が分からない
        return None


def request_pause(folder: Path, number: int, reason: str = PAUSE_REASON) -> None:
    """中断・保留・引き渡し（`reason`）で Issue `number` を止める求めを書く。先にある求め（人の `--stop`）は書き換えない。"""
    if not requested(folder, number):
        request(folder, number, reason)


def read(folder: Path, number: int) -> Optional[dict[str, Any]]:
    """Issue `number` を止める求めの理由（`reason`）と書いた側（`by`）と緊急停止か（`now`）。消えた・読めない・理由か書いた側が無い求めは None。"""
    try:
        got = json.loads(path_by_number(folder / FOLDER, number).read_text(encoding="utf-8"))
        reason, by = got["reason"], got["by"]
    except (OSError, ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 消えた・壊れた求めは、呼び手が書いた側の分からない止まりとして記録する
        return None
    return {"reason": str(reason), "by": by, "now": got.get("now") is True} if isinstance(by, dict) else None


def requested(folder: Path, number: int) -> bool:
    """Issue `number` を止める求めがあるか。"""
    return path_by_number(folder / FOLDER, number).is_file()


def withdraw_request(folder: Path, number: int) -> None:
    """Issue `number` を止める求めを消す（止まりを記録した・もう一度実行した）。"""
    delete_by_number(folder / FOLDER, [number])


def wait_until(check: Any, deadline: float) -> bool:
    """`check()` が真になるまで、上限の間隔で読み直して待つ。`deadline`（`time.monotonic` の時刻）までに真にならなければ偽。"""
    interval = limits.policy(LIMIT).interval
    while not check():
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)
    return True


def wait_end() -> float:
    """止まりを確かめる待ちの終わりの時刻（`time.monotonic`）。"""
    return time.monotonic() + limits.seconds(LIMIT)


def stop_item(number: int, result: str, reason: str, pids: Optional[Sequence[int]] = None) -> dict[str, Any]:
    """`--stop` の結果の items の 1 件。"""
    row: dict[str, Any] = {"kind": "issue", "name": f"#{number}", "result": result, "reason": reason}
    return {**row, "children": list(pids)} if pids else row


def state_of(data: Optional[Mapping[str, Any]]) -> str:
    """記録の状態の語（記録が無ければ「記録が無い」）。"""
    return "記録が無い" if data is None else str(data.get("status") or "未着手")
