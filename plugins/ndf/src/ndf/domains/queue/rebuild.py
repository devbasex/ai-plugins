"""`ndf supervisor --rebuild`: 失った計画の記録を、人が決めたことだけを引き継いで、次の `ndf supervisor` が作り直せるようにする（#8065）。

ここでは目印に許したフラグを付けるだけで、記録は作らない。引き継ぐものは、次の最初の周が計画へ入れる（`plan_decisions.restore_plan`）。
最初の書き込みの前に落ちても目印が残るので、次に打てばやり直す。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ndf.contracts import result
from ndf.core import durable_locks, durable_rebuild
from ndf.domains.queue import plan, plan_decisions
from ndf.domains.run import plan_runner, record
from ndf.domains.run.rebuild import busy_result

KEY = "rebuild"


def allow_plan_rebuild(tool: str, folder: Path) -> dict[str, Any]:
    """保存先 `folder` の計画の記録を作り直せるようにし、結果 JSON を返す。断るときは、何も変えない。"""
    url = record.database_url(folder)
    supervisor = plan_runner.live_runner(folder)
    with durable_locks.hold_free(folder, (durable_locks.USE_LOCK,)) as busy:
        if supervisor is not None or busy:
            return busy_result(tool, f"ndf {tool} --rebuild", folder if busy else None, supervisor)
        if durable_rebuild.read_mark(url) is None and not plan_decisions.is_db_gone(folder):
            plan.last_cycle(folder)  # まだ見つけていない壊れなら、ここで退避して同じ文で止まる
            return result.result(tool, result.OK, "計画の記録は壊れていないので、作り直す必要が無い。何も変えていない")
        try:
            found = plan_decisions.read_kept(folder / plan_decisions.FILE)
        except plan_decisions.Unreadable as exc:
            return result.stopped(tool, exc.kind, f"何も変えていない。{exc}")
        moved = durable_rebuild.allow_fresh(url)
    untaken, gone = plan_decisions.untaken_texts(found), plan_decisions.gone_repos(found)
    kept = {**found, "repos": {m: row for m, row in found["repos"].items() if m not in gone}}
    left = f"退避したファイルは {moved} に残した。" if moved else ""
    said = f"計画の記録を作り直せるようにした。{left}引き継ぐもの: {plan_decisions.carried_names(kept)}。"
    if untaken:
        said += f"済んでいるかもしれないので引き継がなかった要望と回答（必要ならもう一度送る）: {' / '.join(untaken)}。"
    if gone:
        said += f"ディレクトリが無いので計画に入れないリポジトリ: {'、'.join(gone)}。"
    said += "次の ndf supervisor が、残りを GitHub か Redmine の今の状態から作り直す"
    metrics = {KEY: {"moved": moved, "carried": plan_decisions.carried_counts(kept), "untaken": untaken, "gone_repos": gone}}
    return result.result(tool, result.OK, said, metrics=metrics, next=result.command(tool))
