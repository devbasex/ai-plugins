"""健全さの見張りの見るもの `token-use`（#7275）: AI を使った先（`token_use`）のうち、本筋の外の先ごとの、消費の割合（%）。

割合がしきい値を超えるか、前の期間からの増え方が `ratio` を超えた先を、超えたとみなす（増え方は、割合が `least` 以上の先だけを比べる）。
本筋の先は表に並べるだけで、行にしない。根拠には割合と回数だけを書き、トークンの量は `--status` の表だけに出す。

超えた先は、起票の前に `health_advice` が AI を 1 回だけ呼ぶ。指示には、その先の実際の呼び出しの入力と回答（`run.ai_samples`。会話だけに残る先は会話の記録）を載せる。
"""

from __future__ import annotations

import itertools
from collections.abc import Iterator, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.contracts import limits
from ndf.domains.queue import (
    discover_run,
    doc_patrol_run,
    events,
    health_handoff_history,
    health_infra_cost,
    history,
    judge_materials,
    proposal_run,
    stocktake_pulls,
    stocktake_run,
    token_talks,
    token_use,
    verify_run,
)
from ndf.domains.queue.health import Asked, Part, Reading, Split, on_one_line
from ndf.domains.queue.token_use import Source
from ndf.domains.run import ai_samples
from ndf.domains.run.ai_samples import Sample

PROMPT, ANSWER = "workflow/queue/health_token_use.md", "workflow/queue/health_token_use.schema.json"
RUN_FOLDER = "workflow/run"
NO_SAMPLE = "（実例は見つからなかった）"
# 計画が呼ぶ先 → 呼び出しの回答の形（残した実例を引く。計画の判断とレフェリーの捌きは同じ 1 回の呼び出しなので、同じ実例を使う）
_SCHEMAS = {
    history.JUDGE: (judge_materials.SCHEMA,),
    history.REFEREE: (judge_materials.SCHEMA,),
    events.STOCKTAKE: (stocktake_run.SCHEMA, stocktake_pulls.SCHEMA),
    discover_run.TOOL: (discover_run.LOOK_SCHEMA, discover_run.CHECK_SCHEMA),
    proposal_run.KEY: (proposal_run.OUTSIDE_SCHEMA, proposal_run.PROPOSE_SCHEMA, proposal_run.JUDGE_SCHEMA),
    token_use.VERIFY: (
        "workflow/verify/usage.schema.json",
        "workflow/verify/sort.schema.json",
        verify_run.PLAN_SCHEMA,
        verify_run.STEP_SCHEMA,
    ),
    token_use.DOCS: (doc_patrol_run.ANSWER,),
    history.HEALTH: (ANSWER, health_infra_cost.ANSWER, health_handoff_history.ANSWER),
}


def measure_health(asked: Asked) -> Optional[Split]:
    """使った先ごとに測る。直近の期間に AI を使った記録が無ければ None。"""
    now = datetime.now(timezone.utc)
    found = token_use.by_source(token_use.uses(asked.main, now - 2 * token_use.period()), now)
    if not any(s.tokens for s in found):
        return None
    main_share = sum(s.share for s in found if s.main)
    parts = tuple(Part(s.id, s.name, _reading(s, asked, main_share)) for s in found if not s.main)
    return Split(parts, tuple({k: v for k, v in s._asdict().items() if k != "growth"} for s in found))


def _reading(source: Source, asked: Asked, main_share: float) -> Reading:
    days = f"{token_use.period().days} 日"
    grown = _growth_line(source, asked, days)
    return Reading(
        source.share,
        (
            f"{source.name} の割合: 直近 {days} は {source.share:g}%、前の {days} は {source.last_share:g}%",
            f"呼び出しの数: 直近 {days} は {source.calls} 回、前の {days} は {source.last_calls} 回",
            *([] if grown is None else [grown]),
            f"比べる相手（ndf run のコーディングと文書を書く工程）の割合: {main_share:.1f}%",
        ),
        grown,
    )


def _growth_line(source: Source, asked: Asked, days: str) -> Optional[str]:
    """増え方がしきい値を超えたことの文。超えていないか、比べないか、目標が無ければ None。"""
    if source.growth is None or asked.ratio is None or asked.target is None or source.share < asked.least or source.growth <= asked.ratio:
        return None
    return f"消費の量が前の {days} から {source.growth:.0%} 増えた（しきい値 {asked.ratio:.0%}）"


# --- AI に聞く -------------------------------------------------------------------


def advice_prompt(main: Path, row: Mapping[str, Any]) -> str:
    """超えた先の行 `row` について、AI に見立てさせる指示。"""
    source = row["id"].partition("/")[2]
    found = [f"### 実例 {i}\n\n入力:\n\n{one.asked}\n\n回答:\n\n{one.answered}" for i, one in enumerate(_samples(main, source), 1)]
    return contracts.load_text(PROMPT).format(
        name=row["label"], evidence="\n".join(f"  - {line}" for line in row["evidence"]), samples="\n\n".join(found) or NO_SAMPLE
    )


def advice_lines(answer: Mapping[str, Any]) -> list[str]:
    """AI の回答を、Issue の本文の行にする。"""
    script = [f"- {on_one_line(one['what'])}: {on_one_line(one['how'])}" for one in answer["by_script"]]
    judged = [f"- {on_one_line(one['what'])}（スクリプトで決められない理由: {on_one_line(one['why'])}）" for one in answer["by_ai"]]
    none = ["- （見つからなかった）"]
    return [
        *("## 原因の見立て", "", on_one_line(answer["cause"]), ""),
        *("## スクリプトで決まる所（機械化する）", "", *(script or none), ""),
        *("## AI の判断が要る所（AI に残す）", "", *(judged or none), ""),
    ]


def _samples(main: Path, source: str) -> list[Sample]:
    """使った先の、直近の呼び出しの実例。回答の形が複数ある先は、形ごとの新しいものから 1 件ずつ取る。"""
    most = int(limits.value(ai_samples.POLICY, "count"))
    if source in (token_talks.BUTLER, token_talks.WAKE):
        return list(itertools.islice(_talk_samples(main, source), most))
    kept = [ai_samples.kept_samples(main, name) for name in _answer_schemas(source)]
    return [one for row in itertools.zip_longest(*kept) for one in row if one is not None][:most]


def _talk_samples(main: Path, source: str) -> Iterator[Sample]:
    """会話の記録だけに残る先の実例（新しい会話の、新しいやり取りから）。"""
    since = datetime.now(timezone.utc) - token_use.period()
    for path in token_talks.recent_talks(token_use.talk_folder(main), since):
        for turn in reversed(list(token_talks.turns(path))):
            if turn.source == source:
                yield Sample(ai_samples.clipped(turn.asked), ai_samples.clipped(turn.answered))


def _answer_schemas(source: str) -> tuple[str, ...]:
    """使った先の呼び出しの回答の形。`ndf run` の工程は工程の定義から引き、定義に無ければ工程と同じ名前の形にする。"""
    if source in _SCHEMAS:
        return _SCHEMAS[source]
    step = source.removeprefix(token_use.RUN_HEAD)
    folder = contracts.contracts_dir() / RUN_FOLDER
    modes = [contracts.load_json(f"{RUN_FOLDER}/{path.name}") for path in sorted(folder.glob("*.json"))]
    named = {s["schema"] for mode in modes if "steps" in mode for s in mode["steps"] if s["id"] == step and "schema" in s}
    return tuple(f"{RUN_FOLDER}/{name}" for name in sorted(named or {path.name for path in folder.glob(f"{step}.schema*")}))
