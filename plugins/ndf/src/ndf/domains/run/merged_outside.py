"""人が GitHub で直接マージしたか閉じた PR の続き（#7180）。

承認かマージを待つ間に PR がマージされていれば、それを人の決定とみなして、承認を待たずに次の工程へ進む。レビューで承認されたことにはせず
（`merge_approved_head` を書かない）、記録の `merged_outside` と Issue に 1 行残す。承認の工程（`gate`）とマージの工程（`steps`）が同じ判定を使う。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf.adapters.git import Git
from ndf.adapters.github import Pull
from ndf.adapters.github_pulls import pull_url
from ndf.domains.run import claims, destination, flow, on_github
from ndf.domains.run.flow import Job
from ndf.domains.run.outside import Failed

# 記録の項目: 人が外でマージした PR（`pr`）・Issue にも書いた 1 行（`note`）・気づいた時刻（`at`）
KEY = "merged_outside"
# Issue の本文の見出し。`## ndf run` で始め、人の書き換えと見分ける（`leftover.NDF_HEADINGS`）
HEADING = "## ndf run からの知らせ（外でのマージ）"


def _entered_whole(job: Job, waited: bool) -> bool:
    """この Issue の PR がもうマージされていて、作業場所の先頭がすべて入っているか。開いていれば偽。

    `waited`（人の承認かマージを待つ PR）なら、NDF が今の先頭の承認を得ていないときだけ、人がマージしたことを残す。
    マージされずに閉じていれば、待ちを繰り返さないように `Failed`。入っていないコミットがあれば、それを挙げて `Failed`。"""
    pr = job.data["pr"]
    pull = job.outside.ended_pull(pr)
    if pull is None:
        return False
    if not pull.merged:
        raise Failed(
            f"PR #{pr} がマージされずに閉じられたので、承認もマージも待たない。"
            f"続けるなら PR を開き直して ndf run {job.number} を実行し、やめるなら Issue を閉じる"
        )
    left = _left_out(job, pull)
    if left:
        raise Failed(f"PR #{pr} はマージ済みだが、作業ブランチの次のコミットが入っていない: {' / '.join(left)}")
    if waited and not destination.merge_approved(job.data, Git(job.tree).rev_parse("HEAD")) and not _entered_by_human(job):
        _leave_line(job)
    return True


def passed_at_approval(job: Job, step: Mapping[str, Any], waited: bool) -> bool:
    """承認の工程 `step` に入ったとき、`_entered_whole` か。マージ済みなら、承認を受けたと見えないよう、工程を省いたと記録する。
    まだ使っていない却下の回答があれば、そちらを先に扱うので偽。"""
    given = job.data.get("answer")
    if given is not None and given["step"] == step["id"] and not given["approved"]:
        return False
    if not _entered_whole(job, waited):
        return False
    job.save(answer=None, reask=None)
    job.skip()
    return True


def passed_at_merge(job: Job) -> bool:
    """マージの工程に入ったとき、`_entered_whole` か。マージ済みなら、作業ブランチを push し直さずに工程を終えられる。
    決まっていない設計の承認があれば、マージ済みでも止まる（`claims.hold_for_design`。#6551）。"""
    note = job.data["approval"].get(on_github.KEY) if "approval" in job.data else None
    waited = destination.merges_by_human(job) or (note is not None and note["pr"] == job.data["pr"])
    if not _entered_whole(job, waited):
        return False
    failure = "Issue の本文を読めないので、設計の承認を確かめずに進む"
    claims.hold_for_design(job, claims.call_or_say(job, failure, lambda: job.outside.issue(job.number)["body"]))
    return True


def closing_note(job: Job) -> str:
    """Issue を閉じる理由の文。"""
    url = pull_url(job.outside.repo, job.data["pr"])
    if _entered_by_human(job):
        return f"人が GitHub で {url} をマージしたので、ndf run が続きを終えた。"
    return f"ndf run が {url} をマージして終えた。"


def _entered_by_human(job: Job) -> bool:
    """今の PR を人が外でマージしたと、もう記録したか。"""
    found: Any = job.data.get(KEY)
    return found is not None and bool(found["pr"] == job.data["pr"])


def _leave_line(job: Job) -> None:
    """人が外でマージしたことを、記録と Issue に 1 行残す。Issue に書けなくても進む。

    マージの前にレビューか回答の承認があったかは確かめていないので、承認の有無は書かない。"""
    pr = job.data["pr"]
    text = f"承認を待つ間に人が GitHub で PR #{pr} をマージした"
    job.save(**{KEY: {"pr": pr, "note": text, "at": flow.now()}})
    job.say(text)
    claims.call_or_say(job, "人が外でマージしたことを Issue に書けない", lambda: job.outside.note_in_issue(job.number, HEADING, text))


def _left_out(job: Job, pull: Pull) -> list[str]:
    """作業場所の先頭のコミットのうち、マージ済みの PR `pull` にもマージ先にも入っていないもの（短い ID と題）。

    squash でマージするとマージ先の履歴に作業のコミットが現れないので、PR の先頭からも辿る。作業ブランチは消えていることがあるので、
    PR の先頭は ID で取る。squash の後のマージ先をマージした先頭のように、マージ先から変えた中身が無ければ、すべて入っている。"""
    git, remote = Git(job.tree), job.data["remote"]
    base = f"{remote}/{job.data['base']}"
    with destination.SHARED:
        git.fetch_branch_or_raise(remote, job.data["base"])
        if git.commit_or_none(pull.head_sha) is None:  # 人が PR へ足したコミットは手元に無い
            git.fetch_commits(remote, [pull.head_sha])
    entered = [f"^{base}", *([f"^{pull.head_sha}"] if git.commit_or_none(pull.head_sha) is not None else [])]
    left = git.run("log", "--format=%h %s", "HEAD", *entered).splitlines()
    if left and not git.changed_files(base, "HEAD"):
        return []
    return left
