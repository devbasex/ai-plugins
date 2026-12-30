"""設計だけを作る回（`design_ahead.DRAWING`）で落ちた CI の扱い（#7667）。

設計の PR は文書だけを変えるので、設計のファイルに関わらない検査の失敗は、この回では直せない。AI を呼ばずに CI を再実行する（`ci_rerun`）。
関わる失敗は AI が直す。その直しが設計の外のファイルを変えたら、元に戻して中身を Issue の本文に残す。
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Optional

from ndf.adapters.git import MERGE_HEAD, Git
from ndf.adapters.secret_lines import redact
from ndf.domains.run import design_ahead, found_outside
from ndf.domains.run.claims import call_or_say
from ndf.domains.run.docs import changed_files
from ndf.domains.run.flow import RERUN_REASON, Job
from ndf.domains.run.outside import QUEUE_FALLEN, Failed, fallen_names

# 範囲外の直しを残す、Issue の本文の章
HEADING = "## ndf run からの知らせ（設計の範囲外の直し）"
_UNRELATED = "設計だけを作る回で、落ちた検査が設計のファイルに関わらない"


def skip_repair(job: Job, failure: str) -> bool:
    """CI の失敗 `failure` が設計のファイルに関わらないなら、AI に直させないと決め、再実行の理由を記録に残して真を返す。

    マージ先をマージしただけでまだ push していない先頭には CI の結果が無いので、再実行は頼まず、push して CI を始めから流す。"""
    git = Git(job.tree)
    if not _drawing_alone(job, git) or not fallen_names(failure):
        return False
    if design_ahead.concerns_design(failure, changed_files(git, job.changed_since()), git.run("ls-files", "-z").split("\0")):
        return False
    pushed = git.commit_or_none(f"refs/remotes/{job.data['remote']}/{job.data['branch']}") == git.rev_parse("HEAD")
    job.say(f"{_UNRELATED}ので、AI に直させない（{', '.join(sorted(fallen_names(failure)))}）")
    job.save(**{RERUN_REASON: _UNRELATED if pushed else None})
    return True


def outside_now(job: Job) -> frozenset[str]:
    """作業場所で今変わっている、設計の外のファイル。設計だけの回でないか、マージの途中（衝突を解く間）なら空。"""
    git = Git(job.tree)
    if not _drawing_alone(job, git):
        return frozenset()
    git.run("add", "-A")
    return frozenset(design_ahead.outside_design(changed_files(git, job.changed_since())))


def put_back(job: Job, before: Collection[str], fixed: str, failure: str) -> Optional[str]:
    """AI の直し `fixed` が、直す前（`before`）には変わっていなかった設計の外のファイルを変えていれば、元に戻して中身を残す。

    ほかに直しが残らなければ、CI を再実行する理由を返す。CI の失敗でなければ、この回では直せないので `Failed`。"""
    strays = sorted(outside_now(job) - set(before))
    if not strays:
        return None
    git = Git(job.tree)
    git.run("restore", "--source=HEAD", "--staged", "--worktree", "--", *strays)
    _keep_note(job, strays, fixed)
    if git.run("status", "--porcelain"):
        return None
    why = f"失敗を直すには、設計の範囲外のファイル（{', '.join(strays)}）の変更が必要である"
    if fallen_names(failure) or failure.startswith(QUEUE_FALLEN):
        return why
    raise Failed(f"設計だけを作る回では直せない: {why}")


def _drawing_alone(job: Job, git: Git) -> bool:
    return bool(job.data.get(design_ahead.DRAWING)) and git.commit_or_none(MERGE_HEAD) is None


def _keep_note(job: Job, strays: Sequence[str], fixed: str) -> None:
    """範囲外の直しを、Issue の本文と、オーガナイザーへ届く範囲外の Issue に残す。"""
    fixed = " ".join(redact(fixed).split())
    job.say(f"設計の範囲外の変更を元に戻した: {', '.join(strays)}")
    why = "設計だけを作る回では、設計の承認の前にほかのファイルを変えない"
    found_outside.keep_found(job, [{"what": fixed, "where": ", ".join(strays), "why": why, "action": "起票する"}])
    text = "\n".join([f"{why}ので、AI の次の直しは元に戻した。別に直す。", "", f"- 直しの中身: {fixed}", *(f"- `{f}`" for f in strays)])
    call_or_say(job, "設計の範囲外の直しを Issue に書けない", lambda: job.outside.note_in_issue(job.number, HEADING, text))
