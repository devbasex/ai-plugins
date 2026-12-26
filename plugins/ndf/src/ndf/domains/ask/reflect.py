"""検証リクエストの回答を、計画（`ndf supervisor`）が動いていなくても対象の Issue に反映する（#7247）。

Issue を変える後処理は `queue.verifications` が持つ。`ndf ask` は子の表の順番が計画より前で読めないので、子プロセス
（`ndf supervisor --reflect-answers`）で呼ぶ。動いている計画が受け持つリポジトリなら、子は何も変えずに計画へ任せる。
反映できなくても回答は残っているので、同じ回答をもう一度渡すか、次に計画が動いたときにやり直す。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from ndf import child_command
from ndf.contracts import limits
from ndf.domains.ask import files

LIMIT = "ask.reflect"
# 後処理を呼ぶ `ndf supervisor` のオプション（人は打たない）
OPTION = "--reflect-answers"


def reflect_answer(folder: Path, question: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """回答した検証リクエスト `question` の後処理を呼び、今の状態と、結果の要約に添える 1 文を返す。先に反映していれば呼ばない。"""
    if question["issue"] is not None:
        return question, ""
    failure = _run_reflection(Path(question["repo"]))
    now = files.question_at(folder, question["id"]) or question
    if now["issue"] is not None:
        return now, "。Issue に反映した"
    if failure is None:
        return now, "。Issue には ndf supervisor が次のサイクルで反映する"
    print(f"質問 {question['id']} の回答を Issue に反映できない: {failure}", file=sys.stderr, flush=True)
    return now, "。Issue にはまだ反映できていない。同じ回答をもう一度渡すか、次に ndf supervisor が動いたときにやり直す"


def _run_reflection(repo: Path) -> Optional[str]:
    """リポジトリ `repo` の、まだ反映していない回答の後処理を子プロセスで行う。失敗したら理由。"""
    argv = child_command.ndf_command("supervisor", OPTION)
    try:
        done = subprocess.run(
            argv, cwd=repo, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, encoding=child_command.CHILD_ENCODING,
            errors="replace", timeout=limits.seconds(LIMIT),
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"{type(exc).__name__}: {exc}"
    return None if done.returncode == 0 else f"終了コード {done.returncode}: {done.stdout.strip()[-2000:]}"
