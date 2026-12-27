"""課題発見（`discover_run`）の「開発」と「非機能」の観点に渡す材料の文を、集めた値から組む（#6602・#7446）。

集めるのは `discover_run.RealOutside` で、ここは git・GitHub・ファイルを読まない。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.adapters import run_log
from ndf.core import json_pointer
from ndf.domains.queue import ci_jobs
from ndf.domains.run import flow, report

# 計測のコマンドの出力を渡す末尾の文字数・材料に並べる止まった Issue の数
MEASURE_CHARS, STOPPED_SHOWN = 4000, 20
# 「開発」の材料の、変更の多いファイルを数える直近の日数と、並べるファイルの数（#7446）
HOT_DAYS, HOT_SHOWN = 90, 20
# 「開発」の材料の、CI のジョブ 1 つの行（`ci_jobs.slow_jobs` の行で埋める）
CI_LINE = (
    "- CI {workflow} / {job}: 直近 {runs} 回の所要の中央値 {median:g} 秒（上限 {limit} 分）・失敗 {failures} 回・時間切れ {timeouts} 回"
)
# 「開発」の材料の、前の週より悪くなった MVV の数値の行
DRIFT_LINE = "- 前の週より悪くなった MVV の数値（{week}。前の週 {compared_with} と比べて）: {shown}"


def ci_text(rows: Sequence[Mapping[str, Any]]) -> str:
    """CI のジョブの行（`ci_jobs.job_rows`）を、ジョブごとの直近の所要の中央値・上限・失敗と時間切れの回数の行にする（「開発」の材料）。
    `ci_jobs.slow_jobs` の割合を 0 にして、上限に近いかによらず全部のジョブを数える。"""
    jobs = ci_jobs.slow_jobs(rows, 0.0)
    if not jobs:
        return "- CI の実行の記録が無い"
    return "\n".join(CI_LINE.format(**j) for j in jobs)


def stops_text(items: Sequence[Mapping[str, Any]]) -> str:
    """`ndf run` の記録の集計の行（`report.rows`）から、止まった Issue の数・費用・止まりの時間の合計と、新しい番号の止まった Issue（「開発」の材料）。"""
    sums = report.time_and_stop_sums(items)
    stopped = [i for i in items if i["result"] in (flow.STOPPED, flow.USER_STOP)]
    names = "・".join(f"{i['name']}（{i['result']}）" for i in stopped[-STOPPED_SHOWN:]) or "無い"
    return (
        f"- ndf run の記録 {len(items)} 件のうち止まった実行 {sums['stopped']} 件（費用 {sums['stopped_usd']:g} USD）・"
        f"止まりの時間の合計 {sums['breakdown_seconds'][report.STOP]} 秒\n- 止まった Issue（新しい {STOPPED_SHOWN} 件まで）: {names}"
    )


def worse_week(weeks: Sequence[Mapping[str, Any]], current: str) -> Optional[dict[str, Any]]:
    """週ごとの比べ（`report.per_week`）のうち、終わった最後の週（`current` の週より前）で前の週より悪くなった数値（着手からマージまでの中央値・
    PR を出してからマージまでの中央値・費用の中央値・手戻り率・取り消した PR の割合。どれも大きいほど悪い）。比べる週が無いか、悪くなった数値が無ければ None。"""
    done = [w for w in weeks if w["week"] < current]
    if not done or "change" not in done[-1]:
        return None
    last = done[-1]
    worse = [{"metric": k, "value": last[k], "change": change} for k, change in last["change"].items() if change is not None and change > 0]
    if not worse:
        return None
    return {"week": last["week"], "compared_with": last["compared_with"], "drifted": worse}


def worse_text(found: Optional[Mapping[str, Any]]) -> str:
    """悪くなった数値（`drift_of`）の材料の行。無ければそう書く。"""
    if found is None:
        return "- 前の週より悪くなった MVV の数値は無い（前に渡した週は渡さない）"
    shown = "・".join(f"{report.WEEKLY_NAMES[d['metric']]} = {d['value']:g}（{d['change']:+g}）" for d in found["drifted"])
    return DRIFT_LINE.format(week=found["week"], compared_with=found["compared_with"], shown=shown)


def code_measures(project: Mapping[str, Any]) -> list[dict[str, Any]]:
    """設定の計測のコマンド（`materials.code_measures`）。書いていない（`unknown` を含む）なら空。"""
    return list(json_pointer.value_of(project, "/materials/code_measures", []))


def failures_text(project: Mapping[str, Any]) -> str:
    """設定の失敗の記録のパス（`materials.failures`）の行（「開発」の材料）。中身は調べる AI が Read で読む。"""
    paths = json_pointer.value_of(project, "/materials/failures", [])
    if not paths:
        return "- 設定の失敗の記録（materials.failures）が無い"
    return "\n".join(["- 失敗の記録（materials.failures。Read で読む）:", *(f"  - {p}" for p in paths)])


def hot_files_text(pulls: Mapping[str, int], paths: Sequence[str]) -> str:
    """ファイルごとの変えた PR の数（`doc_split_world.pull_counts`）から、`paths` にあるものを多い順に並べた行（「開発」の材料）。"""
    files = sorted((p for p in paths if p in pulls), key=lambda p: (-pulls[p], p))[:HOT_SHOWN]
    if not files:
        return f"- 直近 {HOT_DAYS} 日の git の履歴に、変更のあった文書でないファイルは無い"
    head = f"- 変更の多いファイル（直近 {HOT_DAYS} 日の git の履歴。変えた PR の数。多い順に {HOT_SHOWN} 件まで）:"
    return "\n".join([head, *(f"  - {p}: {pulls[p]} 本" for p in files)])


def measures_text(results: Sequence[Mapping[str, Any]]) -> str:
    """計測のコマンドの結果（`name`・`code`・`output`）を、秘密を伏せて末尾 `MEASURE_CHARS` 文字に詰めた材料の文にする（「非機能」の材料）。"""
    if not results:
        return "- 設定の計測のコマンド（materials.code_measures）が無い"
    parts = []
    for got in results:
        output = run_log.redact_output(str(got["output"]))[-MEASURE_CHARS:]
        parts.append(f"- 計測 {got['name']}（終了コード {got['code']}）:\n```\n{output}\n```")
    return "\n".join(parts)
