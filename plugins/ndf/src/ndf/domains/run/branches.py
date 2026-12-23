"""`ndf run` の作業ブランチの名前（#7045）。

ふだんは `run/<番号>`。Issue の管理先が Redmine なら、設定の `issues.redmine.branch_prefix` で `<branch_prefix><番号>-<要約>` にする。
要約は `ndf worktree create --ticket` と同じく AI がチケットの題から作り、同じ形だけを受ける。AI が作る要約は呼ぶたびに変わりうるので、
決めた名前を記録とチケットの本文の章 `HEADING` に残し、別のマシン・始めからの流し直し・題の変更の後も同じ名前を使う。
前のバージョンが作った `run/<番号>` がリモートに残っていれば、その名前のまま続ける。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.adapters.git import Git
from ndf.adapters.github import Pull
from ndf.contracts import limits
from ndf.core import tracker
from ndf.domains.run import flow
from ndf.domains.run.ai import Failed
from ndf.domains.run.outside import Outside

# 決めた名前を残すチケットの本文の章。頭が `leftover.NDF_HEADINGS` に当たるので、人の書き換えとみなさない
HEADING = "## ndf run の作業ブランチ"
# 要約を AI に作らせる呼び出しの時間の上限の id。工程の設定（`run.steps.prepare`）があればそちらを使う
LIMIT = "run.branch-name"


def legacy(number: int) -> str:
    """Redmine の接頭辞を使わない名前。前のバージョンはどのリポジトリでもこの名前を使った。"""
    return f"run/{number}"


def _prefix_config(main: Path) -> Optional[tracker.RedmineConfig]:
    """作業ブランチの名前を決める Redmine の設定。管理先が Redmine でなければ None。"""
    if tracker.kind_of(main) != tracker.REDMINE:
        return None
    try:
        return tracker.redmine_config(main, {})
    except tracker.ConfigError as exc:
        raise Failed(f"作業ブランチの名前を決められない: {exc}") from exc


def _noted(cfg: tracker.RedmineConfig, number: int, body: str) -> Optional[str]:
    """チケットの本文の章に残した名前。本文は人も書けるので、この Issue の `<branch_prefix><番号>-<要約>` の形だけを受ける。"""
    form = rf"^{re.escape(HEADING)}\s+`({re.escape(cfg.branch_prefix)}{number}-{tracker.SUMMARY_FORM.pattern})`\s*$"
    found = re.search(form, body, re.MULTILINE)
    return found[1] if found else None


def known_name(job: flow.Job, git: Git) -> Optional[str]:
    """もう決まっている作業ブランチの名前。記録・チケットの本文・リモートに残る `run/<番号>` の順に探す。新しく決めるなら None。"""
    if "branch" in job.data:
        return str(job.data["branch"])
    old, cfg = legacy(job.number), _prefix_config(job.main)
    if cfg is None:
        return old
    noted = _noted(cfg, job.number, job.outside.issue(job.number)["body"])
    if noted is not None:
        return noted
    if git.remote_head(job.data["remote"], old) is None:
        return None
    job.say(f"リモートに {old} があるので、その名前のまま続ける")
    return old


def new_name(job: flow.Job, step: Mapping[str, Any]) -> str:
    """Redmine のチケットの題から AI が要約を作り、`<branch_prefix><番号>-<要約>` にする。"""
    cfg = _prefix_config(job.main)
    if cfg is None:
        return legacy(job.number)
    prompt = contracts.load_text(flow.definition_file("branch.md")).format(title=job.outside.issue(job.number)["title"])
    schema = flow.definition_file("branch.schema.json")
    answer, spent, account = job.outside.decide(prompt, job.main, {"seconds": limits.seconds(LIMIT), **step}, schema)
    job.charge(spent, account)
    try:
        return tracker.work_branch_name(cfg, job.number, answer["summary"])
    except tracker.RefError as exc:
        raise Failed(f"作業ブランチの名前を決められない: {exc}") from exc


def merged_pull(outside: Outside, main: Path, number: int, branch: Optional[str] = None) -> Optional[Pull]:
    """この Issue の作業ブランチから最後に出たマージ済みの PR。無ければ None。今の名前 `branch`（省けばチケットの本文に残した名前）で
    見つからなければ、前のバージョンの `run/<番号>` でも探す。"""
    old = legacy(number)
    if branch is None:
        cfg = _prefix_config(main)
        branch = None if cfg is None else _noted(cfg, number, outside.issue(number)["body"])
    found = outside.merged_pull(branch) if branch is not None and branch != old else None
    return found if found is not None else outside.merged_pull(old)
