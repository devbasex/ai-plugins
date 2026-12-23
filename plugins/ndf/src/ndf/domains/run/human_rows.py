"""`ndf run` の検査の工程が、AI が残す手順の無い `human:` の行を見つけて直させる（#7055）。

形は `human_guide` が決める。直すのは手順だけなので、実装の AI を流し直さず、読むだけの AI に行ごとの手順を返させ、行の文はスクリプトが組む。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ndf.domains.run import human_guide, start_conditions
from ndf.domains.run.flow import Job, definition_file
from ndf.domains.run.outside import Failed

# 手順を返させる AI の指示・回答の形・時間の上限の秒
_ASK = {"prompt": "human_rows.md", "schema": human_guide.SCHEMA, "seconds": 600}


def rows_without_guide(unmet: Sequence[str], body: str) -> list[str]:
    """満たせなかった条件 `unmet` のうち、手順の無い `human:` の行。Issue の本文 `body` に既にある行（人か前の実行が書いた行）は除く。"""
    lines = (start_conditions.condition_of(line) for line in body.splitlines())
    known = {start_conditions.same_point(c["text"]) for c in lines if c is not None}
    return [u for u in unmet if _is_human(u) and human_guide.read_guide(u) is None and start_conditions.same_point(u) not in known]


def _is_human(item: str) -> bool:
    found = start_conditions.condition_of(f"- {' '.join(item.split())}")
    return found is not None and found["kind"] == start_conditions.HUMAN and start_conditions.typed(item)


def add_guides(job: Job, step: Mapping[str, Any]) -> None:
    """記録の `unmet` の手順の無い行に、AI が返した手順と行える場所を添える。無ければ AI を呼ばない。揃わなければ止まる。"""
    unmet = job.data.get("unmet")
    if not unmet:
        return
    body = job.outside.issue(job.number)["body"]
    lacking = rows_without_guide(unmet, body)
    if not lacking:
        return
    job.say(f"手順の無い human: の行が {len(lacking)} 件あるので、AI に手順と行える場所を書かせる")
    asked = {**step, **_ASK}
    listed = "\n".join(f"{i}. {' '.join(row.split())}" for i, row in enumerate(lacking, start=1))
    prompt = job.prompt(asked, worktree=job.tree, summary=job.data["summary"], rows=listed)
    answer, spent, account = job.outside.decide(prompt, job.tree, asked, definition_file(asked["schema"]))
    job.charge(spent, account)
    guides = {r["row"]: human_guide.Guide(r["open_at"], r["do"], r["good"], r["place"], r["detail"]) for r in answer["rows"]}
    done = {row: human_guide.with_guide(row, guides[i]) for i, row in enumerate(lacking, start=1) if i in guides}
    fixed = [done[u] if u in done else u for u in unmet]
    if left := rows_without_guide(fixed, body):
        raise Failed(f"human: の行に手順と行える場所が揃わない: {' / '.join(left)}")
    job.save(unmet=fixed)
