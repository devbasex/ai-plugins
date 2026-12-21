"""閉じた Issue のコンテナの片付け（#6751）。

`ndf run` の工程の中で作ったコンテナには、docker の差し込み（`docker_shim`）が Issue の番号と記録の保存先のラベルを付ける。
このリポジトリの記録の保存先のラベルを持つコンテナ（停止済みを含む）を探し、Issue が閉じたものを `docker rm -f` で消す。

- ラベルの無いコンテナ（NDF が作っていないもの・compose のもの）は見ない。compose の環境は `compose_sweep` が受け持つ
- ボリュームは消さない（`-v` を付けない）
- Issue の状態を読めない番号は閉じたとみなさず、消さない
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Optional

from ndf.core import places
from ndf.domains.worktree import container, outcomes
from ndf.domains.worktree.docker_shim import ISSUE_LABEL, RECORDS_LABEL

KIND = "issue_container"
# 渡した Issue の番号のうち閉じたものを返す関数
Closed = Callable[[Iterable[int]], set[int]]


def sweep(main_dir: Path, closed: Closed, shell: Optional[container.Shell] = None) -> list[dict[str, Any]]:
    """このリポジトリの `ndf run` が作ったコンテナのうち、Issue が閉じたものを消し、1 件ごとの結果を返す。"""
    sh = shell if shell is not None else container.Shell.from_env()
    if not sh.has_docker():
        return []
    folder = os.path.realpath(places.resolve("ndf-run", main_dir))
    rows = sh.labelled_rows(f"{RECORDS_LABEL}={folder}", "{{.ID}}", f'{{{{.Label "{ISSUE_LABEL}"}}}}', "{{.Names}}")
    if rows is None:
        return [
            {"kind": KIND, "name": "sweep", "result": outcomes.KEPT, "reason": "Issue のコンテナを調べられない（docker ps が失敗した）"}
        ]
    owned = [(cid, int(issue), name) for cid, issue, name in rows if issue.isdigit()]
    gone = closed({n for _, n, _ in owned}) if owned else set()
    items = []
    for cid, number, name in owned:
        if number not in gone:
            continue
        removed = sh.docker_run("rm", "-f", cid)
        got = outcomes.REMOVED if removed.returncode == 0 else outcomes.KEPT
        why = f"Issue #{number} が閉じた" + ("" if removed.returncode == 0 else f"が、消せない: {removed.stderr.strip()}")
        items.append({"kind": KIND, "name": name, "issue": number, "result": got, "reason": why})
    return items
