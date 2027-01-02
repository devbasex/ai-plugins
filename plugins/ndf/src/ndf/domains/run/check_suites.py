"""`ndf run` の検査の工程（`steps.check`）が、設定の suite のどれを流すか（#8081）。

手元でテストを流す設定（`means.decide` が `local_test`）では、結果が変わり得ない suite を、テストのスロットの順番を待つ前に飛ばす。

- 対象 `paths` が変えたファイルを 1 つも含まない。対象を書いていなければいつも流す。設定のファイルを変えたら、対象では飛ばさない
- 同じ中身で、もう通っている（`ndf.testing.passed`。対象を書いた suite は対象の中身だけを比べる。作業の AI が設定のコマンドのまま流したものを含む）

変えたファイルを読めなければ、すべて流す。ほかの設定では、静的解析をすべて流す。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Optional

from ndf.adapters.git import Git, GitError
from ndf.core import json_pointer, places
from ndf.domains.run import destination, doc_checks, prior, terms
from ndf.domains.run.claims import call_or_say
from ndf.domains.run.docs import changed_files
from ndf.domains.run.flow import Job
from ndf.testing import means, passed, scoped

# 検査とテストの設定の位置
SUITES = "/test/suites"
# 最後の検査で飛ばした suite を残す記録の項目。1 件は `name` と `reason`
SKIPPED = "skipped_suites"


def check_commands(project: Mapping[str, Any]) -> list[str]:
    """手元で流す検査。静的解析は必ず流し、テストの全体は、任せられる CI が無いときだけ流す（`means.decide`）。"""
    lint = [s["command"] for s in json_pointer.value_of(project, SUITES, []) if s.get("kind") == "lint"]
    return [*lint, *(command for _, command in means.decide(project).suites)]


def suite_failures(job: Job, seconds: float) -> list[str]:
    """設定の検査を流し、落ちたものごとの見出しと出力を返す。飛ばした suite と理由は記録に残す。

    変えた設定のファイルが JSON として読めないか（#8105）、衝突を解いた用語集の元データが読めなければ（#8125）、検査を流さずにその理由を返す。"""
    broken = destination.broken_settings(job.tree)
    if broken:
        return ["## 設定のファイルが JSON として読めない\n" + "\n".join(broken)]
    unresolved = terms.unresolved_sources(job.tree)
    if unresolved:
        return [f"## 衝突を解いた用語集の元データが読めない\n{unresolved}"]
    project = destination.config_in(job.tree)
    suites = means.local_checks(project)
    if not suites:
        return doc_checks.failure_logs(job, check_commands(project), seconds)
    changed = _changed_since_fork(job)
    logs: list[str] = []
    skipped: list[dict[str, str]] = []
    for suite in suites:
        reason = _why_skipped(job, suite, changed)
        if reason is not None:
            name = str(suite["name"]) if "name" in suite else str(suite["command"])
            skipped.append({"name": name, "reason": reason})
            job.say(f"検査 {name} を飛ばす: {reason}")
            continue
        started = passed.begin_pass(job.tree, [suite])
        fallen = doc_checks.failure_logs(job, [str(suite["command"])], seconds)
        if not fallen:
            passed.keep_pass(job.tree, started)
        logs += fallen
    job.save(**{SKIPPED: skipped})
    return logs


def _why_skipped(job: Job, suite: doc_checks.Suite, changed: Optional[list[str]]) -> Optional[str]:
    """`suite` を飛ばす理由。流すなら None。"""
    if changed is None:
        return None
    if str(places.file_relpath("project")) not in changed and not scoped.covers_any(suite, changed):
        return "対象（paths）が変えたファイルを含まない"
    if not passed.has_passed(job.tree, suite):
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
