"""`ndf run` の、文書の検査の工程（`check_docs`）と、文書を直せば済む失敗の見分け（#7032）。`steps.ACTIONS` から選ばれる。

文書はコードの検査とレビューが済んだ後に書くので、書いた後に、変えた文書に関わる検査だけを流す。落ちたら文書を直す工程へ渡す（`DocsFailed`）。
関わるかは、設定の suite（`test.suites`）の対象 `paths`（ファイルかディレクトリ、または `**/*.md` のような glob）で決める。

- 静的解析: `paths` が無ければリポジトリの全体を見るので流す。あれば、変えたファイルを含むものだけを流す
- テスト: 手元で流す設定（`means.decide`）で、`paths` が文書だけのものを流す
- CI の失敗: 落ちたチェックがどれも、`paths` が文書だけの suite の `ci_jobs`（`<ワークフロー>#<ジョブ>`）のジョブなら、文書を直せば済むとみなす。
  ほかの suite と同じジョブは除く
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.adapters.git import Git
from ndf.adapters.paths import path_matches
from ndf.core import json_pointer
from ndf.domains.run import compose, design_docs, destination
from ndf.domains.run.docs import DOC_SUFFIX, ROOT, STATE, changed_files
from ndf.domains.run.flow import DocsFailed, Job
from ndf.domains.run.outside import Failed, fallen_names
from ndf.testing import means
from ndf.testing.scoped import in_scope

Suite = Mapping[str, Any]


def _suite_paths(suite: Suite) -> list[str]:
    return [p.removeprefix("./") for p in suite["paths"]] if "paths" in suite else []


def _only_docs(suite: Suite) -> bool:
    """suite の対象が文書だけか。対象を書いていなければ偽。"""
    paths = _suite_paths(suite)
    return bool(paths) and all(p.rstrip("/") == ROOT or p.startswith(f"{ROOT}/") or p.endswith(DOC_SUFFIX) for p in paths)


def covers_any(suite: Suite, files: Sequence[str]) -> bool:
    """suite の対象が `files` のどれかを含むか。対象を書いていなければ全体を見るとみなす。"""
    paths = _suite_paths(suite)
    return not paths or any(in_scope(f, paths) or path_matches(f, paths) for f in files)


def _declared_suites(project: Mapping[str, Any]) -> list[Suite]:
    return list(json_pointer.value_of(project, "/test/suites", []))


def docs_commands(project: Mapping[str, Any], files: Sequence[str]) -> list[str]:
    """文書の工程が変えたファイル `files` に関わる検査のコマンド。"""
    lint = [s for s in _declared_suites(project) if s.get("kind") == "lint"]
    tests = [s for s in means.decide(project).declarations if _only_docs(s)]
    return [str(s["command"]) for s in (*lint, *tests) if covers_any(s, files)]


def failure_logs(job: Job, commands: Sequence[str], seconds: float) -> list[str]:
    """作業場所で検査のコマンドを順に流し、落ちたものごとの見出しと出力を返す。"""
    logs = []
    env = compose.env(job.tree, job.outside.repo, job.number)
    for command in commands:
        out = job.outside.command(command, job.tree, seconds, env=env)
        if out is not None:
            logs.append(f"## {command}\n{out}")
    return logs


def check_docs(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """文書の工程が変えて、まだ検査を通していないファイルに関わる検査を流す。変えたものが無ければ何もしない。
    `features.design_first` が On なら、その前に設計書と画面モックが整っているかを確かめる（`_check_designs`）。"""
    if design_docs.tidies(job, step):
        _check_designs(job)
    state = job.data.get(STATE)
    if state is None or not state["unchecked"]:
        job.skip()
        return
    Git(job.tree).run("add", "-A")  # 新しいファイルも検査の対象にする
    logs = failure_logs(job, docs_commands(destination.config_in(job.tree), state["unchecked"]), step["seconds"])
    if logs:
        raise DocsFailed(f"文書の検査が {len(logs)} 件落ちた", "\n\n".join(logs))
    job.save(**{STATE: {**state, "unchecked": []}})


def _check_designs(job: Job) -> None:
    """設計の承認を取った Issue は、承認した設計から変わった所を記録に残す。取っていない Issue は、設計書の章と画面モックが
    整っていなければ、文書を直す工程へ渡す（#7279）。"""
    approved = design_docs.approved_in_issue(job)
    if approved is not None:
        design_docs.note_changes(job, approved)
        return
    git = Git(job.tree)
    git.run("add", "-A")
    told = job.data[design_docs.KEY]["told"] if design_docs.KEY in job.data else None
    changed = changed_files(git, job.changed_since())
    if told is not None:
        told = design_docs.follow_mocks(job, told, changed)
    lost = design_docs.lost_files(job.tree, told, changed)
    found = design_docs.gaps(told, lost)
    if found:
        reason = f"設計書の章と画面モックが実装に合わせて整っていない{design_docs.shown_paths(lost)}"
        raise DocsFailed(reason, "\n".join(f"- {gap}" for gap in found))


def _ci_job_names(suites: Sequence[Suite]) -> set[str]:
    """suite の `ci_jobs`（`<ワークフロー>#<ジョブ>`）に書いたジョブの名前。"""
    return {j.partition("#")[2] for s in suites for j in (s["ci_jobs"] if "ci_jobs" in s else [])}


def for_docs(job: Job, failed: Failed) -> Failed:
    """CI の失敗 `failed` の落ちたチェックが、どれも文書だけの検査のものなら `DocsFailed` にして返す。ほかはそのまま返す。
    ほかの検査も流すジョブは、どの検査が落ちたかをチェックの名前で見分けられないので、文書だけの検査に数えない。"""
    names = set() if failed.log is None else fallen_names(failed.log)
    suites = _declared_suites(destination.config_in(job.tree))
    docs = _ci_job_names([s for s in suites if _only_docs(s)]) - _ci_job_names([s for s in suites if not _only_docs(s)])
    return DocsFailed(failed.reason, failed.log) if names and names <= docs else failed
