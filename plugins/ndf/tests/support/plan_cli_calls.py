"""サブコマンド `ndf lanes` を手元で打つテストの共通部品（`tests/progress/test_plan*.py` が使う）。"""

from __future__ import annotations

import json
from pathlib import Path

from ndf import identity
from ndf.core import durable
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
    root = durable.store_root(identity.load().name, repo)
    rid = command.repo_id(repo, root)
    with store.open_store(store.default_url(root), root) as st, store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, plan.plan_id(rid, "p6"))
        return store.create_machine(conn, ("sprint", rid, name), view.lanes[lane_name].machine_id, None, [])
