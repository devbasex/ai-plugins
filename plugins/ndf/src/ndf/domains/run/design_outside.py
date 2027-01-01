"""設計だけを作る回が止まっている間に、その設計の PR が `ndf run` の外でマージされた Issue の続き（#7871）。

止まった工程から続けると、もう承認された設計と違う 2 つ目の設計の PR を出すので、記録を始めからに戻す。設計の承認を待つか、実装するか、
「変更要求」に沿って設計を直すかは、新しい実行と同じに本文から決まる。
作業場所に残った変更のうちマージ済みの PR に無いものは、手元のブランチに残し、その場所を Issue と標準エラーに書く。
"""

from __future__ import annotations

from collections.abc import Sequence

from ndf.adapters import git_index
from ndf.adapters.git import Git
from ndf.adapters.github import Pull
from ndf.adapters.github_pulls import pull_url
from ndf.domains.run import approved_design, criteria_marks, design_ahead, flow, lock, prior

# 残した場所を書く Issue の本文の章。`## ndf run` で始め、人の書き換えと見分ける（`leftover.NDF_HEADINGS`）
HEADING = "## ndf run が残した、マージ済みの設計に無い変更"


def clear_if_merged(job: flow.Job, pull: Pull, unmet: Sequence[str]) -> bool:
    """設計だけを作る回の途中で、作業ブランチの設計の PR `pull` が外でマージされていれば、作業場所に残った変更をよける。
    真なら、呼び手は記録を始めからに戻す。`unmet` は `pull` の本文に残る条件。"""
    if not design_ahead.is_drawing(job.data) or _known(job, pull):
        return False
    if not is_design(job, pull, unmet):
        return False
    _clear_tree(job, pull)
    job.say(f"設計だけを作る回が止まっている間に設計の PR #{pull.number} が外でマージされたので、止まった工程から続けずに始めから流す")
    return True


def is_design(job: flow.Job, pull: Pull, unmet: Sequence[str]) -> bool:
    """マージ済みの `pull` が、この Issue の設計の PR か。`unmet` は `pull` の本文に残る条件。"""
    body = str(job.outside.issue(job.number)["body"])
    approved = approved_design.approved_of(body)
    return criteria_marks.asks_design_of(body, unmet, pull.number) or (approved is not None and _is_pull(approved.pull, pull))


def _known(job: flow.Job, pull: Pull) -> bool:
    """マージ済みの `pull` を、この回がもう織り込んでいるか: 前の PR の続きとして始めた・その設計を直している・自分でマージを進めている。"""
    before, design = job.data.get("before"), job.data.get(design_ahead.REDESIGNING)
    if (before and before["pr"] == pull.number) or (design and _is_pull(design, pull)):
        return True
    if job.data.get("pr") != pull.number:
        return False
    steps = [s["id"] for s in flow.load(job.data["mode"])["steps"]]
    # マージの承認の工程からは、自分の PR が外でマージされたことに工程が気づき、片付けまで進める（`merged_outside`）
    return steps.index(job.data["step"]) >= steps.index("approve_merge")


def _is_pull(design: str, pull: Pull) -> bool:
    return criteria_marks.pull_number(design) == str(pull.number)


def _clear_tree(job: flow.Job, pull: Pull) -> None:
    """作業場所をマージ先の先頭に戻す。コミットの有無によらず、`pull` にもマージ先にも無い変更があれば、先に手元のブランチへ残して知らせる。

    Issue に書けなければ失敗を上げ、作業場所の変更はそのままにする。"""
    if not job.data.get("worktree") or not job.tree.exists():
        return
    git = Git(job.tree)
    base, *heads = prior.fetch_merged(job, git, pull)
    git.run("add", "-A")
    tree = git.run("write-tree").strip()
    kept = git_index.commit_tree(git, tree, "HEAD", message=f"#{job.number}: 設計の PR #{pull.number} に無い変更")
    left = _paths_left(git, kept, [base, *heads])
    if left:
        branch = f"kept/run-{job.number}-{tree[:12]}"
        git.run("branch", "-f", branch, kept)
        job.outside.append_to_issue(job.number, _left_section(job, pull, branch, left))
        job.say(f"作業場所に残っていた、設計の PR #{pull.number} に無い変更を、手元のブランチ {branch} に残した: {'・'.join(left)}")
    git.run("reset", "-q", "--hard", base)


def _paths_left(git: Git, kept: str, entered: Sequence[str]) -> list[str]:
    """コミット `kept` で変えたファイルのうち、中身が `entered`（マージ先と PR の先頭）のどれとも違うもの。"""

    def contents(ref: str) -> list[bytes | None]:
        return git.blobs(*(f"{ref}:{path}" for path in paths))

    paths = git.changed_files(entered[0], kept)
    rows = zip(paths, contents(kept), *map(contents, entered)) if paths else ()
    return [path for path, mine, *merged in rows if mine not in merged]


def _left_section(job: flow.Job, pull: Pull, branch: str, left: Sequence[str]) -> str:
    files = "\n".join(f"  - `{path}`" for path in left)
    return (
        f"{HEADING}\n\n"
        f"設計だけを作る回が止まっている間に {pull_url(job.outside.repo, pull.number)} が外でマージされたので、始めから流し直した。"
        "作業場所に残っていた次の変更は、マージ済みの設計に入っていない。使うかは人が決める。\n\n"
        f"- 残した場所: マシン {lock.machine()} のリポジトリの手元のブランチ `{branch}`\n"
        f"- 見る方法: `git diff {pull.head_sha[:12]} {branch}`\n"
        f"- 変わったファイル:\n{files}\n"
    )
