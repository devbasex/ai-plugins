"""`ndf run` の検査の工程が、AI が残す手順の無い `human:` の行を見つけて直させる（#7055）。
PR を出す工程は、この作業場所のテスト手順書に同じ文の見出しがある行へ、その場所を添える（#7248）。

形は `human_guide` が決める。直すのは手順だけなので、実装の AI を流し直さず、読むだけの AI に行ごとの手順を返させ、行の文はスクリプトが組む。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.domains.run import guides, human_guide, start_conditions
from ndf.domains.run.flow import Job, definition_file
from ndf.domains.run.outside import Failed

# 手順を返させる AI の指示・回答の形・時間の上限の秒
_ASK = {"prompt": "human_rows.md", "schema": human_guide.SCHEMA, "seconds": 600}


def rows_without_guide(unmet: Sequence[str], body: str) -> list[str]:
    """満たせなかった条件 `unmet` のうち、手順・行える場所か、必要な OS の無い `human:` の行。Issue の本文 `body` に既にある行（人か前の実行が書いた行）は除く。"""
    lines = (start_conditions.condition_of(line) for line in body.splitlines())
    known = {start_conditions.same_point(c["text"]) for c in lines if c is not None}
    return [u for u in unmet if _is_human(u) and not human_guide.is_complete(u) and start_conditions.same_point(u) not in known]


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
    written = {r["row"]: human_guide.Guide(**{k: v for k, v in r.items() if k != "row"}) for r in answer["rows"]}
    done = {
        row: human_guide.with_guide(row, written[i]._replace(procedure=_procedure_of(row)))
        for i, row in enumerate(lacking, start=1)
        if i in written
    }
    fixed = [done[u] if u in done else u for u in unmet]
    if left := rows_without_guide(fixed, body):
        raise Failed(f"human: の行に手順と行える場所（特定の OS の実機なら OS も）が揃わない: {' / '.join(left)}")
    job.save(unmet=fixed)


def _procedure_of(row: str) -> Optional[str]:
    """行 `row` に書いてあるテスト手順書の場所。"""
    guide = human_guide.read_guide(row)
    return None if guide is None else guide.procedure


def point_to_procedures(job: Job) -> None:
    """記録の `unmet` の `human:` の行のうち、作業場所のテスト手順書に同じ文の見出しがあるものに、その場所を添える。書いてある場所は変えない。"""
    unmet = job.data.get("unmet")
    if not unmet or not any(map(_is_human, unmet)):
        return
    places = {start_conditions.same_point(heading): f"{path}#{heading}" for path, heading in guides.procedure_headings(job.tree)}
    pointed = [_pointed(u, places) for u in unmet]
    if pointed != unmet:
        job.save(unmet=pointed)


def _pointed(row: str, places: Mapping[str, str]) -> str:
    """行 `row` に、同じ文の見出しの場所（`places`。見出し → `パス#見出し`）を添えた文。添えるものが無ければそのまま。"""
    guide = human_guide.read_guide(row) if _is_human(row) else None
    if guide is None or guide.procedure is not None:
        return row
    said = human_guide.without_guide(row).removeprefix(f"{start_conditions.HUMAN}:")
    found = places.get(start_conditions.same_point(said))
    return row if found is None else human_guide.with_guide(row, guide._replace(procedure=found))
