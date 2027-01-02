"""`ndf run` の PR の宛て先（`<remote>/<base>`）と、そこにコミットされた `.ndf/project.json` の設定（#5853）。

フェーズとブランチ戦略は、メインディレクトリの worktree でなく、取得した宛て先のブランチの設定から読む。
メインディレクトリが宛て先と違うブランチを開いていても、宛て先へマージした設定を効かせるためである。
宛て先（`base`）を決める最初の 1 回だけは、メインディレクトリの設定（無ければリモートの既定ブランチ）から読み、記録の `remote`・`base` に残す。
続けるときは、最初に行う工程の中で、GitHub で移した PR の宛て先と、リモートから消えた宛て先に合わせる（`follow_moved`。#7022）。
"""

from __future__ import annotations

import functools
import json
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import Git, GitError, nul_paths
from ndf.core import approval_route, branch_strategy, places
from ndf.domains.run import flow
from ndf.domains.run.flow import Action, Job
from ndf.domains.run.outside import Failed

# 承認の明示の設定が無ければ人の承認を置かず、AI にモードを選ばせないフェーズ（初期開発）
INITIAL = approval_route.INITIAL
# 同じリポジトリの取得と worktree の増減は、同時に打つと Git のロックで落ちるので 1 つずつ行う
SHARED = threading.Lock()


def config_in(tree: Path) -> dict[str, Any]:
    """作業場所 `tree` の `.ndf/project.json` の中身。無ければ空。"""
    path = places.file_path("project", tree)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def settings_or_head(row: str, tree: Path) -> Optional[dict[str, Any]]:
    """作業場所 `tree` の設定のファイル（表 `ndf-files` の行 `row`）の中身。JSON として読めなければ作業ブランチの先頭の中身。無ければ None。

    マージ先と衝突したファイルには、AI が解くまで衝突マーカーが残る。その間と、解いた後も壊れているファイルを直す間に使う（#8105）。"""
    path, rel = places.file_path(row, tree), places.file_relpath(row)
    if not path.is_file():
        return None
    try:
        return dict(json.loads(path.read_text(encoding="utf-8")))
    except ValueError:  # 衝突の途中か、解き損ねたファイル。検査（`broken_settings`）が理由を添えて直させる
        committed = Git(tree).blobs(f"HEAD:{rel}")[0]
    try:
        return None if committed is None else dict(json.loads(committed))
    except ValueError as exc:
        raise Failed(f"作業場所の {rel} も、作業ブランチの先頭の {rel} も JSON として読めない: {exc}") from exc


def project_or_head(tree: Path) -> dict[str, Any]:
    """`.ndf/project.json` の `settings_or_head`。無ければ空。"""
    found = settings_or_head("project", tree)
    return {} if found is None else found


def broken_settings(tree: Path) -> list[str]:
    """作業場所 `tree` でコミットの前に変わった `.ndf/` の直下の設定のうち、JSON として読めないファイルと理由（#8105）。"""
    settings = f":(glob){Path(places.file_relpath('project')).parent.as_posix()}/*.json"
    found = []
    for rel in nul_paths(Git(tree).run("diff", "--name-only", "--no-renames", "-z", "HEAD", "--", settings)):
        path = tree / rel
        if not path.is_file():  # 消した
            continue
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            found.append(f"{rel}: {exc}")
    return sorted(set(found))


def main_base(main: Path, git: Git, remote: str) -> str:
    """作業ブランチの分岐元・PR の宛て先・マージの前に作業ブランチへマージするブランチ。メインディレクトリのブランチ戦略の設定の `branches.base`、設定が無ければリモートの既定ブランチ。"""
    if branch_strategy.SECTION in config_in(main):
        try:
            return branch_strategy.load(main).base
        except branch_strategy.StrategyError as exc:
            raise Failed(f"{branch_strategy.SECTION} の設定が壊れている: {exc}") from exc
    base = git.remote_default_branch(remote)
    if base is None:
        raise Failed(f"{remote} の既定ブランチが分からない")
    return base


def ref(job: Job) -> str:
    """宛て先の ref（`<remote>/<base>`）。記録に `base` が無ければ決めて取得し、記録の `remote`・`base` に残す。"""
    if "base" not in job.data:
        git = Git(job.main)
        remote = git.remote()
        with SHARED:
            base = main_base(job.main, git, remote)
            git.fetch_branch_or_raise(remote, base)
        job.save(remote=remote, base=base)
    return f"{job.data['remote']}/{job.data['base']}"


def follow_moved(job: Job) -> None:
    """記録の宛て先を、PR の今の宛て先に合わせる。PR が無い（閉じた）か、その宛て先がリモートに無ければ、今の設定の宛て先にする（#7022）。

    見るのは `ndf run` の 1 回の実行で 1 度だけ（`Job.base_followed`）。変えたことは出力と記録の `base_moves` に残す。
    開いた PR の宛て先が変わったら、前の宛て先への承認と、まだ使っていない承認の回答は使わず、承認の工程へ戻す（`gate.hold_to_approved`）。"""
    if job.base_followed or "base" not in job.data:
        return
    git, remote, before, pr = Git(job.main), job.data["remote"], job.data["base"], job.data.get("pr")
    base = (job.outside.pull_base(pr) if pr is not None else None) or before
    why = f"PR #{pr} の宛て先が GitHub で変わっている"
    if git.remote_head(remote, base) is None:
        why, base = f"{base} がリモートに無い", main_base(job.main, git, remote)
    if base != before:
        with SHARED:
            git.fetch_branch_or_raise(remote, base)
        text = f"宛て先を {before} から {base} に変えた（{why}）"
        moved = {"from": before, "to": base, "reason": why, "step": job.data.get("step"), "at": flow.now()}
        stale = _approval_to_reask(job.data, text) if pr is not None and job.outside.pull_open(pr) else {}
        past = job.data["base_moves"] if "base_moves" in job.data else []  # 宛て先を変えていない記録は項目を持たない
        job.save(base=base, base_moves=[*past, moved], **stale)
        job.say(text)
    job.base_followed = True


