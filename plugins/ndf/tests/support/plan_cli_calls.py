"""サブコマンド `ndf lanes` を手元で打つテストの共通部品（`tests/progress/test_plan*.py` が使う）。"""

from __future__ import annotations

import json
from pathlib import Path

from ndf.progress import command, lane, plan, store
from ndf.progress.plan import cli as plan_cli
from result_json import last_result


def run_cli(capsys, *argv: str) -> tuple[int, dict]:
    """`ndf lanes` を打ち、終了コードと結果 JSON を返す。"""
    code = plan_cli.main(list(argv))
    return code, last_result(capsys.readouterr().out)


def write_plan_file(path: Path, doc: dict) -> str:
    """計画の設定をファイルへ書き、そのパスを返す。"""
    path.write_text(json.dumps(doc), encoding="utf-8")
    return str(path)


def sprint_of_lane(repo: Path, lane_name: str, name: str) -> str:
    """CLI と同じ保存先に、レーンのステートマシンを親に持つスプリントのステートマシンを作る（計画は p6）。"""
    root = command.store_root_of(repo)
    rid = command.repo_id(repo)
    with store.open_store(store.default_url(root), root) as st, store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, plan.plan_id(rid, "p6"))
        return store.create_machine(conn, ("sprint", rid, name), view.lanes[lane_name].machine_id, None, [])


def event_counts(repo: Path, name: str) -> dict[str, int]:
    """計画 `name` とそのレーンのステートマシンごとの事象の数（何も書かなかったことを確かめる）。"""
    root = command.store_root_of(repo)
    with store.open_store(store.default_url(root), root) as st, store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, plan.plan_id(command.repo_id(repo), name))
        ids = [view.machine_id, *(s.machine_id for s in view.lanes.values())]
        return {i: len(store.read_events(conn, i)) for i in ids}


def outside_sprint(repo: Path) -> str:
    """どのレーンの子でもないスプリントのステートマシンを作り、その ID を返す。"""
    root = command.store_root_of(repo)
    with store.open_store(store.default_url(root), root) as st, store.transaction(st) as conn:
        return store.create_machine(conn, ("sprint", command.repo_id(repo), "outside"), None, None, [])
