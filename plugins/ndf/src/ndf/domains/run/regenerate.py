"""マージ先との衝突のうち、マージで作り直すファイル（設定の `workflow.regenerate`）を、AI を呼ばずに生成のコマンドで作り直す（#6067）。

設定は、パスのパターン（`paths`。git の `:(glob)` の書式）と生成のコマンド（`command`）の組の並びで、マージ先のブランチの `.ndf/project.json` から読む
（作業場所の設定は、衝突してマーカーが残っていることがある）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.adapters import git_index
from ndf.adapters.git import Git
from ndf.core import json_pointer
from ndf.domains.release.record_decide import glob_matches
from ndf.domains.run import destination
from ndf.domains.run.flow import Job

# マージで作り直すファイルの設定の位置
REGENERATE = "/workflow/regenerate"
# インデックスの衝突の項目のステージの番号（作業ブランチの側と、マージ先の側）
_OURS, _THEIRS = "2", "3"


def settle_generated(job: Job, git: Git, seconds: float, env: Mapping[str, str]) -> Optional[str]:
    """衝突したファイルがすべて作り直すファイルなら、作り直してマージをコミットし None。ほかは衝突を残し、AI への失敗の記録に足す文を返す。"""
    entries = git_index.unmerged_entries(git)
    files = sorted({path for path, _ in entries})
    rows = _generator_rows(job, files)
    commands = list(dict.fromkeys(r["command"] for r in rows.values() if r is not None))
    if not commands:
        return ""
    if None in rows.values():
        return _command_note("ほかの衝突を解いた後に", commands)
    theirs = [f for f in files if (f, _THEIRS) in entries]
    if theirs:  # マーカーを読めない生成のコマンドもあるので、マージ先の側の中身にしてから作り直す
        git.run("restore", "--theirs", "--", *theirs)
    for path in set(files) - set(theirs):  # マージ先が消した
        (job.tree / path).unlink(missing_ok=True)
    failed = _generator_log(job, commands, seconds, env)
    if failed is not None:
        both = [f for f in theirs if (f, _OURS) in entries]
        if both:
            git.run("restore", "--merge", "--", *both)  # マーカーの残る形へ戻して AI に渡す
        return f"{_command_note('原因を直した後に', commands)}\n\n{failed}"
    git.run("add", "-A")
    git.run("commit", "-m", f"{job.data['base']} をマージし、衝突した生成物を作り直す")
    job.say(f"衝突した生成物を AI を呼ばずに作り直した: {', '.join(files)}")
    return None


def _generator_log(job: Job, commands: list[str], seconds: float, env: Mapping[str, str]) -> Optional[str]:
    """生成のコマンドを順に打つ。落ちたらそこでやめ、コマンドと出力の末尾を返す。"""
    for command in commands:
        out = job.outside.command(command, job.tree, seconds, env=env)
        if out is not None:
            return f"生成のコマンドが落ちた: {command}\n{out}"
    return None


def without_generated(job: Job, files: Sequence[str]) -> list[str]:
    """`files` から、マージで作り直すファイルを除いたもの。"""
    return [f for f, row in _generator_rows(job, files).items() if row is None]


def _generator_rows(job: Job, files: Sequence[str]) -> dict[str, Optional[dict[str, Any]]]:
    """ファイルごとの、当たる設定の組。作り直すファイルでなければ None。"""
    rows = json_pointer.value_of(destination.project(job), REGENERATE, [])
    return {f: next((r for r in rows if any(glob_matches(p, f) for p in r["paths"])), None) for f in files}


def _command_note(when: str, commands: list[str]) -> str:
    return f"次のコマンドで作り直すファイルは、手で解かず、{when}実行して作り直す:\n" + "\n".join(f"- {c}" for c in commands)
