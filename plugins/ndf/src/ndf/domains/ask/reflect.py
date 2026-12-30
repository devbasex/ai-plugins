"""検証リクエストの回答を、計画（`ndf supervisor`）が動いていなくても対象の Issue に反映する（#7247）。

Issue を変える後処理は `queue.verifications` が持つ。`ndf ask` は子の表の順番が計画より前で読めないので、子プロセス
（`ndf supervisor --reflect-answers`）で呼ぶ。動いている計画が受け持つリポジトリなら、子は何も変えずに計画へ任せる。
反映できなくても回答は残っているので、同じ回答をもう一度渡すか、次に計画が動いたときにやり直す。

Issue の承認の回答（`issue_ask`）では、証跡を書く処理（`run.issue_admission`）を、同じ理由で子プロセス（`ndf run --record-approval <質問の ID>`）で呼ぶ（#7643）。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from ndf import child_command
from ndf.contracts import limits
from ndf.core.json_files import read_json
from ndf.domains.ask import files, issue_ask

LIMIT = "ask.reflect"
# 後処理を呼ぶ `ndf supervisor` のオプション（人は打たない）
TOOL, OPTION = "supervisor", "--reflect-answers"
# Issue の承認の回答から証跡を書く `ndf run` のオプション（人は打たない）と、その結果: 証跡がある・質問の後に題か本文が変わった・
# 質問の後に、コメントの一部が変わったか消えた・すべてが変わったか消えた・守りのファイルの変更をマージしてよいかの決定（証跡は書かない）
RECORD_OPTION = "--record-approval"
OUTCOME, RECORDED, STALE = "outcome", "recorded", "stale"
COMMENTS_PARTLY, COMMENTS_STALE = "comments_partly", "comments_stale"
GUARD_DECIDED = "guard_decided"
_APPROVAL_SAID = {
    RECORDED: "。Issue に証跡を残した",
    STALE: "。質問の後に Issue の題か本文が変わったので、この回答は使わない。新しい内容を確かめてから、もう一度聞く",
    COMMENTS_PARTLY: "。Issue に証跡を残した。質問の後に文が変わったか消えたコメントは、決めなかったものとして、残っていれば確かめ直す",
    COMMENTS_STALE: "。質問の後に、載せたコメントがすべて変わったか消えたので、この回答は使わない。残っていれば確かめ直す",
    GUARD_DECIDED: "。守りのファイルの変更をマージしてよいかの決定を残した。`ndf run` の続きが読む",
}
# 証跡をまだ書けていないときに、起きないこと（質問が持つ項目ごと）
_LEFT_UNDONE = {issue_ask.KEY: "作業は始まらない", issue_ask.COMMENTS: "コメントは渡らない", issue_ask.GUARD: "マージしない"}


def reflect_answer(folder: Path, question: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """回答した検証リクエスト `question` の後処理を呼び、今の状態と、結果の要約に添える 1 文を返す。先に反映していれば呼ばない。"""
    if question["issue"] is not None:
        return question, ""
    failure = _run_after_answer(Path(question["repo"]), TOOL, OPTION)
    now = files.question_at(folder, question["id"]) or question
    if now["issue"] is not None:
        return now, "。Issue に反映した"
    if failure is None:
        return now, "。Issue には ndf supervisor が次のサイクルで反映する"
    print(f"質問 {question['id']} の回答を Issue に反映できない: {failure}", file=sys.stderr, flush=True)
    return now, "。Issue にはまだ反映できていない。同じ回答をもう一度渡すか、次に ndf supervisor が動いたときにやり直す"


def record_issue_approval(folder: Path, question: dict[str, Any]) -> str:
    """Issue の承認の質問 `question` への回答から証跡を書く処理を呼び、結果の要約に添える 1 文を返す。"""
    failure = _run_after_answer(Path(question["repo"]), "run", RECORD_OPTION, question["id"])
    kept = read_json(files.question_file(folder, files.APPLIED, question["id"]))
    if kept is not None:
        return _APPROVAL_SAID[kept[OUTCOME]]
    print(f"質問 {question['id']} の回答の証跡を Issue に書けない: {failure}", file=sys.stderr, flush=True)
    left = next(said for key, said in _LEFT_UNDONE.items() if key in question)
    return f"。Issue にはまだ証跡を書けていないので、{left}。同じ回答をもう一度渡すとやり直す"


def _run_after_answer(repo: Path, tool: str, *args: str) -> Optional[str]:
    """リポジトリ `repo` で、回答の後処理（`ndf <tool> <args>`）を子プロセスで行う。失敗したら理由。"""
    argv = child_command.ndf_command(tool, *args)
    try:
        done = subprocess.run(
            argv, cwd=repo, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, encoding=child_command.CHILD_ENCODING,
            errors="replace", timeout=limits.seconds(LIMIT),
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"{type(exc).__name__}: {exc}"
    return None if done.returncode == 0 else f"終了コード {done.returncode}: {done.stdout.strip()[-2000:]}"
