"""リモートに残った同じ Issue の作業ブランチ（`run/<番号>`）を、使うか置き換えるかを決める（#6131）。

作業場所を作るときは、マージ先に無いコミットがあればそこから続ける（`start_point`）。ロックを取り直したかどうかによらない。前の実行の記録は、別のマシンにあるか、失われていることがあるため。
push がリモートのコミットで拒まれたら（`push`）、今の作業と続きの関係（マージ先に無いコミットを共有する）ならマージし、別々に作った作業なら、
前のコミットの ID を Issue に残してから置き換える。別々の実装をマージすると、同じ機能が二重に入るためである。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf.adapters.git import Git, GitError
from ndf.domains.run import destination, flow
from ndf.domains.run.outside import Conflict


def start_point(job: flow.Job, git: Git, branch: str) -> str:
    """作業ブランチ `branch` の起点。リモートにマージ先へ入っていない作業があればその先頭（記録の `prior` にも残す）、無ければマージ先。"""
    remote, base = job.data["remote"], f"{job.data['remote']}/{job.data['base']}"
    tip = git.remote_head(remote, branch)
    if tip is None:
        return base
    git.fetch_branch_or_raise(remote, branch)
    if git.is_ancestor(tip, base) or _merged_at(job, branch, tip):
        return base
    job.save(prior=tip)
    job.say(f"リモートの {branch} に前の作業（{tip}）があるので、そこから続ける")
    return tip


def _merged_at(job: flow.Job, branch: str, tip: str) -> bool:
    """`tip` が PR でマージ済みか（squash でマージすると、マージ先の履歴には現れない）。"""
    pull = job.outside.merged_pull(branch)
    return pull is not None and pull.head_sha == tip


def prompt_note(data: Mapping[str, Any]) -> str:
    """前の作業から続けるときに AI の指示の後ろへ足す文。続けていなければ空。"""
    if not data.get("prior"):
        return ""
    return (
        f"\n\n## 前の実行の作業（ndf run）\n\nこの作業ブランチには、前の実行が push した作業（コミット {data['prior']} まで）が入っている。"
        f"`git log` と `git diff {data['remote']}/{data['base']}...HEAD` で読み、できている所は作り直さず、残りだけを作る。\n"
    )


def push(job: flow.Job, git: Git) -> bool:
    """作業ブランチを push したか。リモートの続きのコミットを作業場所へマージしたときは、push せずに偽を返す（確かめてからもう一度呼ぶ）。

    マージが衝突したら、マーカーを残して `Conflict`。ロックを別のマシンに取り直されていれば、相手の作業に触らずに止まる。"""
    remote, branch = job.data["remote"], job.data["branch"]
    try:
        git.run("push", remote, branch)
        return True
    except GitError:
        tip = git.remote_head(remote, branch)
        if tip is None:
            raise
        with destination.SHARED:
            git.fetch_branch_or_raise(remote, branch)
        if git.is_ancestor(tip, "HEAD"):  # 拒まれたのは、リモートのコミットのためではない
            raise
    flow.keep_lock(job)
    if _shares_work(job, git, tip):
        _merge_continuation(job, git, tip)
        return False
    _overwrite_prior(job, git, tip)
    return True


def catch_up(job: flow.Job, git: Git) -> bool:
    """作業場所の先頭がリモートの作業ブランチの祖先なら、その先頭へ早送りする。早送りしたか（#7011）。

    手元とリモートが分かれていれば何もしない（マージの工程の push（`push`）が合わせる）。"""
    remote, branch = job.data["remote"], job.data["branch"]
    tip = git.remote_head(remote, branch)
    if tip is None or tip == git.rev_parse("HEAD"):
        return False
    with destination.SHARED:
        git.fetch_branch_or_raise(remote, branch)
    if not git.is_ancestor("HEAD", tip):
        return False
    flow.drop_kept(job)  # 早送りで入るコミットは、承認した中身にも AI の直しにも入っていない
    git.run("merge", "--ff-only", tip)
    job.say(f"作業場所の先頭がリモートの {branch}（{tip[:12]}）より古いので、早送りした")
    return True


def _shares_work(job: flow.Job, git: Git, tip: str) -> bool:
    """`tip` と今の作業が、マージ先に無いコミットを共有するか（どちらも同じ作業の続きか）。"""
    mine = ("rev-list", "--count", "HEAD", f"^{job.data['remote']}/{job.data['base']}")
    return git.run(*mine) != git.run(*mine, f"^{tip}")


def _merge_continuation(job: flow.Job, git: Git, tip: str) -> None:
    branch = job.data["branch"]
    job.say(f"リモートの {branch} に続きのコミット（{tip}）があるので、作業場所へマージする")
    flow.drop_kept(job)  # 人が足したコミットは、承認した中身にも AI の直しにも入っていない
    merged = git.attempt("merge", "-m", f"リモートの {branch} をマージする", tip)
    if merged.returncode != 0:
        files = git.run("status", "--short")
        raise Conflict(
            f"リモートの {branch} と衝突した",
            f"リモートの {branch}（{tip}）をマージすると衝突した。マーカーが作業場所に残っている\n{files}\n{merged.stdout}",
        )


def _overwrite_prior(job: flow.Job, git: Git, tip: str) -> None:
    """リモートの先頭が `tip` のままのときだけ、今の作業で置き換える。前のコミットの ID は、失わないように置き換える前に Issue へ書く。"""
    remote, branch = job.data["remote"], job.data["branch"]
    if job.data.get("replaced_tip") != tip:  # 書いた後の push の失敗をやり直すときは、重ねて書かない
        job.outside.append_to_issue(job.number, replaced_text(job.outside.repo, branch, tip, git.rev_parse("HEAD")))
        job.save(replaced_tip=tip)
    git.run("push", f"--force-with-lease=refs/heads/{branch}:{tip}", remote, branch)
    job.say(f"リモートの {branch} にあった別の作業（{tip}）を置き換えた")


def replaced_text(repo: str, branch: str, old: str, new: str) -> str:
    """置き換えたことを Issue の本文に書くセクション。"""
    return (
        f"## ndf run が前の作業ブランチを置き換えた\n\n"
        f"- ブランチ: `{branch}`\n"
        f"- 前のコミット: {old}（https://github.com/{repo}/commit/{old}）\n"
        f"- 置き換えたコミット: {new}\n"
        f"- 理由: 前のコミットは今の実行と別々に作った作業で、マージすると同じ変更が二重に入るため\n"
    )
