"""`ndf run --rebuild`: 壊れて退避した実行の記録を、次の `ndf run` が空から作り直せるようにする（#8064）。

引き継ぐものは無いので、使っているプロセスが無いことを確かめて、壊れた目印を外すだけである。続きは `claims` が GitHub から決める。
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ndf.contracts import result
from ndf.core import durable_locks, durable_rebuild, places
from ndf.domains.run import plan_identity, plan_runner, record


def allow_rebuild(tool: str, main: Path) -> dict[str, Any]:
    """メインディレクトリ `main` の実行の記録を作り直せるようにし、結果 JSON を返す。使っているプロセスがあれば、何も変えずに断る。"""
    folder = places.resolve("ndf-run", main)
    url = record.database_url(folder)
    mark = durable_rebuild.read_mark(url)
    if mark is None:
        return result.result(tool, result.OK, "実行の記録は壊れていないので、作り直す必要が無い。何も変えていない")
    supervisor = plan_runner.live_runner(plan_identity.queue_store(main))
    with durable_locks.hold_free(folder, (durable_locks.USE_LOCK,)) as busy:
        if supervisor is not None or busy:
            users = [f"ndf run（{_process_text(row)}）" for row in (durable_locks.use_rows(folder) if busy else [])]
            if supervisor is not None:
                users.append(f"ndf supervisor（{_process_text(supervisor)}）")
            why = f"動いているプロセスがあるので、何も変えていない。止めてから ndf run --rebuild をもう一度打つ: {'、'.join(users)}"
            return result.stopped(tool, durable_locks.StoreInUse.kind, why)
        durable_rebuild.clear_mark(url)
    said = (
        f"実行の記録を作り直せるようにした。退避したファイルは {mark['moved']} に残した。引き継いだものは無い。"
        "次の ndf run <番号> が、GitHub の今の状態から続きを決める"
    )
    return result.result(tool, result.OK, said)


def _process_text(row: Mapping[str, Any]) -> str:
    """プロセスの記録 `row` の番号と、動いている画面への入り方。"""
    screen = f"画面は {row['attach']}" if row.get("attach") else "--detach で動かしていないので、画面は打った端末"
    return f"pid {row['pid']}・ホスト {row['host']}・{screen}"
