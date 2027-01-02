"""`ndf run` と cross 系が、設定の suite のどれを手元で流すか（#8081・#8211）。工程ごとに流す範囲の SSOT は `resources.schema.json` の `x-ndf-stages`。

検査の工程・文書の検査の工程・cross 系の直しの後は、`means.local_checks` の suite のうち結果が変わり得ないものを、スロットの順番を待つ前に飛ばす。

- 対象 `paths` が変えたファイルを 1 つも含まない。対象を書いていなければいつも流す。設定のファイルを変えたら、対象では飛ばさない
- 同じ中身で、もう通っている（`ndf.testing.passed`。対象を書いた suite は対象の中身だけを比べる。作業の AI が設定のコマンドのまま流したものを含む）

変えたファイルを読めなければ、すべて流す。実装と直しの途中に流す範囲は AI が選ぶので、`commands_guide` の文で伝える。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import Git, GitError
from ndf.core import json_pointer, places, settings
from ndf.domains.run import compose, destination, prior, terms
from ndf.domains.run.claims import call_or_say
from ndf.domains.run.docs import changed_files
from ndf.domains.run.flow import Job
from ndf.testing import means, passed, scoped

# 検査とテストの設定の位置
SUITES = "/test/suites"
# 最後の検査で飛ばした suite を残す記録の項目。1 件は `name` と `reason`
SKIPPED = "skipped_suites"
# 途中で流す範囲の設定のキー
WHILE_WORKING = "resources.checks.while_working"
# AI へ渡す検査のコマンドの見出し
TOUCHED_HEAD = "途中で流す（1 つ直すごとに、触った所だけ）:"
AT_END_HEAD = "終わりに 1 回流す（全体の型検査と lint。途中では流さず、1 まとまりの変更の終わりに関係するものだけを流す）:"
ANY_TIME_HEAD = "途中でも全体を流せる（全体の型検査と lint。関係するものを何度流してもよく、1 まとまりの変更の終わりには必ず通す）:"
AS_WRITTEN = "全体の型検査と lint は、1 つずつ、書いてあるコマンドのまま流す。通った後に中身が変わらなければ、後の検査で流し直されない"


class Ran(NamedTuple):
    """流した結果。`logs` は落ちたものごとの見出しと出力、`skipped` は飛ばした suite の `name` と `reason`。"""

    logs: list[str]
    skipped: list[dict[str, str]]


def commands_guide(tree: Path) -> str:
    """コードを書く AI へ渡す、作業場所 `tree` の検査のコマンド。途中で流すものと、全体を流すものに分ける（#8211）。"""
    project = destination.project_or_head(tree)
    touched = []
    for suite in json_pointer.value_of(project, SUITES, []):
        if scoped.SCOPE_KEY in suite:
            target = "変えたファイル" if means.is_lint_suite(suite) else "触った所のテスト"
            touched.append(f"{suite[scoped.SCOPE_KEY]}（{{paths}} は{target}）")
    local = means.local_checks(project)
    touched += [f"{s['command']}（触った所のテストだけに絞る）" for s in local if not means.is_lint_suite(s) and scoped.SCOPE_KEY not in s]
    whole = [str(s["command"]) for s in local if means.is_lint_suite(s)]
    head = ANY_TIME_HEAD if settings.opened_from(tree, os.environ).resolve(WHILE_WORKING).value == "whole" else AT_END_HEAD
    parts = [_command_list(TOUCHED_HEAD, touched)] if touched else []
    if whole:
        parts += [_command_list(head, whole), AS_WRITTEN]
    return "\n\n".join(parts) or "- 決められたものは無い"


def _command_list(head: str, commands: Sequence[str]) -> str:
    return "\n".join([head, *(f"- {c}" for c in commands)])


def job_runner(job: Job, seconds: float) -> Callable[[str], Optional[str]]:
    """検査のコマンド 1 本を、Issue の作業場所で流す関数。通れば None、落ちれば出力を返す。"""
    env = compose.env(job.tree, job.outside.repo, job.number)
    return lambda command: job.outside.command(command, job.tree, seconds, env=env)


