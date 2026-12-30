"""`ndf issues` のエントリポイント（#7596）。Issue の承認の検証を、棚卸しのサブコマンド（`domains/backlog/cli`）へ引数で渡す。

`run` が `backlog` を読むので、逆向きの依存を作らないよう、検証の実体はここで渡す。
"""

from __future__ import annotations

from datetime import UTC, datetime

from ndf.adapters.git import Git
from ndf.domains import tickets
from ndf.domains.backlog import cli
from ndf.domains.backlog.approval import Content, Seen
from ndf.domains.run import issue_approval, issue_comments
from ndf.domains.run.issue_approval import State, Verdict
from ndf.domains.run.issue_members import Role
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.run.issues_redmine import RedmineIssues
from ndf.domains.run.trackers import Tracker

TOOL = cli.TOOL


class ApprovalGate:
    """管理先 `issues` の Issue の承認の検証（`backlog.approval.Gate`）。"""

    def __init__(self, issues: Tracker) -> None:
        self.issues = issues

    def look(self, number: int) -> Seen:
        return seen_from(issue_approval.look_at(self.issues, number, datetime.now(UTC)))

    def comments(self, number: int) -> str:
        """渡せるコメントの章。"""
        return issue_comments.read_handed(self.issues, number).section


def seen_from(verdict: Verdict) -> Seen:
    """検証の回答から、棚卸しへ渡すもの。流してよい Issue と、まだ見分けていない書き換えのある本人の Issue だけ、基準の内容を渡す。"""
    now, base = verdict.now, verdict.base
    if now is None:
        return Seen(False, None, None, verdict.why)
    is_mine = verdict.members is not None and verdict.members.role(now.creator) is Role.ME
    is_settled = verdict.state is State.OK
    is_shown = is_settled or (is_mine and verdict.state is State.NEEDS_CHECK)
    content = Content(base.title, base.body) if base is not None and is_shown else None
    return Seen(is_settled, now.titles[0].name, content)


def gate_of_source(source: cli.Source) -> ApprovalGate:
    """`ndf issues` の読み書き先 `source` の検証。"""
    ctx = source.target
    if not isinstance(ctx, tickets.TicketsContext):
        return ApprovalGate(GitHubIssues.of(ctx))
    code = GitHubIssues(lambda: cli.hub(Git(ctx.main).remote_repo()))
    return ApprovalGate(RedmineIssues(ctx, tickets.io_of(ctx), ctx.main, code))


def main(argv: list[str]) -> int:
    return cli.main(argv, gate_of_source)
