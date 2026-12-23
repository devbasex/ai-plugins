"""`ndf run` の切り替えの工程（`switch`）。実装の後（検査の前）とデプロイの前（文書を書く前）に、後の工程のモードを上げるか下げるかを AI に選ばせる（#5739）。

選択肢は工程の定義の `to` の `up`・`down`（先のモード・進め直す工程・当たる条件 `when`）で、AI は Issue と差分を読み、当たる向きか `stay` を返す。
当たれば記録の `switch` に残し、流れ（`flow._switch`）がその定義へ移る。先のモードの検査とレビューを通すため、どの向きも検査から進め直す（#7033）。一度上げた後は下げない（上げ下げを繰り返さないため）。
AI は読むだけの Tool で作業場所へ閉じ込めて起動する（`Outside.decide`）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

from ndf import contracts
from ndf.domains.run.flow import KEPT_APPROVAL, Job, definition_file, restart_review


def risks() -> str:
    """危ない変更と見る条件の文（`risks.json`）。上げる条件 `when` の `{risks}` と、レビューが必要かの見分け（`need_review`）の指示へ差し込む。"""
    return str(contracts.load_json(definition_file("risks.json"))["risks"])


def _offered(job: Job, step: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """工程 `step` で選べる向きと、その先（条件 `when` の `{risks}` は差し込み済み）。一度上げた後は下げる向きを外す。"""
    raised = any(m["toward"] == "up" for m in job.data["mode_switches"])
    return {d: {**to, "when": to["when"].format(risks=risks())} for d, to in step["to"].items() if not (d == "down" and raised)}


def switch(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """AI に向きを選ばせ、上げる・下げるなら記録の `switch` に先のモードと工程を残す。選べる向きが無ければ AI を呼ばない。"""
    offered = _offered(job, step)
    if not offered:
        job.skip()
        return
    prompt = job.prompt(
        step,
        worktree=job.tree,
        mode=job.data.get("mode"),
        reason=job.data.get("mode_reason"),
        label=step["label"],
        options="\n".join(f"- {d}: {o['when']} → モード {o['mode']} へ切り替える" for d, o in offered.items()),
        diff=job.worktree_diff(),
    )
    answer, spent, account = job.outside.decide(prompt, job.tree, step, definition_file(step["schema"]))
    job.charge(spent, account)
    picked = offered.get(answer["toward"])
    if picked is None:  # stay か、この工程で選べない向き
        job.say(f"モード {job.data.get('mode')} のまま進む: {answer['reason']}")
        return
    # 上げた先の観点で、レビューも、CI の失敗を直す前の承認も取り直す
    again = {KEPT_APPROVAL: None, **restart_review(job.data)} if answer["toward"] == "up" else {}
    job.save(switch={"mode": picked["mode"], "step": picked["step"], "toward": answer["toward"], "reason": answer["reason"]}, **again)
