"""健全さの見張り（`watch_health`）が、起票の前に AI へ減らし方を聞く 1 回（`ndf supervisor --health-advice`。#7275）。

定義の `advice` が真の見るものだけが使う。計画の側が、しきい値を超えて起票すると決めた行を入力のファイル `IN` に置いて、この子プロセスを
1 回だけ起動する。指示と回答の形・読み方は、見るもののモジュール（`advice_prompt`・
`ANSWER`・`advice_lines`）が持つ。Issue の読み書きはせず、本文に載せる行を結果 JSON で返す。
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ndf import cli
from ndf.contracts import limits, result
from ndf.core import json_files, places
from ndf.core.converge.participants import READ_TOOLS
from ndf.domains.queue import health, release_run
from ndf.domains.run.ai import Failed, Launch, call_ai
from ndf.domains.run.spend import Spend

TOOL = cli.tool_of(f"{__package__}.cli")
OPTION = "--health-advice"
KEY = "health_advice"
POLICY = "queue.health-advice"
# 聞く行・標準出力・標準エラーのファイル（`ndf run` の記録の保存先の中）
IN, OUT, ERR = "health-advice.in.json", "health-advice.out", "health-advice.err"


def write_over_row(folder: Path, row: Mapping[str, Any]) -> None:
    """起動する 1 回の入力（しきい値を超えた行）を書く。"""
    json_files.write_json(folder / IN, dict(row))


def main(main_dir: Path) -> dict[str, Any]:
    """`ndf supervisor --health-advice` の本体。AI を 1 回呼び、本文に載せる行を返す。"""
    spent, lines, error = Spend(), list[str](), None
    try:
        row = json.loads((places.resolve("ndf-run", main_dir) / IN).read_text(encoding="utf-8"))
        item = health.health_items()[row["item"]]
        module = importlib.import_module(item.module)
        prompt, schema = module.advice_prompt(main_dir, row), module.ANSWER
        answer, spent, _account = call_ai(prompt, main_dir, limits.seconds(POLICY), schema, Launch(None, READ_TOOLS, (main_dir,)))
        lines = module.advice_lines(answer)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 会話の記録・AI のどの失敗でも、理由を返して次の間隔を待つ
        if isinstance(exc, Failed):
            spent = exc.spent
        error = f"減らし方を AI に聞けない: {type(exc).__name__}: {exc}"
    metrics = {"lines": lines, "error": error, **spent.fields()}
    if error is not None:
        return result.stopped(TOOL, "precondition", error, metrics={KEY: metrics})
    return result.result(TOOL, result.OK, "減らし方を AI に聞いた", metrics={KEY: metrics})


def advice_result(folder: Path) -> dict[str, Any]:
    """計画が読む、終わった 1 回の結果（metrics の `health_advice`）。結果を出さずに終わっていれば `error` に理由。"""
    try:
        return dict(json.loads(release_run.written_last(folder / OUT))["metrics"][KEY])
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 落ちた子は結果 JSON を出さない
        reason = f"減らし方を AI に聞く子が結果を出さずに終わった: {release_run.written_last(folder / ERR) or '標準エラーも空'}"
        return {"lines": [], "error": reason, **Spend(unread=1).fields()}
