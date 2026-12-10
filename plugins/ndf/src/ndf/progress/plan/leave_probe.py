"""待機を出る手が読む、ラッパーとリレーハブの状態の読み口（#5151）。

実体は下の層から読めないリレーの記録（`ndf.domains.relay.leave_probe`）にあり、`ndf lanes` の `main` が `install` で受け取る
（`ndf.cli.PARTS`）。テストはこのモジュールの関数を差し替える。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional


@dataclass(frozen=True)
class Probe:
    """リレーの記録の読み口。引数の先頭はラッパーの名前。

    - `alive`: ラッパーのプロセスが動いているか（`relay.lock` を持つプロセスがいるか）
    - `child`: ラッパーの状態の（`pid`, `child_pid`）。状態が無い・壊れていれば None。`child_pid` を書かない状態では None を持つ
    - `answer_request`: ラッパーに残っている回答の要求（`answer.json`）。無ければ None
    - `attempt_result`: 試行の回答の結果（`entered`・`failed`・`cache-expired`）。引数は（ラッパー, `tool_use_id`, 試行）。結果がまだ無ければ None
    - `entered`: 質問 `tool_use_id` の回答が入力済みか（質問ごとの最新の結果が `entered`）
    - `hub_pending`: ハブに、そのラッパーの未処理の要求（起動・置き換えなど）があるか
    - `taken`: 質問 `tool_use_id` の試行のうち、ラッパーが要求を取り（試行の記録が `taken`）、結果をまだ書いていないものがあるか。
      ラッパーは `taken` を書いて `answer.json` を消した後、同じプロセスのまま子を起動し直すので、要求も別の子も見えない間を見分ける
    """

    alive: Callable[[str], bool]
    child: Callable[[str], Optional[tuple[int, Optional[int]]]]
    answer_request: Callable[[str], Optional[dict[str, Any]]]
    attempt_result: Callable[[str, str, str], Optional[str]]
    entered: Callable[[str, str], bool]
    hub_pending: Callable[[str], bool]
    taken: Callable[[str, str], bool]


_installed: list[Probe] = []


def install(probe: Probe) -> None:
    """読み口を差し込む。"""
    _installed[:] = [probe]


def installed() -> Probe:
    """差し込んだ読み口。"""
    if not _installed:
        raise RuntimeError("リレーの読み口を差し込んでいない（`ndf lanes` の `main` が `relay_probe` で受け取る）")
    return _installed[0]
