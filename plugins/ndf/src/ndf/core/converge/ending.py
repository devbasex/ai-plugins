"""収束ループの終わり方の語と、実行した確かめの行の形（#4879）。

cross-review の責了と cross-refactoring の終わり方（完了・責了・見送り）が同じ語・同じ行の形を使う。
"""

from __future__ import annotations

from typing import Any

# 終わり方の語。`SIGNED_OFF` は直した側の確かめで終え、レビュー済みとして扱う。`WITHDRAWN` は採った項目が 1 つも PR に残らなかった
COMPLETED, SIGNED_OFF, WITHDRAWN = "completed", "signed_off", "withdrawn"

# 表示の名前
LABEL = {COMPLETED: "完了", SIGNED_OFF: "責了", WITHDRAWN: "見送り"}


def check_run(suite: str, command: str, passed: bool) -> dict[str, Any]:
    """実行した確かめの行 `{suite, command, passed}`。"""
    return {"suite": suite, "command": command, "passed": passed}
