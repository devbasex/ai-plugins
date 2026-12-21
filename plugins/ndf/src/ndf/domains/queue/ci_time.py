"""`ndf supervisor` の CI の時間の見張り（#6484。レフェリーの責務）: デフォルトブランチの最近の CI の実行の、ジョブごとの所要時間を
ワークフローの `timeout-minutes` と比べ、上限に近いジョブを Issue にする。

- 確かめのサイクル（`queue_guard`。AI を使わない休みの読み直し）で呼ぶ。読むのは、デフォルトブランチの最新の終わった実行が変わったときだけにする
- ジョブごとに直近 `ci_jobs.RUNS` 回の所要時間の中央値を取り、`timeout-minutes`（書かなければ GitHub の既定）の割合の設定
  （`.ndf/release.json` の `queue` の `RATIO`。既定 2/3）を超えるか、時間切れの回があれば、ジョブの名前・中央値・上限を本文に書いた Issue を起票する。
  1 回の読み取りで多くのジョブが当たっても、Issue は 1 つにまとめる（#6805）
- 時間切れ（ランナーが付き、通らずに終わり、所要が上限に達した。取り消し `cancelled` を含む）は、失敗（`ci.FAILING`）と分けて数え、同じ Issue に書く。
  ランナーが付かないまま終わったジョブと、上限に達する前の取り消しは数えない（`ci_jobs.job_rows`）
- 当たったジョブのどれかで開いた Issue があれば、本文の `HEADING` の章を今の値に直すだけにする（計画の `CI_TIME` に Issue の番号を持つ）
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ndf.domains.queue.ci_jobs import slow_jobs

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 計画の項目: 最後に読んだ実行の ID（`run`）と、ジョブごとの起票した Issue（`issues`）
CI_TIME = "ci_time"
# 上限に対する割合の設定のキー（`.ndf/release.json` の `queue`）
RATIO = "ci_time_ratio"
HEADING = "## CI の所要時間"


def _job_key(slow: Mapping[str, Any]) -> str:
    return f"{slow['workflow']} / {slow['job']}"


def _ci_section(branch: str, slows: Sequence[Mapping[str, Any]], ratio: float) -> str:
    lines = "".join(
        f"| {_job_key(s)} | {s['runs']} | {s['median'] / 60:.1f} 分 | {s['limit']} 分 | {s['timeouts']} | {s['failures']} |\n"
        for s in slows
    )
    return (
        f"{HEADING}\n\n| ジョブ | 直近の回数 | 中央値 | 上限（timeout-minutes） | 時間切れ | 失敗 |\n| --- | --- | --- | --- | --- | --- |\n{lines}\n"
        f"デフォルトブランチ {branch} の上のジョブは、直近の所要時間の中央値が上限の {ratio:g} を超えたか、時間切れで終わった回がある。"
        f"ジョブを分けるか速くし、無理なら上限か設定の `queue.{RATIO}` を決め直す。\n"
    )


def _title(slows: Sequence[Mapping[str, Any]]) -> str:
    if len(slows) == 1:
        return f"CI のジョブ {_job_key(slows[0])} の所要時間が時間切れの上限に近い"
    return f"CI の {len(slows)} 件のジョブの所要時間が時間切れの上限に近い"


def _file_or_rewrite(
    world: World, main: str, issues: dict[str, int], branch: str, slows: Sequence[Mapping[str, Any]], ratio: float
) -> None:
    """1 回の読み取りで当たったジョブ `slows` を 1 つの Issue にまとめる（#6805）。当たったジョブのどれかに開いた Issue があれば本文の章を直し、
    無ければ起票する。"""
    section = _ci_section(branch, slows, ratio)
    known = [issues[_job_key(s)] for s in slows if _job_key(s) in issues]
    number = next((n for n in known if not world.issue_closed(main, n)), None)
    if number is not None:
        world.rewrite(main, number, HEADING, section)
    else:
        number = world.umbrella(main, _title(slows), section)
    for slow in slows:
        issues[_job_key(slow)] = number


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
        slows = slow_jobs(got["jobs"], ratio)
        if slows:
            _file_or_rewrite(world, main, issues, got["branch"], slows, ratio)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 読めない・起票できなくても計画は止めず、次の間隔で読み直す
        print(f"{main} の CI の所要時間を見張れない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return
    entry[CI_TIME] = {"run": got["run"], "issues": issues}
