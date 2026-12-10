"""待機を出る手が引き継いだ予約を確かめる（`run_leave._reconcile`）ときに読む、ラッパーとリレーハブの状態（#5151）。

読むだけで何も書かない。ラッパーの保存先・プロセスの生死・回答の要求と結果・ハブの未処理の要求は、リレーの記録（`ndf.domains.relay`）の
読み口を使う。テストは、この関数を差し替える。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from ndf import identity
from ndf.domains.relay import hub, registry, signals
from ndf.progress.plan import leave_probe as port


def wrapper_directory(wrapper: str) -> Path:
    """ラッパー `wrapper` の保存先。"""
    return registry.wrapper_dir(identity.load().state_dir, wrapper)


def wrapper_alive(wrapper: str) -> bool:
    """ラッパーのプロセスが動いているか（`relay.lock` を持つプロセスがいるか）。"""
    return identity.lock_held(wrapper_directory(wrapper) / registry.LOCK_FILE)


def wrapper_state(wrapper: str) -> Optional[port.WrapperState]:
    """ラッパーの状態（`wrapper.json`）を 1 回読んだ値。状態が無い・壊れていれば None。

    `taking` は、状態の `taking`（ラッパーがこの実行で要求を取った回答の質問と試行の ID）が指す試行の記録が `taken` のときだけ、
    その質問の ID を持つ。結果を書いた試行と、記録を読めない試行は処理中と数えない。ラッパーは起動のたびに状態を書き直すので、
    前の実行が取ったまま終わった試行は状態に残らない（#5151）。"""
    directory = wrapper_directory(wrapper)
    try:
        state = registry.read_state(directory)
    except registry.RegistryError:  # noqa: NDF401 ファイル: 壊れた状態はラッパーが無いのと同じに読む
        return None
    if state is None or not isinstance(state.get("pid"), int):
        return None
    grand = state.get(registry.CHILD_PID)
    return port.WrapperState(state["pid"], grand if isinstance(grand, int) else None, _taking(directory, state.get(registry.TAKING)))


def _taking(directory: Path, taking: Any) -> Optional[str]:
    """状態の `taking` が指す試行の記録が `taken` なら、その質問の ID。ほかは None。"""
    if not isinstance(taking, dict):
        return None
    tool_use_id, attempt = taking.get("tool_use_id"), taking.get("attempt")
    if not isinstance(tool_use_id, str) or not isinstance(attempt, str) or not signals.valid_attempt(attempt):
        return None
    return tool_use_id if signals.attempt_state(directory, tool_use_id, attempt) == "taken" else None


def pending_answer_request(wrapper: str) -> Optional[dict[str, Any]]:
    """ラッパーに残っている回答の要求（`answer.json`）。無ければ None。"""
    return signals.read_answer_signal(wrapper_directory(wrapper))


def attempt_outcome(wrapper: str, tool_use_id: str, attempt: str) -> Optional[str]:
    """試行 `attempt` の回答の結果（`entered`・`failed`・`cache-expired`）。結果がまだ無ければ None。"""
    got = signals.attempt_result(wrapper_directory(wrapper), tool_use_id, attempt)
    return None if got is None else str(got["result"])


def answer_entered(wrapper: str, tool_use_id: str) -> bool:
    """質問 `tool_use_id` の回答が入力済みか（質問ごとの最新の結果が `entered`）。"""
    got = signals.read_answer_result(wrapper_directory(wrapper))
    return got is not None and got["tool_use_id"] == tool_use_id and got["result"] == "entered"


def _request_target(path: Path) -> Optional[str]:
    """ハブの要求ファイルが指すラッパーの名前。読めない・形が違う要求（処理中のものか書きかけ）は None。"""
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない要求は処理中のものか書きかけなので数えない
        return None
    return body.get("name") if isinstance(body, dict) else None


def hub_has_request(wrapper: str) -> bool:
    """ハブに、ラッパー `wrapper` の未処理の要求（起動・置き換えなど）があるか。"""
    requests = hub.hub_dir(identity.load().state_dir) / hub.REQUESTS_DIR
    return any(_request_target(path) == wrapper for path in (sorted(requests.glob("*.json")) if requests.is_dir() else ()))


# `ndf lanes` の `main` が受け取り、計画の流れ（`ndf.progress.plan.run_leave`）が読む部品（`ndf.cli.PARTS`）
PROBE = port.Probe(wrapper_alive, wrapper_state, pending_answer_request, attempt_outcome, answer_entered, hub_has_request)