def run_suites(
    tree: Path,
    suites: Sequence[passed.Suite],
    changed: Optional[Sequence[str]],
    run: Callable[[str], Optional[str]],
    say: Callable[[str], None],
) -> Ran:
    """`suites` のうち、変えたファイル `changed` に関係し、同じ中身でまだ通っていないものを流し、通ったものを記録する。`changed` が None ならすべて流す。"""
    ran = Ran([], [])
    for suite in suites:  # noqa: NDF201 上限: 設定の test.suites の件数まで
        command = str(suite["command"])
        reason = _why_skipped(tree, suite, changed)
        if reason is not None:
            name = str(suite["name"]) if "name" in suite else command
            ran.skipped.append({"name": name, "reason": reason})
            say(f"検査 {name} を飛ばす: {reason}")
            continue
        started = passed.begin_pass(tree, [suite])
        out = run(command)
        if out is None:
            passed.keep_pass(tree, started)
        else:
            ran.logs.append(f"## {command}\n{out}")
    return ran


def suite_failures(job: Job, seconds: float) -> list[str]:
    """設定の検査を流し、落ちたものごとの見出しと出力を返す。飛ばした suite と理由は記録に残す。

    変えた設定のファイルが JSON として読めないか（#8105）、衝突を解いた用語集の元データが読めなければ（#8125）、検査を流さずにその理由を返す。"""
    broken = destination.broken_settings(job.tree)
    if broken:
        return ["## 設定のファイルが JSON として読めない\n" + "\n".join(broken)]
    unresolved = terms.unresolved_sources(job.tree)
    if unresolved:
        return [f"## 衝突を解いた用語集の元データが読めない\n{unresolved}"]
    suites = means.local_checks(destination.config_in(job.tree))
    ran = run_suites(job.tree, suites, _changed_since_fork(job), job_runner(job, seconds), job.say)
    job.save(**{SKIPPED: ran.skipped})
    return ran.logs


def _why_skipped(tree: Path, suite: passed.Suite, changed: Optional[Sequence[str]]) -> Optional[str]:
    """`suite` を飛ばす理由。流すなら None。"""
    if changed is None:
        return None
    if str(places.file_relpath("project")) not in changed and not scoped.covers_any(suite, changed):
        return "対象（paths）が変えたファイルを含まない"
    if not passed.has_passed(tree, suite):
        return None
    return "対象（paths）が同じ中身でもう通っている" if scoped.suite_paths(suite) else "同じ中身でもう通っている"


def _changed_since_fork(job: Job) -> Optional[list[str]]:
    """作業ブランチがマージ先から分かれた所から index までに変えたファイル。読めなければ None。

    `Job.changed_since` と違い、後からマージしたマージ先の変更も数える。自分の変更と合わさって落ちることがあるためである。"""
    git = Git(job.tree)
    try:
        own = git.run("rev-list", "--first-parent", "HEAD", f"^{job.data['remote']}/{job.data['base']}").split()
        return changed_files(git, git.rev_parse(f"{own[-1]}^" if own else "HEAD"))
    except GitError as exc:
        job.say(f"変えたファイルを読めないので、検査をすべて流す: {exc}")
        return None


def skipped_note(data: Mapping[str, Any]) -> str:
    """PR の本文に載せる、最後の検査で飛ばした suite と理由。無ければ空。"""
    rows = data[SKIPPED] if SKIPPED in data else []
    if not rows:
        return ""
    return "## 検査の結果\n\n流さなかった検査:\n\n" + "".join(f"- {row['name']}: {row['reason']}\n" for row in rows) + "\n"


def show_again(job: Job, before: str, pull_text: Callable[[], tuple[str, str]]) -> None:
    """マージの前の検査で、飛ばした suite が PR の本文に載せた `before` から変わったら、本文を書き直す。作者が書いた本文は変えない（#7119）。"""
    if skipped_note(job.data) != before and not prior.is_authors_pull(job.data):
        call_or_say(job, "飛ばした検査を PR の本文へ載せられない", lambda: job.outside.update_pr(job.data["pr"], *pull_text()))
