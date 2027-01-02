"""cross 系の作業場所と、git・GitHub の操作（#6129）。

作業場所は毎回、新しい worktree をリモートのブランチの HEAD から作り、終われば消す。状態を持ち越さないので、再開の仕組みを持たない。
止まったら同じコマンドをもう一度実行すれば、その時点のリモートの HEAD から始め直す（v11 の再開の例外処理が肥大化の主因だった）。
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters import github, github_create, publish
from ndf.adapters.git import Git
from ndf.adapters.git_parse import GitError
from ndf.contracts import limits, result
from ndf.core import places, pull_setting, settings
from ndf.core.converge import participants
from ndf.domains.run import check_suites, destination
from ndf.domains.run.ai import Failed, Launch, call_ai
from ndf.domains.run.docs import changed_files
from ndf.domains.run.flow import definition_file
from ndf.domains.run.outside import Outside
from ndf.domains.run.spend import Spend
from ndf.domains.worktree import deps
from ndf.testing import means

log = logging.getLogger(__name__)

# 手元の検査 1 本の上限
CHECK_LIMIT = "test-run.test"
# 直す AI に許す Tool（`ndf run` の標準の工程と同じ値を、その定義から読む）
WRITE_TOOLS: str = contracts.load_json(definition_file("standard.json"))["tools"]
# 直す AI 1 回の上限と、手元の検査が落ちたときに直させる回数
FIX_LIMIT = "monitor.phase.fix"
FIX_ATTEMPTS = "cross-review.check-fix-attempts"
FIX_PROMPT = "workflow/cross/fix.md"
FIX_SCHEMA = "workflow/cross/fix.schema.json"
# AI へ渡す検査の出力の末尾の文字数
LOG_TAIL = 12000


class Stop(Exception):
    """止まった。`kind` は停止理由の種類（`contracts/causes/`）、`detail` は理由。"""

    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind, self.detail = kind, detail


class Pull(NamedTuple):
    number: int
    head: str
    base: str
    title: str


def remote_hub(main: Path) -> github.GitHub:
    """`main` のリモートのリポジトリを読み書きする口。"""
    return github.GitHub(Git(main).remote_repo(), github.client())


def pull(main: Path, number: int) -> Pull:
    """開いている PR `number`。フォークからの PR は head へ push できないので断る。"""
    found = remote_hub(main).pull(number)
    if found.state != "open":
        raise Stop("precondition", f"PR #{number} は開いていない（{found.state}）")
    if found.cross_repository:
        raise Stop("precondition", f"PR #{number} はフォークからの PR で、直しを head へ push できない")
    return Pull(found.number, found.head_ref, found.base_ref, found.title)


@contextmanager
def worktree(main: Path, name: str, start_branch: str) -> Iterator[Path]:
    """リモートのブランチ `start_branch` の HEAD から、切り離した HEAD の worktree を作り、抜けるときに消す。依存も用意する。"""
    git = Git(main)
    remote = git.remote()
    git.fetch_branch_or_raise(remote, start_branch)
    tree = places.prepare("cross-work", main) / name
    git.attempt("worktree", "remove", "--force", str(tree))  # 前の実行が途中で落ちて残したもの
    git.run("worktree", "add", "--detach", str(tree), f"{remote}/{start_branch}")
    try:
        done = deps.prepare(tree, if_unprepared=True)
        if done.failed:
            raise Stop("precondition", f"依存の用意に失敗した（{done.failed}）: {' / '.join(done.tail)}")
        yield tree
    finally:
        git.attempt("worktree", "remove", "--force", str(tree))


def logs(main: Path, name: str) -> Path:
    """作業 `name` の記録（差分・相手役の出力）を置くフォルダ。前の実行の分を消して作り直す。止まった後の調べに使えるよう、終わっても消さない。"""
    folder = places.prepare("cross-work", main) / f"{name}-logs"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    return folder


def checks(tree: Path, since: str) -> Optional[str]:
    """コミット `since` から直した所に関係する手元の検査を、`ndf run` の検査の工程と同じ選び方で流す。通れば None、落ちれば落ちたコマンドと出力の末尾。

    push の前に手元で通し、CI の失敗で止まる回数を減らす（v11 で 38 回止まった）。"""
    git = Git(tree)
    git.run("add", "-A")  # 新しいファイルも検査の対象にする
    runner = Outside(tree, "", WRITE_TOOLS)
    seconds = limits.seconds(CHECK_LIMIT)
    suites = means.local_checks(destination.config_in(tree))
    ran = check_suites.run_suites(tree, suites, changed_files(git, since), lambda c: runner.command(c, tree, seconds), log.info)
    return "\n\n".join(ran.logs) if ran.logs else None


def fix(tree: Path, why: str, items: str) -> tuple[dict[str, Any], Spend]:
    """Claude Code に作業場所を直させ、回答と使用量を返す。`why` は直す理由、`items` は直すものの一覧の文。"""
    prompt = contracts.load_text(FIX_PROMPT).format(worktree=tree, why=why, checks=check_suites.commands_guide(tree), items=items)
    answer, spent, _ = call_ai(prompt, tree, limits.seconds(FIX_LIMIT), FIX_SCHEMA, Launch(None, WRITE_TOOLS))
    return answer, spent


def checked(tree: Path, since: str) -> Spend:
    """コミット `since` から直した所に関係する手元の検査を通す。落ちれば決まった回数まで Claude Code に直させ、直し切れなければ `Stop`（test_failed）。直しの使用量を返す。"""
    spent = Spend()
    for attempt in range(int(limits.value(FIX_ATTEMPTS, "count")) + 1):
        fallen = checks(tree, since)
        if fallen is None:
            return spent
        if attempt == int(limits.value(FIX_ATTEMPTS, "count")):
            raise Stop("test_failed", f"手元の検査が直らない:\n{fallen[-LOG_TAIL // 4 :]}")
        _, used = fix(tree, "手元の検査が落ちた。push の前に通す", f"## 検査の出力\n\n```\n{fallen[-LOG_TAIL:]}\n```")
        spent += used
    return spent


def commit_all(tree: Path, message: str, since: str) -> bool:
    """残った変更をすべてコミットし、コミット `since` から HEAD が進んだかを返す（AI が自分でコミットした分も数える）。"""
    git = Git(tree)
    git.run("add", "-A")
    if git.run("status", "--porcelain").strip():
        git.run("commit", "-m", message)
    return git.run("rev-parse", "HEAD").strip() != since


def push(tree: Path, branch: str) -> None:
    """HEAD をリモートのブランチ `branch` へ push する（強制しない）。先に進んでいれば 1 回だけマージして push し直す。"""
    git = Git(tree)
    remote, target = git.remote(), f"HEAD:refs/heads/{branch}"
    if git.attempt("push", remote, target).returncode == 0:
        return
    git.fetch_branch_or_raise(remote, branch)
    if git.attempt("merge", "--no-edit", f"{remote}/{branch}").returncode != 0:
        git.attempt("merge", "--abort")
        raise Stop("precondition", f"{branch} がほかで進み、合わせると衝突する。もう一度実行すると新しい HEAD から始める")
    pushed = git.attempt("push", remote, target)
    if pushed.returncode != 0:
        raise Stop("push_rejected", f"{branch} へ push できない: {pushed.stderr.strip()[-500:]}")


def comment(main: Path, number: int, body: str) -> None:
    """PR `number` へコメントを 1 件書く。公開のリポジトリでは秘密と私的な参照を伏せてから書く。"""
    publish.Publisher(remote_hub(main)).comment(number, body)


def create_pr(main: Path, branch: str, base: str, title: str, body: str) -> int:
    """`branch` から `base` への PR を作り、番号を返す。本文はコメントと同じ検査を通す。"""
    writer = publish.Publisher(remote_hub(main))
    (safe_title, safe_body), _ = writer.guarded(title, body)
    assignees = pull_setting.assignees(lambda: destination.project_at(main, f"{Git(main).remote()}/{base}"))
    made = github_create.create_pull(writer.hub, branch, base, safe_title, safe_body, assignees)
    return int(made["number"])


def emit(tool: str, body: Callable[[], dict[str, Any]]) -> int:
    """`body` を流して結果 JSON を出す。止まったら、停止理由の種類にして出す。"""
    try:
        return result.emit(body())
    except Stop as exc:
        return result.emit(result.stopped(tool, exc.kind, exc.detail))
    except Failed as exc:
        kind = "usage_limit" if exc.note else "transient" if exc.transient else "unknown"
        return result.emit(result.stopped(tool, kind, exc.reason))
    except (participants.UnknownParticipant, settings.SettingsError) as exc:
        return result.emit(result.stopped(tool, "invalid", str(exc)))
    except participants.FixerNotAllowed as exc:
        return result.emit(result.stopped(tool, "precondition", str(exc)))
    except github.GitHubError as exc:
        return result.emit(result.stopped(tool, "github", f"GitHub の操作が落ちた: {exc}"))
    except GitError as exc:
        return result.emit(result.stopped(tool, "precondition", f"git が落ちた: {exc}"))


def main_dir() -> Path:
    """今のディレクトリのリポジトリのメインディレクトリ。"""
    return Git(Path.cwd()).main_and_remote()[0]


def listed(rows: Sequence[str]) -> str:
    return "\n".join(f"- {r}" for r in rows) or "- 無し"
