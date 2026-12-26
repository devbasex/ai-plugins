"""健全さの見張りの見るもの `read-per-1000-lines`（#7204）: 変えた 1,000 行あたりの、AI に新しく読ませた量（千トークン）。

値は、直近の期間にマージした Issue の合計どうしの割り算（行数の少ない 1 件に引かれない）。行数は、ベースブランチへ PR を入れたコミットの、
追加と削除の和で、テストと文書も含める（どちらも AI が書く）。PR のコミットを履歴に見つけられない Issue は、読ませた量も数えない。
"""

from __future__ import annotations

from typing import Optional

from ndf.adapters.git import Git
from ndf.domains.queue import debt_run, merged_runs
from ndf.domains.queue.health import Asked, Reading
from ndf.domains.release import included_decide
from ndf.domains.run import debt


def pull_lines(git: Git, head: str) -> dict[int, int]:
    """直近の期間に `head` へ入った PR の番号 → 追加と削除の行数の和。"""
    since = merged_runs.period_start().isoformat(timespec="seconds")
    log = git.run("log", "--first-parent", "-m", f"--since={since}", "--format=%x01%s", "--numstat", head)
    out = {}
    for commit in log.split("\x01")[1:]:
        subject, *rows = commit.splitlines()
        number = included_decide.number_of(subject)
        if number is not None:
            out[number] = sum(plus + minus for plus, minus in debt.stat_rows(filter(None, rows)))
    return out


def measure_health(asked: Asked) -> Optional[Reading]:
    """1,000 行あたりの読ませた量を測る。"""
    records = merged_runs.merged_records(asked.main)
    if not records:
        return None
    base = debt_run.patrol_base(asked.main)
    lines = pull_lines(base.git, base.head)
    counted = [data for data in records if data.get("pr") in lines and lines[data["pr"]]]
    if not counted:
        return None
    read, changed = sum(map(merged_runs.kilo_read, counted)), sum(lines[data["pr"]] for data in counted)
    each = {data["issue"]: merged_runs.kilo_read(data) / lines[data["pr"]] * 1000 for data in counted}
    return Reading(
        read / changed * 1000,
        (
            f"{merged_runs.counted_line(len(records))}のうち、変えた行数の分かる {len(counted)} 件",
            f"読ませた量の合計 {read:,.0f} 千トークン・変えた行数の合計 {changed:,} 行",
            merged_runs.most_line("1,000 行あたりの多い Issue（千トークン）", each),
        ),
    )
