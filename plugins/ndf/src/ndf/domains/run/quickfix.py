"""即時修正（#6393）: Issue を起票せずに、会話が直してコミットしたブランチから PR を出し、検査・CI・マージ・片付けまで進める。

    ndf run --fix <ブランチ> --body-file <経緯のファイル> [--title <題>]   # PR を出して流す
    ndf run <PR の番号> [--approve | --reject <理由>]                       # 止まった所から続ける・承認に回答する
    ndf run <PR の番号> --pull                                               # 人か bot が出した開いている PR を流す（#7119）
    ndf run <PR の番号> --to-issue <理由>                                    # 条件を外れたので Issue へ切り替える

記録・ロック・承認の番号は PR の番号にする。GitHub では Issue と PR が 1 つの番号の並びを持つので、Issue の記録と重ならず、
`--status`・`--stop`・`--approve`・マージの順番（`order`）がそのまま使える。PR は Issue の管理先（Redmine など）でなく GitHub で読み書きする
（`Outside.pulls_as_issues`）。工程は `contracts/workflow/run/quickfix.json` が持つ。

経緯（何が起きたか・原因・確かめたこと）は PR の本文に残す。本文に見出しが揃っていなければ、PR を出さずに断る。
再発を防ぐテストを差分に含めるか、本文に再現手順の見出しを書く。PR の本文の先頭には、後から探せるマーカー（`MARK`）を置く。

`--pull` は、人か bot が出した開いている PR を同じ工程で流す（`take_pull`）。計画（`ndf supervisor`）が、流すと決めた PR に使う。
作者のブランチには、検査・CI の失敗と衝突を直すコミットだけを足し、題・本文・ラベル・担当者は変えない。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import Git
from ndf.adapters.github_pulls import Pull, pull_url
from ndf.core import places, pull_setting
from ndf.domains.run import claims, destination, flow, prior, pull_marks, record, report, steps
from ndf.domains.run.flow import Action, Job
from ndf.domains.run.outside import Outside
from ndf.domains.run.trackers import Tracker

# 即時修正の記録の項目（直しのブランチ・作業場所を自分で作ったか・切り替えた Issue）。あれば即時修正の記録
KEY = record.QUICK_FIX
# 工程の定義の名前（`contracts/workflow/run/quickfix.json`）
MODE = "quickfix"
# PR の本文の先頭に置くマーカー。`"ndf run --fix" in:body` で即時修正の PR を探せる
MARK = "即時修正（Issue を起票せずに `ndf run --fix` で出した PR）"
# PR の本文に必ず置く経緯の見出し
STORY = ("何が起きたか", "原因", "確かめたこと")
# 再発を防ぐテストを書けないときに置く見出し
REPRO = "再現手順"
# テストのファイルのパス（言語を問わない名前の慣習: tests/・__tests__/・spec/、test_*・*_test.*・*.test.*・*.spec.*・*Test.*）
_TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|specs?)/|(^|/)test_[^/]*$|[_.\-](test|spec)\.[^/]+$|[a-z0-9]Test\.[^/]+$")
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)


class Refused(ValueError):
    """即時修正として始められない・切り替えられない。理由を利用者へ返す。"""


def is_fix(data: Mapping[str, Any]) -> bool:
    """記録が即時修正のものか。"""
    return KEY in data


def is_test_path(path: str) -> bool:
    return _TEST_PATH.search(path) is not None


def story_problems(body: str, files: Sequence[str]) -> list[str]:
    """PR の本文 `body` と変えたファイル `files` が、即時修正の経緯の決まりに足りない所。足りていれば空。"""
    headings = {h.strip() for h in _HEADING.findall(body)}
    problems = [f"本文に見出し「{name}」が無い" for name in STORY if name not in headings]
    if REPRO not in headings and not any(is_test_path(f) for f in files):
        problems.append(f"再発を防ぐテストが差分に無く、本文に見出し「{REPRO}」も無い")
    return problems


def open_pull(main: Path, outside: Outside, branch: str, story: str, title: Optional[str]) -> int:
    """直しのブランチ `branch` を push して PR を出し、即時修正の記録を作って PR の番号を返す。
    同じブランチの開いた PR があれば作らずにその番号を返し、記録があれば書き換えない（何度実行しても同じ結果）。"""
    git = Git(main)
    remote = git.remote()
    with destination.SHARED:
        base = destination.main_base(main, git, remote)
        git.fetch_branch_or_raise(remote, base)
    if git.commit_or_none(branch) is None:
        raise Refused(f"ブランチ {branch} が無い。直しをコミットしたブランチを渡す")
    files = git.changed_files(f"{remote}/{base}", branch)
    if not files:
        raise Refused(f"ブランチ {branch} は {remote}/{base} から何も変えていない（コミットしたかを確かめる）")
    problems = story_problems(story, files)
    if problems:
        raise Refused(f"PR の本文が即時修正の決まりに足りない: {' / '.join(problems)}")
    subject = title or git.run("log", "-1", "--format=%s", branch).strip()
    git.run("push", remote, branch)
    assignees = pull_setting.assignees(lambda: destination.project_at(main, f"{remote}/{base}"))
    number = outside.create_pr(branch, base, subject, f"{MARK}\n\n{story}", assignees)
    job = Job.open(number, places.prepare("ndf-run", main), main, outside)
    if not is_fix(job.data):
        reason = "即時修正（ndf run --fix）。原因が分かり、コントラクトと方針を変えず、revert 1 回で戻せる直し"
        fields = dict(remote=remote, base=base, branch=branch, pr=number, title=subject, commit=subject, summary=story)
        job.save(**{KEY: {"branch": branch}}, mode=MODE, mode_reason=reason, **fields)
        flow.keep(job)
    pull_marks.put_on(outside.pull_reader, number, lambda: destination.project(job), pull_marks.FIX, job.say)
    job.say(f"即時修正の PR {pull_url(outside.repo, number)} を出した")
    return number


def pull_refusal(pull: Pull) -> Optional[str]:
    """人か bot が出した PR を流せない理由。流せるなら None。フォークの PR は、直しを作者のブランチへ push できないので流せない。"""
    if pull.state != "open":
        return f"PR #{pull.number} は開いていない"
    return f"PR #{pull.number} はフォークから出ているので、直しを push できない" if pull.cross_repository else None


def take_pull(main: Path, outside: Outside, number: int) -> None:
    """人か bot が出した開いている PR `number` の記録を作る（#7119）。記録があれば何もしない（何度実行しても同じ結果）。"""
    job = Job.open(number, places.prepare("ndf-run", main), main, outside)
    if is_fix(job.data):
        return
    if "status" in job.data:
        raise Refused(f"{job.name} は Issue として流した記録がある")
    pull = outside.pull_reader().pull(number)
    refused = pull_refusal(pull)
    if refused is not None:
        raise Refused(refused)
    fields = dict(remote=Git(main).remote(), base=pull.base_ref, branch=pull.head_ref, pr=number)
    fields.update(title=pull.title, commit=pull.title, summary=pull.body)
    reason = "人か bot が出した PR（ndf run --pull）。PR の中身はそのまま、検査・CI・承認・マージの決まりを通す"
    job.save(**{KEY: {"branch": pull.head_ref}, prior.AUTHORS_PULL: True}, mode=MODE, mode_reason=reason, **fields)
    flow.keep(job)
    job.say(f"PR {pull_url(outside.repo, number)} を流す")


