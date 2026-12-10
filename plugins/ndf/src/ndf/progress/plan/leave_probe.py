"""待機を出る手が読む、ラッパーとリレーハブの状態の読み口（#5151）。

実体は下の層から読めないリレーの記録（`ndf.domains.relay.leave_probe`）にあり、`ndf lanes` の `main` が `install` で受け取る
（`ndf.cli.PARTS`）。テストはこのモジュールの関数を差し替える。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, NamedTuple, Optional


class WrapperState(NamedTuple):
    """ラッパーの状態（`wrapper.json`）を 1 回読んだ値。子の見分けと、処理中かもしれない回答の見分けに使う。

    - `pid`・`child_pid`: ラッパーと今の子のプロセス。`child_pid` を書かない状態では None
    - `taking`: ラッパーがこの実行で最後に要求を取った回答の（質問の ID, 試行の ID）。無ければ None。結果を書いた後も次に要求を
      取るまで残るので、処理中かは `Probe.taken` で試行の記録を読んで確かめる（状態を読むだけでは試行の記録を読まない）
    - `where`: 読み口が状態を読んだ保存先（`Probe.taken` が保存先を求め直さずに使う。読み口のほかは使わない）
    """

    pid: int
    child_pid: Optional[int]
    taking: Optional[tuple[str, str]] = None
    where: Any = None

    @property
    def child(self) -> tuple[int, Optional[int]]:
        """（`pid`, `child_pid`）の組（予約のときの組と比べて、予約の後に起動した子かを見分ける）。"""
        return self.pid, self.child_pid


@dataclass(frozen=True)
class Probe:
    """リレーの記録の読み口。引数の先頭はラッパーの名前。

    - `alive`: ラッパーのプロセスが動いているか（`relay.lock` を持つプロセスがいるか）
    - `state`: ラッパーの状態（`WrapperState`）。状態が無い・壊れていれば None
    - `answer_request`: ラッパーに残っている回答の要求（`answer.json`）。無ければ None
    - `attempt_result`: 試行の回答の結果（`entered`・`failed`・`cache-expired`）。引数は（ラッパー, `tool_use_id`, 試行）。結果がまだ無ければ None
    - `entered`: 質問 `tool_use_id` の回答が入力済みか（質問ごとの最新の結果が `entered`）
    - `hub_pending`: ハブに、そのラッパーの未処理の要求（起動・置き換えなど）があるか
    - `taken`: 状態（`WrapperState`）の `taking` が指す試行の記録が `taken`（ラッパーが要求を取り、結果をまだ書いていない）か。
      引数は（ラッパー, 読んだ状態）。状態を読んだときの保存先を使い、保存先を求め直さない
    """

    alive: Callable[[str], bool]
    state: Callable[[str], Optional[WrapperState]]
    answer_request: Callable[[str], Optional[dict[str, Any]]]
    attempt_result: Callable[[str, str, str], Optional[str]]
    entered: Callable[[str, str], bool]
    hub_pending: Callable[[str], bool]
    taken: Callable[[str, WrapperState], bool]


_installed: list[Probe] = []


def install(probe: Probe) -> None:
    """読み口を差し込む。"""
    _installed[:] = [probe]


def installed() -> Probe:
    """差し込んだ読み口。"""
    if not _installed:
        raise RuntimeError("リレーの読み口を差し込んでいない（`ndf lanes` の `main` が `relay_probe` で受け取る）")
    return _installed[0]
