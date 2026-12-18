"""`ndf supervisor` の CI の時間の見張り（#6484。レフェリーの責務）: デフォルトブランチの最近の CI の実行の、ジョブごとの所要時間を
ワークフローの `timeout-minutes` と比べ、上限に近いジョブを Issue にする。

- 確かめのサイクル（`queue_guard`。AI を使わない休みの読み直し）で呼ぶ。読むのは、デフォルトブランチの最新の終わった実行が変わったときだけにする
- ジョブごとに直近 `ci_jobs.RUNS` 回の所要時間の中央値を取り、`timeout-minutes`（書かなければ GitHub の既定）の割合の設定
  （`.ndf/release.json` の `queue` の `RATIO`。既定 2/3）を超えるか、時間切れの回があれば、ジョブの名前・中央値・上限を本文に書いた Issue を 1 つ起票する
- 時間切れ（通らずに終わり、所要が上限に達した。取り消し `cancelled` を含む）は、失敗（`ci.FAILING`）と分けて数え、同じ Issue に書く
- 同じジョブで開いた Issue があれば、本文の `HEADING` の章を今の値に直すだけにする（計画の `CI_TIME` に Issue の番号を持つ）
"""

from __future__ import annotations

import statistics
import sys
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ndf.adapters.ci import FAILING, PASSING
from ndf.domains.queue.ci_jobs import RUNS

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 計画の項目: 最後に読んだ実行の ID（`run`）と、ジョブごとの起票した Issue（`issues`）
CI_TIME = "ci_time"
# 上限に対する割合の設定のキー（`.ndf/release.json` の `queue`）
RATIO = "ci_time_ratio"
HEADING = "## CI の所要時間"


def _timed_out(row: Mapping[str, Any]) -> bool:
    return row["conclusion"] not in PASSING and row["seconds"] >= int(row["limit"]) * 60


def slow_jobs(rows: Sequence[Mapping[str, Any]], ratio: float, count: int = RUNS) -> list[dict[str, Any]]:
    """新しい順のジョブの行（`ci_jobs.job_rows`）から、直近 `count` 回の中央値が上限の `ratio` を超えるか、時間切れの回があるジョブ。
    時間切れ（`timeouts`）と失敗（`failures`）は分けて数える。"""
    grouped: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for row in rows:
        grouped.setdefault((row["workflow"], row["job"]), []).append(row)
    found = []
    for (workflow, job), got in grouped.items():
        recent = got[:count]
        limit = int(recent[0]["limit"])
        median = statistics.median(r["seconds"] for r in recent)
        timeouts = sum(1 for r in recent if _timed_out(r))
        failures = sum(1 for r in recent if r["conclusion"] in FAILING and not _timed_out(r))
        if median > limit * 60 * ratio or timeouts:
            found.append(
                {
                    "workflow": workflow,
                    "job": job,
                    "median": median,
                    "limit": limit,
                    "runs": len(recent),
                    "timeouts": timeouts,
                    "failures": failures,
                }
            )
    return found


def _job_key(slow: Mapping[str, Any]) -> str:
    return f"{slow['workflow']} / {slow['job']}"


def _ci_section(branch: str, slow: Mapping[str, Any], ratio: float) -> str:
    return (
        f"{HEADING}\n\n| 直近の回数 | 中央値 | 上限（timeout-minutes） | 時間切れ | 失敗 |\n| --- | --- | --- | --- | --- |\n"
        f"| {slow['runs']} | {slow['median'] / 60:.1f} 分 | {slow['limit']} 分 | {slow['timeouts']} | {slow['failures']} |\n\n"
        f"デフォルトブランチ {branch} のジョブ {_job_key(slow)} の直近の所要時間の中央値が上限の {ratio:g} を超えたか、時間切れで終わった回がある。"
        f"ジョブを分けるか速くし、無理なら上限か設定の `queue.{RATIO}` を決め直す。\n"
    )


def _file_or_rewrite(world: World, main: str, issues: dict[str, int], branch: str, slow: Mapping[str, Any], ratio: float) -> None:
    """開いた Issue があれば本文の章を直し、無ければ起票する。"""
    section = _ci_section(branch, slow, ratio)
    number = issues.get(_job_key(slow))
    if number is not None and not world.issue_closed(main, number):
        world.rewrite(main, number, HEADING, section)
        return
    issues[_job_key(slow)] = world.umbrella(main, f"CI のジョブ {_job_key(slow)} の所要時間が時間切れの上限に近い", section)


def watch_ci_time(world: World, main: str, entry: dict[str, Any]) -> None:
    """デフォルトブランチの最新の終わった実行が変わっていれば、ジョブの所要時間を読み、上限に近いジョブを Issue にする。
    読めない・起票できないときは標準エラーへ出し、最後に読んだ実行を進めずに次の間隔で読み直す。"""
    seen = entry.get(CI_TIME)  # 前のバージョンの計画は項目を持たない
    if seen is None:
        seen = {"run": None, "issues": {}}
    try:
        got = world.recent_ci_jobs(main, seen["run"])
        if got is None:
            return
        ratio = float(world.limits(main)[RATIO])
        issues = dict(seen["issues"])
        for slow in slow_jobs(got["jobs"], ratio):
            _file_or_rewrite(world, main, issues, got["branch"], slow, ratio)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 読めない・起票できなくても計画は止めず、次の間隔で読み直す
        print(f"{main} の CI の所要時間を見張れない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return
    entry[CI_TIME] = {"run": got["run"], "issues": issues}