def to_issue(job: Job, issues: Tracker, reason: str) -> int:
    """即時修正の条件を外れた PR を Issue へ切り替え、Issue の番号を返す。

    PR の経緯を本文に写して起票し、直しのコミットを Issue の作業ブランチ（`run/<番号>`）へ push する（`ndf run <番号>` はそこから続ける。
    `prior.start_point`）。PR には切り替え先を書いて閉じ、ロックを外して記録を終える。もう切り替えた PR なら、何もせずに同じ番号を返す。"""
    data = job.data
    if not is_fix(data):
        raise Refused(f"{job.name} は即時修正の PR の記録でない")
    if data.get("status") == flow.CLOSED and "issue" in data[KEY]:
        return int(data[KEY]["issue"])
    if data.get("status") == flow.DONE:
        raise Refused(f"#{job.number} はもうマージした。続きは新しい Issue にする")
    if report.busy_elsewhere(data):
        raise Refused(
            f"#{job.number} は別のプロセス（pid {data['pid']}）が流している。`ndf run --stop {job.number}` で止めてから切り替える"
        )
    fix = dict(data[KEY])
    if "issue" not in fix:  # 起票の後に落ちても、もう一度実行して二重に起票しない
        title, authored = job.outside.pull_reader().issue_text(job.number)
        url = issues.file(title, _handed_story(authored.body, pull_url(job.outside.repo, job.number), reason), flow.now())
        fix.update(issue=int(url.rstrip("/").rsplit("/", 1)[-1]), issue_url=url)
        job.save(**{KEY: fix})
        flow.keep(job)
    number = fix["issue"]
    Git(job.main).run("push", data["remote"], f"refs/heads/{prior.local_branch(job)}:refs/heads/run/{number}")
    job.outside.append_to_issue(job.number, f"## Issue に切り替えた\n\n{fix['issue_url']} で続ける。理由: {reason}")
    job.outside.close_issue(job.number)
    claims.let_go(job, job.main, job.outside)
    flow.hand_over(job, f"Issue {fix['issue_url']} に切り替えた（`ndf run {number}` で続ける）: {reason}")
    return int(number)