def moved_at(job: Job) -> Optional[str]:
    """最後に宛て先を変えた時刻（記録の `base_moves`）。変えていなければ None。これより前のレビューの承認は、前の宛て先への承認として数えない。"""
    moves = job.data.get("base_moves")
    return str(moves[-1]["at"]) if moves else None


def merge_approved(data: Mapping[str, Any], head: str) -> bool:
    """記録 `data` で、NDF が先頭 `head` の承認を得ているか。"""
    return bool(data.get("merge_approved_head") == head)


def _approval_to_reask(data: Mapping[str, Any], why: str) -> dict[str, Any]:
    """記録 `data` の承認（CI の失敗を直す間に残したものも）を消し、`why` を理由に聞き直させる記録の値。まだ使っていない却下の回答は残す。"""
    given = data.get("answer")
    unused = None if given is None or given["approved"] else given
    return {"merge_approved_head": None, flow.KEPT_APPROVAL: None, "reask": why, "answer": unused}


def on_current_base(action: Action) -> Action:
    """工程の実装 `action` を、記録の宛て先を今のものに合わせてから（`follow_moved`）行う形にする。

    工程（耐久ステップ）の中で合わせるので、落ちた実行を記録した入力から流し直すときも、残りの工程が新しい宛て先で動く。"""

    @functools.wraps(action)
    def act(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
        follow_moved(job)
        action(job, step, failure)

    return act


def project_at(main: Path, at: str) -> dict[str, Any]:
    """ref `at` の `.ndf/project.json` の中身。ref のコミットにファイルが無いときだけ空。

    有るのに読めない（ref が無い・部分クローンで中身を取れない・JSON でない）ときは、既定（NDF がマージする・承認を問わない）へ倒さず `Failed`。"""
    git = Git(main)
    try:
        commit = git.commit_or_none(at)
        if commit is None:
            raise Failed(f"`{at}` が無いので {branch_strategy.PROJECT} を読めない。取得してから実行する")
        if not git.tree_entries(commit, branch_strategy.PROJECT):
            return {}
        found = json.loads(git.run("show", f"{commit}:{branch_strategy.PROJECT}"))
    except GitError as exc:
        raise Failed(f"`{at}` の {branch_strategy.PROJECT} を読めない（{exc}）") from exc
    except ValueError as exc:
        raise Failed(f"`{at}` の {branch_strategy.PROJECT} が JSON でない: {exc}") from exc
    if not isinstance(found, dict):
        raise Failed(f"`{at}` の {branch_strategy.PROJECT} の最上位が JSON の object でない")
    return found


def project(job: Job) -> dict[str, Any]:
    """宛て先のブランチの `.ndf/project.json` の中身。無ければ空、有るのに読めなければ `Failed`。"""
    return project_at(job.main, ref(job))


def base_phase(job: Job) -> Optional[str]:
    """宛て先のブランチの設定のフェーズ（`phase`）。無ければ None。"""
    return branch_strategy.project_phase(project(job))


def base_strategy(job: Job) -> Optional[branch_strategy.Strategy]:
    """宛て先のブランチのブランチ戦略の設定。セクションが無ければ None。"""
    if branch_strategy.SECTION not in project(job):
        return None
    return branch_strategy.load_at_ref(job.main, ref(job))


def production(job: Job) -> str:
    """本番ブランチ。ブランチ戦略の設定が無ければ、開発のブランチ（リモートの既定ブランチ）がそのまま本番へ届く。"""
    found = base_strategy(job)
    return str(job.data["base"]) if found is None else found.production


def verify_targets(job: Job) -> list[str]:
    """設定の検証ブランチの名前。ブランチ戦略の設定が無ければ空。"""
    found = base_strategy(job)
    return [] if found is None else [t["branch"] for t in found.verify_branches]


def merges_by_human(job: Job, into: Optional[str] = None) -> bool:
    """PR を人がマージする設定（`merge.actor` が `human`）か。設定が無ければ偽。
    `into` は検証ブランチへの PR のマージ先で、その検証ブランチの `merge_actor` を先に見る（#7046）。"""
    return approval_route.human_merges(base_strategy(job), into)


def approval_bots(job: Job) -> tuple[str, ...]:
    """レビューの承認を数える bot の login（`approval.bots`）。設定が無ければ空。"""
    found = base_strategy(job)
    return () if found is None else found.approval_bots


def approval_paths(job: Job) -> tuple[str, ...]:
    """承認の要る所のパターン（`approval.required_paths`）。宛て先のブランチから読むので、PR の中で外しても効かない。設定が無ければ空（#7958）。"""
    found = base_strategy(job)
    return () if found is None else found.approval_paths


def approved_at_release(job: Job) -> bool:
    """本番へ入れる承認を版上げの PR で取る設定（`approval.target` が `release_pr`）か。設定が無ければ偽（Issue の PR で取る）。"""
    return approval_route.approves_at_bump(base_strategy(job))


def merge_commit(job: Job) -> Optional[str]:
    """PR をマージする方式。宛て先のブランチのブランチ戦略の設定の `merge.commit`、設定が無ければ None（基底のブランチで許された方式から選ぶ）。"""
    found = base_strategy(job)
    return found.merge_commit if found is not None else None
