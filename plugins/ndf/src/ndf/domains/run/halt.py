"""`ndf run --stop <番号>...`: 流している Issue を、外から番号を指して止める（#5874）。

止める側（別のプロセス）と進める側（Issue を流している `ndf run`）は、記録の保存先のファイルだけでつなぐ:

- 止める側は `halts/<Issue の番号>.json` に止める求めを書き、その Issue の子の組（`children`）を止める。
  `--detach` のセッションのマーカーからその番号を外し、外して空になったセッションは、進める側が止まりを記録して抜けるのを待ってから閉じる
- 進める側は、工程の境目・直す工程の前・工程が失敗したときに求めを読み、あればその Issue だけを `stopped_by_user` で止めて求めを消す。
  求めのある Issue の子は、起動した直後にその場で止める（`children.launches`）。ほかの Issue は同じプロセスのまま続ける
- 記録の `step` は止まった工程のままなので、同じ番号でもう一度実行すると止まった工程から続く。もう一度実行したときは前の求めを消してから始める
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from ndf.contracts import limits
from ndf.core.plan.files import write_json

FOLDER = "halts"
LIMIT = "run.stop"
# 記録の状態と結果の items の result: 人が `--stop` で止めた
USER_STOP = "stopped_by_user"
REASON = "人が ndf run --stop で止めた。同じ番号でもう一度実行すると、止まった工程から続く"
# `ndf queue --pause` の中断で止めた理由。計画はこの理由で個別の `--stop` と見分け、再開で続きを起動する（#5974）
PAUSE_REASON = "ndf queue --pause の中断で止めた。ndf queue --resume で、止まった工程から続く"
# `--stop` の結果の items の result（止めたものは USER_STOP）: 求めは書いたが待ちの上限までに止まりを確かめられない・動いていない・別のホストで止められない
REQUESTED, NOT_RUNNING, REFUSED = "requested", "not_running", "refused"


def _path(folder: Path, number: int) -> Path:
    return folder / FOLDER / f"{number}.json"


def request(folder: Path, number: int, reason: str = REASON) -> None:
    """Issue `number` を止める求めを書く。`reason` は止まりの記録に残る理由。"""
    write_json(_path(folder, number), {"issue": number, "at": time.time(), "reason": reason})


def request_pause(folder: Path, number: int) -> None:
    """中断で Issue `number` を止める求めを書く。先にある求め（人の `--stop`）は書き換えない。"""
    if not requested(folder, number):
        request(folder, number, PAUSE_REASON)


def reason_of(folder: Path, number: int) -> str:
    """Issue `number` を止める求めの理由。求めが消えた・理由の無い求めは、人の `--stop` とみなす。"""
    try:
        return str(json.loads(_path(folder, number).read_text(encoding="utf-8"))["reason"])
    except (OSError, ValueError, KeyError):  # 読めない求めでも止まりは記録する
        return REASON


def requested(folder: Path, number: int) -> bool:
    """Issue `number` を止める求めがあるか。"""
    return _path(folder, number).is_file()


def withdraw_request(folder: Path, number: int) -> None:
    """Issue `number` を止める求めを消す（止まりを記録した・もう一度実行した）。"""
    _path(folder, number).unlink(missing_ok=True)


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