def _handed_story(story: str, pull: str, reason: str) -> str:
    """切り替えた Issue の本文: PR の経緯（マーカーを除く）と、切り替えた理由・引き継いだもの。"""
    kept = story.replace(MARK, "", 1).strip()
    return (
        f"{kept}\n\n## 即時修正から切り替えた\n\n"
        f"- 元の PR: {pull}（閉じた）\n- 理由: {reason}\n"
        "- 直しのコミットは、この Issue の作業ブランチ（`run/<この Issue の番号>`）へ引き継いだ。`ndf run` はそこから続ける\n"
    )


def adopt(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """直しのブランチを開いた作業場所を使う。どこにも開いていなければ、保存先 `worktrees` の下に作る。

    保存先の下の作業場所なら、片付けの工程が消す（記録の `quick_fix` の `own_tree`）。会話が別の所で開いた作業場所は残す。"""
    steps.refuse_missing_tools(job)
    git, branch = Git(job.main), prior.local_branch(job)
    own = places.resolve("worktrees", job.main) / branch
    with destination.SHARED:
        git.fetch_branch_or_raise(job.data["remote"], job.data["base"])
        opened = next((w.path for w in git.worktrees() if w.branch == branch and not w.prunable), None)
        if opened is None:
            git.run("worktree", "prune")
            if prior.is_authors_pull(job.data):  # 作者のブランチの今の先頭から、手元のブランチを作る（#7119）
                git.fetch_branch_or_raise(job.data["remote"], job.data["branch"])
                tip = git.rev_parse(f"{job.data['remote']}/{job.data['branch']}")
                job.save(**{prior.AUTHOR_TIP: tip})
                git.run("worktree", "add", "-B", branch, str(own), tip)
            else:
                git.run("worktree", "add", str(own), branch)
    tree = opened or own
    job.save(worktree=str(tree), **{KEY: {**job.data[KEY], "own_tree": Path(tree) == own}})
    steps.ready_deps(job, opened is None)


def push(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """直す工程が変えたファイルをコミットして push する。PR の本文は書き換えない（経緯は会話が書いた本文に残す）。"""
    git = Git(job.tree)
    steps.commit_pending(job, git, lambda: job.data["commit"])
    while not prior.push(job, git):  # リモートの続きをマージした。合わせた結果は PR の CI が確かめる
        pass


def tidy(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """マージの後に片付ける。閉じる Issue は無い（PR はマージで閉じる）。"""
    steps.clean_up(job, bool(job.data[KEY].get("own_tree")))


ACTIONS: dict[str, Action] = {**steps.ACTIONS, **{f.__name__: destination.on_current_base(f) for f in (adopt, push, tidy)}}


def actions_of(job: Job) -> Mapping[str, Action]:
    """記録の工程の実装の表。即時修正の記録なら、即時修正の工程も含む表。"""
    return ACTIONS if is_fix(job.data) else steps.ACTIONS
