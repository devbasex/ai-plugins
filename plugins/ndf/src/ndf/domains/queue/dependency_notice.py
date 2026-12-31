"""サブリポジトリの更新の知らせを、メインの受け口のワークフローの実行から読む（#7777。設計は `issues/7705/design.md` の決定 3 と脅威 T4）。

知らせは「見る時期が来た」としか読まない。返すのはサブリポジトリの名前と時刻だけで、新しいバージョンと変更は呼ぶ側が取得元から読む。
名前は送る側が書いた値なので、呼ぶ側は、使っているサブリポジトリと一致するものだけを使う。
まだどこからも呼ばれない（つなぐのは #7705 の残りの Issue）。

受け口と送る側のテンプレートは `skills/development-workflow/assets/workflows/`、置き方は同じ Skill の `references/dependency-notice.md` にある。
"""

from __future__ import annotations

import re
from datetime import datetime

from ndf.adapters.github import GitHub, GitHubError
from ndf.adapters.github_actions import dispatched_runs
from ndf.domains.queue.dependency_upstream import read_time

WORKFLOW = "ndf-dependency-notice.yml"
# 受け口の実行の名前（`run-name`）。名前の後ろに続く文は読まない
_RUN_NAME = re.compile(r"ndf-dependency: ([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)(?!\S)")


def sub_repository_notices(hub: GitHub, since: datetime) -> dict[str, datetime]:
    """メイン `hub` に `since` 以降に届いた知らせの、サブリポジトリ（`owner/repo`）→ 最後の知らせの時刻。

    読むのは直近の実行 100 件まで。受け口のワークフローが無ければ空で、ほかの理由で読めなければ `GitHubError`。"""
    try:
        runs = dispatched_runs(hub, WORKFLOW)
    except GitHubError as exc:
        if exc.status == 404:
            return {}
        raise
    latest: dict[str, datetime] = {}
    for run in runs:  # 新しい順なので、同じサブリポジトリは最初の 1 件を残す
        name, at = _RUN_NAME.match(run["display_title"]), read_time(run["created_at"])
        if name and at >= since:
            latest.setdefault(name[1], at)
    return latest
