"""`ndf run` の一時的な失敗の見分けと、その場でやり直す回数と間隔の上限の設定の名前（#6068・#6622）。

Issue の工程（`flow`）と版上げ（`release`）は、どちらもここの規則で一時的な失敗を見分け、上限の設定 `run.transient` の回数と間隔でやり直す。
"""

from __future__ import annotations

from ndf.adapters.git import GitError
from ndf.adapters.git_parse import is_passing
from ndf.adapters.github_limits import GitHubError

# 一時的な失敗でやり直す回数（1 回目を含む）と間隔の秒の、上限の設定の名前
LIMIT = "run.transient"


def is_transient(exc: BaseException) -> bool:
    """例外が、間を置いてやり直せば通りうる失敗（GitHub の 5xx・通信の切れ・git の参照の更新のぶつかりなど）か。"""
    return exc.passing if isinstance(exc, GitHubError) else isinstance(exc, GitError) and is_passing(str(exc))
