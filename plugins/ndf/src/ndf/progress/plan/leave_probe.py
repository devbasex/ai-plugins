"""待機を出る手の照合（`run._reconcile`）が読む、ラッパーとリレーハブの状態（#5151）。

読むだけで何も書かない。ラッパーの置き場・プロセスの生死・回答の要求と結果・ハブの未処理の要求は、リレーの記録（`ndf.domains.relay`）の
読み口を使う。テストは、この関数を差し替える。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from ndf import identity
from ndf.domains.relay import hub, registry, signals


def directory(wrapper: str) -> Path:
    """ラッパー `wrapper` の置き場。"""
    return registry.wrapper_dir(identity.load().state_dir, wrapper)


def alive(wrapper: str) -> bool:
    """ラッパーのプロセスが動いているか（`relay.lock` を持つプロセスがいるか）。"""
    return identity.lock_held(directory(wrapper) / registry.LOCK_FILE)


def child(wrapper: str) -> Optional[tuple[int, Optional[int]]]:
    """ラッパーの状態の（`pid`, `child_pid`）。状態が無い・壊れていれば None。`child_pid` を書かない状態では None を持つ。"""
    try:
        state = registry.read_state(directory(wrapper))
    except registry.RegistryError:  # noqa: NDF401 ファイル: 壊れた状態はラッパーが無いのと同じに読む
        return None
    if state is None or not isinstance(state.get("pid"), int):
        return None
    grand = state.get("child_pid")
    return state["pid"], grand if isinstance(grand, int) else None


def answer_request(wrapper: str) -> Optional[dict[str, Any]]:
    """ラッパーに残っている回答の要求（`answer.json`）。無ければ None。"""
    return signals.read_answer_signal(directory(wrapper))


def attempt_result(wrapper: str, tool_use_id: str, attempt: str) -> Optional[str]:
    """試行 `attempt` の回答の結果（`entered`・`failed`・`cache-expired`）。結果がまだ無ければ None。"""
    got = signals.attempt_result(directory(wrapper), tool_use_id, attempt)
    return None if got is None else str(got["result"])


def entered(wrapper: str, tool_use_id: str) -> bool:
    """質問 `tool_use_id` の回答が入力済みか（質問ごとの最新の結果が `entered`）。"""
    got = signals.read_answer_result(directory(wrapper))
    return got is not None and got["tool_use_id"] == tool_use_id and got["result"] == "entered"


def hub_pending(wrapper: str) -> bool:
    """ハブに、ラッパー `wrapper` の未処理の要求（起動・置き換えなど）があるか。"""
    requests = hub.hub_dir(identity.load().state_dir) / hub.REQUESTS_DIR
    for path in sorted(requests.glob("*.json")) if requests.is_dir() else ():
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない要求は処理中のものか書きかけなので数えない
            continue
        if isinstance(body, dict) and body.get("name") == wrapper:
            return True
    return False
