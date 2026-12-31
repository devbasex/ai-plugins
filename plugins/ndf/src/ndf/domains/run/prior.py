"""リモートに残った同じ Issue の作業ブランチ（`branches`）を、使うか置き換えるかを決める（#6131）。

作業場所を作るときは、マージ先に無いコミットがあればそこから続ける（`start_point`）。ロックを取り直したかどうかによらない。前の実行の記録は、別のマシンにあるか、失われていることがあるため。
push がリモートのコミットで拒まれたら（`push`）、今の作業と続きの関係（マージ先に無いコミットを共有する）ならマージし、別々に作った作業なら、
前のコミットの ID を Issue に残してから置き換える。別々の実装をマージすると、同じ機能が二重に入るためである。
人か bot が出した PR では置き換えない。最後に見た作者の先頭の子孫なら続きとしてマージし、子孫でなければ作者の先頭に合わせる（`_push_to_author`。#7538）。
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ndf.adapters.git import Git, GitError
from ndf.adapters.github import Pull
from ndf.domains.run import destination, flow, keeping
from ndf.domains.run.outside import Conflict

# 記録の項目: 人か bot が出した PR を流しているか（#7119）。真なら、記録の `branch` は作者のブランチで、手元のブランチとは名前が違う
AUTHORS_PULL = "authors_pull"
# 記録の項目: 最後に見た作者のブランチの先頭（自分が push した先頭を含む）。作者が書き直したかを、今の先頭がこの子孫かで見分ける（#7538）
AUTHOR_TIP = "author_tip"


def is_authors_pull(data: Mapping[str, Any]) -> bool:
    """人か bot が出した PR の記録か。作者のブランチは強制 push で書き換えず、PR の本文も書き換えない。"""
    return AUTHORS_PULL in data


def local_branch(job: flow.Job) -> str:
    """作業場所が開いている手元のブランチ。作者の PR では `run/<PR の番号>` にし、同じ名前の手元のブランチと、それを開いた作業場所に触れない。"""
    return f"run/{job.number}" if is_authors_pull(job.data) else str(job.data["branch"])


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


def advance_kept(job: flow.Job, git: Git, branch: str, tree: Path) -> None:
    """残っていた作業場所 `tree` の先頭がマージ済みなら、新しく作るときと同じ起点（`start_point`）へ進める。未コミットの変更は保つ。

    前の PR がマージされた後も、Issue が開いている間は作業場所を片付けないので、古い先頭から続けないようにする（#7857）。
    未コミットの変更が起点と重なるなら git が断るので、先頭も変更もそのまま残す。"""
    work = Git(tree)
    head = work.rev_parse("HEAD")
    if not (git.is_ancestor(head, f"{job.data['remote']}/{job.data['base']}") or _merged_at(job, branch, head)):
        return
    moved = work.attempt("reset", "--keep", start_point(job, git, branch))
    if moved.returncode != 0:
        job.say(f"作業場所 {tree} に起点と重なる未コミットの変更があるので、前の先頭のまま続ける: {moved.stderr.strip()}")


def _merged_at(job: flow.Job, branch: str, tip: str) -> bool:
    """`tip` が PR でマージ済みか（squash でマージすると、マージ先の履歴には現れない）。"""
    pull = job.outside.merged_pull(branch)
    return pull is not None and pull.head_sha == tip


def fetch_merged(job: flow.Job, git: Git, pull: Pull) -> list[str]:
    """マージ先と、マージ済みの PR `pull` の先頭を取得し、手元で読める参照を返す（始めはマージ先）。

    squash でマージするとマージ先の履歴に作業のコミットが現れないので、PR の先頭も取る。作業ブランチは消えていることがあるので、ID で取る。"""
    remote = job.data["remote"]
    with destination.SHARED:
        git.fetch_branch_or_raise(remote, job.data["base"])
        if git.commit_or_none(pull.head_sha) is None:  # 人が PR へ足したコミットは手元に無い
            git.fetch_commits(remote, [pull.head_sha])
    return [f"{remote}/{job.data['base']}", *([pull.head_sha] if git.commit_or_none(pull.head_sha) is not None else [])]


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
    if is_authors_pull(job.data):
        return _push_to_author(job, git)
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
    keeping.keep_lock(job)
    if _shares_work(job, git, tip):
        _merge_continuation(job, git, tip)
        return False
    _overwrite_prior(job, git, tip)
    return True


def _push_to_author(job: flow.Job, git: Git) -> bool:
    """作者のブランチへ push したか。作者の先頭が作業場所に入っていなければ、push せずに合わせて偽を返す（`push` と同じ）。

    作者が取り消しただけのブランチには古い先頭からの push が早送りとして通るので、拒まれるのを待たず、push の前に見る（#7538）。"""
    remote, branch, seen = job.data["remote"], job.data["branch"], job.data.get(AUTHOR_TIP)
    tip = git.remote_head(remote, branch)
    if tip is not None:
        if tip != seen:
            with destination.SHARED:
                git.fetch_branch_or_raise(remote, branch)
        if seen is None or not git.is_ancestor(seen, tip):
            keeping.keep_lock(job)
            _follow_author(job, git, tip)
            job.save(**{AUTHOR_TIP: tip})  # 合わせた後に残す。先に残して落ちると、次の実行が古い先頭へマージして戻す
            return False
        if not git.is_ancestor(tip, "HEAD"):
            keeping.keep_lock(job)
            job.save(**{AUTHOR_TIP: tip})  # マージの前に残す。衝突を解く間に作者が取り消しても見分ける
            _merge_continuation(job, git, tip)
            return False
    # 早送りの push だけがここに来る。lease は、読んだ後に作者が取り消したブランチへ早送りで戻さないためで、置き換えには使わない
    lease = f"--force-with-lease=refs/heads/{branch}:{'' if tip is None else tip}"
    try:
        git.run("push", lease, remote, f"{local_branch(job)}:refs/heads/{branch}")
    except GitError:
        if git.remote_head(remote, branch) == tip:  # 拒まれたのは、作者の push のためではない
            raise
        return False
    job.save(**{AUTHOR_TIP: git.rev_parse("HEAD")})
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
    if is_authors_pull(job.data):
        job.save(**{AUTHOR_TIP: tip})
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


def _follow_author(job: flow.Job, git: Git, tip: str) -> None:
    """作者が書き直した（コミットの取り消し・修正・rebase など）ブランチの先頭 `tip` に、作業場所を合わせる。作者の作業を置き換えず、手元で足した直しを捨てる（#7119）。"""
    flow.drop_kept(job)  # 作者が書き直した中身は、承認した中身と違いうる
    job.say(f"作者が {job.data['branch']} を書き直したので、手元の {git.rev_parse('HEAD')[:12]} を捨てて {tip[:12]} から続ける")
    git.run("reset", "--hard", tip)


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
