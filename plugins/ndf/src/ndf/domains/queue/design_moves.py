"""`ndf supervisor` が、設計の承認を待つ条件待ちの Issue を要求の承認に置き換える（#7077）。本文の書き換えは `run.design_move` が行う。"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from ndf.domains.queue import decisions, start_waits
from ndf.domains.queue.settle_release import collect_failure
from ndf.domains.queue.shape import WAITS, issue_name
from ndf.domains.run import design_move, requirement_gate

if TYPE_CHECKING:
    from ndf.domains.queue.world import World


def replace_designs(world: World, main: str, entry: dict[str, Any]) -> None:
    """設計の承認を待つ Issue を要求の承認に置き換え、出した設計の承認の質問を取り下げる。フィーチャートグルが Off なら何もしない。

    同じ判断を 2 つ問わないよう、置き換えられなかった行もこのサイクルでは質問にしない。本文は次のサイクルで読み直すので、置き換えた Issue は
    そこで流れて、`ndf run` が要求の承認の材料をまとめる。置き換えられない Issue があれば、ほかを済ませてから例外にする。"""
    asked = decisions.waiting_designs(main)
    found = [(w, [c for c in start_waits.decisions_of(w) if decisions.names_design(c["text"])]) for w in entry[WAITS]]
    rows = [(row, designs) for row, designs in found if designs or row["issue"] in asked]
    if not rows or not requirement_gate.turned_on(Path(main)):
        return
    errors: list[str] = []
    for row, designs in rows:
        number = row["issue"]
        for condition in designs:
            condition["met"] = True
        row["updated_at"] = None
        with collect_failure(errors, f"{issue_name(entry, number)} の設計の承認を要求の承認に置き換えられない"):
            for ident in asked[number] if number in asked else ():
                decisions.retract_decision(main, ident, design_move.REPLACED)
            world.replace_design(main, number)
    if errors:
        raise RuntimeError(" / ".join(errors))
