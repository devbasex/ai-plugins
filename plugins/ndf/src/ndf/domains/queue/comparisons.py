"""動いている A/B テストの状況: 比較ごとの、形ごとの数と進み具合（`--status` の `metrics.comparisons`。#7865）。

数は周が数えて計画のリポジトリの項目 `KEY` に残し、`--status` は残した数だけを読む。設定と目標は出すときに読むので、設定を戻せばすぐに載らなくなる。
形ごとの成績（費用・トークン・点など）の差は載せない。途中の差を見て、比較をやめたり延ばしたりしないためである。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.domains.queue import judge_compare
from ndf.domains.queue.priority import repo_settings
from ndf.domains.queue.shape import AB_STOPS, COMPARISONS
from ndf.domains.run import ab_decide, flow
from ndf.domains.run.talk_form_decide import AB, ARMS, COMPARE, JUDGE_PREFIX, RUN_PREFIX, SETTING_KEYS

KEY = COMPARISONS
# 比較の相手: 計画の判断の AI と、`ndf run` の AI
JUDGE, RUN = "judge", "run"


def run_counts(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """`ndf run` の記録の集計の行 `rows`（`outcome.recorded_rows`）の、群を割り当てた Issue の数と、止まったままの数。"""
    found = ab_decide.by_arm(rows)
    arms = {arm: found[arm] if arm in found else [] for arm in ARMS}
    return {
        "done": sum(map(len, arms.values())),
        "arms": {arm: {"count": len(own), "failed": sum(r["result"] == flow.STOPPED for r in own)} for arm, own in arms.items()},
    }


def comparison_rows(main: str, entry: Mapping[str, Any], env: Mapping[str, str]) -> list[dict[str, Any]]:
    """リポジトリ `main` の動いている比較。設定が比べる値でないもの・目標に届いたもの・周がまだ数えていないものは載せない。"""
    conf, counts = repo_settings(main, env), entry[KEY]
    rows = []
    if JUDGE in counts and conf.resolve(SETTING_KEYS[JUDGE_PREFIX]).value == COMPARE:
        goal = int(conf.resolve(judge_compare.COUNT).value)
        if counts[JUDGE]["done"] < goal:
            rows.append(_row(JUDGE, main, goal, counts[JUDGE], frozenset()))
    if RUN in counts and conf.resolve(SETTING_KEYS[RUN_PREFIX]).value == AB:
        rows.append(_row(RUN, main, None, counts[RUN], frozenset(s["arm"] for s in entry[AB_STOPS])))
    return rows


def _row(target: str, main: str, goal: Optional[int], counts: Mapping[str, Any], stopped: frozenset[str]) -> dict[str, Any]:
    arms = [{"arm": arm, **got, "stopped": arm in stopped} for arm, got in counts["arms"].items()]
    return {"target": target, "repo": main, "goal": goal, "done": counts["done"], "arms": arms}
