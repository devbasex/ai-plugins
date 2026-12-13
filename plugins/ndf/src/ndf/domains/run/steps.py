"""`ndf run` の工程の実装。定義（`contracts/workflow/run/`）の `run` の名前で `ACTIONS` から選ばれる。

作業場所と Git の操作はここが行い、AI・GitHub・検査のコマンドは `job.outside` を呼ぶ。
作業場所を作る前にディスクの空きを確かめて足りなければ空きを作り（`room.ensure_room`）、作った後は `.venv` を uv のキャッシュと共有する（`uv_share`）。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.adapters.git import MERGE_HEAD, Git
from ndf.core import branch_strategy, json_pointer, places, uv_share
from ndf.domains.run import room
from ndf.domains.run.docs import docs
from ndf.domains.run.flow import Action, Job
from ndf.domains.run.outside import Behind, Conflict, Failed
from ndf.domains.worktree import deps
from ndf.testing import means
from ndf.testing.scoped import SCOPE_KEY

# 検査とテストの設定の位置
SUITES = "/test/suites"
# 同じリポジトリの取得と worktree の増減は、同時に打つと Git のロックで落ちるので 1 つずつ行う
_SHARED = threading.Lock()


def _tree_of(job: Job) -> Path:
    return Path(job.data["worktree"])


def _config_in(tree: Path) -> dict[str, Any]:
    path = places.file_path("project", tree)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def check_commands(project: Mapping[str, Any]) -> list[str]:
    """手元で流す検査。静的解析は必ず流し、テストの全体は、任せられる CI が無いときだけ流す（`means.decide`）。"""
    lint = [s["command"] for s in json_pointer.value_of(project, SUITES, []) if s.get("kind") == "lint"]
    return [*lint, *(command for _, command in means.decide(project).suites)]


def _base_of(job: Job, git: Git, remote: str) -> str:
    """作業ブランチの分岐元・PR の宛て先・マージの前に作業ブランチへマージするブランチ。ブランチ戦略の設定の `branches.base`、設定が無ければリモートの既定ブランチ。"""
    if branch_strategy.SECTION in _config_in(job.main):
        try:
            return branch_strategy.load(job.main).base
        except branch_strategy.StrategyError as exc:
            raise Failed(f"{branch_strategy.SECTION} の設定が壊れている: {exc}") from exc
    base = git.remote_default_branch(remote)
    if base is None:
        raise Failed(f"{remote} の既定ブランチが分からない")
    return base


def choose_mode(job: Job, step: Mapping[str, Any]) -> str:
    """工程の定義の名前。初期開発のフェーズなら `step` の `initial`、ほかは Issue と変える見込みのファイルから AI が選ぶ。"""
    if branch_strategy.repo_phase(job.main) == "initial":
        job.save(mode_reason="フェーズが初期開発")
        return step["initial"]
    issue = job.outside.issue(job.number)
    prompt = contracts.load_text(f"workflow/run/{step['prompt']}").format(number=job.number, title=issue["title"], body=issue["body"])
    picked = job.outside.pick_mode(prompt, job.main, step, f"workflow/run/{step['schema']}")
    job.save(usd=round(job.data["usd"] + picked.usd, 4), mode_reason=picked.reason, mode_files=picked.files)
    job.say(f"モード {picked.mode}: {picked.reason}")
    return picked.mode


def prepare(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    git, branch = Git(job.main), f"run/{job.number}"
    remote = git.remote()
    tree = places.resolve("worktrees", job.main) / branch
    with _SHARED:
        base = _base_of(job, git, remote)
        git.fetch_branch_or_raise(remote, base)
        created = not tree.exists()
        if created:
            for note in room.ensure_room(job, [tree.parent, job.path.parent]):
                job.say(note)
            git.run("worktree", "add", "--no-track", "-B", branch, str(tree), f"{remote}/{base}")
    job.save(remote=remote, branch=branch, base=base, worktree=str(tree))
    if created:
        shared = uv_share.sync_venv(tree)
        if shared.warning() is not None:
            job.say(str(shared.warning()))
    done = deps.prepare(tree, if_unprepared=True)
    if done.failed:
        raise Failed(f"依存の用意に失敗した（{done.failed}）: {' / '.join(done.tail)}")


def ai(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    issue, tree = job.outside.issue(job.number), _tree_of(job)
    project = _config_in(tree)
    scoped = [s[SCOPE_KEY] for s in json_pointer.value_of(project, SUITES, []) if s.get("kind") != "lint" and SCOPE_KEY in s]
    commands = [*check_commands(project), *(f"{c}（{{paths}} は触った所のテスト）" for c in scoped)]
    prompt = contracts.load_text(f"workflow/run/{step['prompt']}").format(
        worktree=tree,
        checks="\n".join(f"- {c}" for c in commands) or "- 決められたものは無い",
        number=job.number,
        title=issue["title"],
        body=issue["body"],
        failure=failure,
        rules=step.get("rules"),  # build の工程だけが持ち、直す工程の指示は使わない
    )
    answer = job.outside.ask(prompt, tree, step["seconds"])
    job.save(usd=round(job.data["usd"] + answer.usd, 4), commit=answer.title)
    if "title" not in job.data:
        job.save(title=answer.title, summary=answer.summary)


def check(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    tree = _tree_of(job)
    git = Git(tree)
    marks = [line for line in git.attempt("diff", "--check", "HEAD").stdout.splitlines() if line.endswith("leftover conflict marker")]
    if marks:
        raise Failed("衝突マーカーが残っている", "\n".join(marks))
    git.run("add", "-A")  # 新しいファイルも検査の対象にする
    logs = []
    for command in check_commands(_config_in(tree)):
        out = job.outside.command(command, tree, step["seconds"])
        if out is not None:
            logs.append(f"## {command}\n{out}")
    if logs:
        raise Failed(f"検査が {len(logs)} 件落ちた", "\n\n".join(logs))


def pr(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    git, data = Git(_tree_of(job)), job.data
    git.run("add", "-A")
    if git.run("status", "--porcelain") or git.has_ref(MERGE_HEAD):
        git.run("commit", "-m", f"{data['commit']}\n\nRefs #{job.number}")
    if git.run("rev-list", "--count", f"{data['remote']}/{data['base']}..HEAD").strip() == "0":
        raise Failed("AI が何も変えなかった")
    git.run("push", data["remote"], data["branch"])
    if "pr" not in data:
        note = f"Docs: {data['docs']}\n\n" if data.get("docs_asked") else ""
        mode = f"Mode: {data['mode']}（{data['mode_reason']}）\n\n" if "mode" in data else ""
        body = f"{data['summary']}\n\n{mode}{note}Closes #{job.number}\n"
        job.save(pr=job.outside.create_pr(data["branch"], data["base"], data["title"], body))
        job.say(f"PR #{data['pr']} を出した")


def verify(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """ブランチ戦略の設定の検証ブランチ（`branches.verify`）ごとに、作業ブランチのコミットを cherry-pick した PR を出してマージし、デプロイを待つ。

    進みは記録の `verify`（検証ブランチ → `pr`・`merged`・`deploy`）に残し、もう一度実行すると終わった所を飛ばす。設定が無ければ何もしない。"""
    if branch_strategy.SECTION not in _config_in(job.main):
        return
    targets = branch_strategy.load(job.main).verify_branches
    done: dict[str, dict[str, Any]] = job.data.setdefault("verify", {})
    for target in targets:
        name = target["branch"]
        row = done.setdefault(name, {})
        if "pr" not in row:
            row.update(_pick_onto(job, name))
            row["pr"] = job.outside.create_pr(row["branch"], name, f"{job.data['title']}（{name}）", _verify_body(job, name))
            job.save(verify=done)
            job.say(f"{name} へ PR #{row['pr']} を出した")
        if not row.get("merged"):
            try:
                job.outside.merge(row["pr"], row["head"], job.outside.required_checks(name), step["seconds"], step["interval"])
            except Behind as behind:
                raise Failed(f"{name} への PR #{row['pr']} が検証ブランチと衝突しているか遅れている（{behind}）") from behind
            row["merged"] = True
            job.save(verify=done)
            with _SHARED:
                Git(job.main).attempt("push", job.data["remote"], "--delete", row["branch"])  # GitHub がマージの後に消していれば失敗する
        if "deploy" not in row:
            workflow = target.get("deploy")
            row["deploy"] = job.outside.await_deploy(workflow, name, row["pr"], step["seconds"], step["interval"]) if workflow else None
            job.save(verify=done)
            job.say(f"{name} のデプロイ: {row['deploy'] or 'workflow の設定が無いので待たない'}")


def _pick_onto(job: Job, target: str) -> dict[str, str]:
    """作業ブランチのコミット（マージを除く）を `target` の上へ移した短命ブランチを push し、ブランチ名と先頭を返す。

    移すのは `rebase --onto`（`<base>..HEAD` の cherry-pick と同じ）。作業ブランチへ検証ブランチをマージしない（起点を汚さないため）。
    衝突したら取り消して止まる。"""
    data = job.data
    remote, short = data["remote"], f"{data['branch']}-for-{target.replace('/', '-')}"
    head = Git(_tree_of(job)).rev_parse("HEAD")
    place, git = places.resolve("worktrees", job.main) / short, Git(job.main)
    with _SHARED:
        git.fetch_branch_or_raise(remote, target)
        git.attempt("worktree", "remove", "--force", str(place))  # 前の実行が途中で落ちて残したもの
        git.run("worktree", "add", "--no-track", "-B", short, str(place), head)
    try:
        work = Git(place)
        moved = work.attempt("rebase", "--onto", f"{remote}/{target}", f"{remote}/{data['base']}")
        if moved.returncode != 0:
            work.attempt("rebase", "--abort")
            raise Failed(f"{target} の上へ作業ブランチのコミットを移すと衝突した: {(moved.stdout + moved.stderr).strip()[-2000:]}")
        work.run("push", "--force", remote, short)
        return {"branch": short, "head": work.rev_parse("HEAD")}
    finally:
        with _SHARED:
            git.attempt("worktree", "remove", "--force", str(place))
            git.attempt("branch", "-D", short)


def _verify_body(job: Job, target: str) -> str:
    return (
        f"{job.data['summary']}\n\n{job.data['branch']}（PR #{job.data['pr']}）のコミットを {target} の上へ移した。\n\nRefs #{job.number}\n"
    )


def merge(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    tree = _tree_of(job)
    while True:
        try:
            head = Git(tree).run("rev-parse", "HEAD").strip()
            job.outside.merge(job.data["pr"], head, means.decide(_config_in(tree)).required, step["seconds"], step["interval"])
            return
        except Behind as behind:
            job.say(f"{behind} → マージ先を作業場所へマージする")
            _take_base(job, Git(tree))


def _take_base(job: Job, git: Git) -> None:
    """マージ先を作業場所へマージして push する。衝突したら、マーカーを残したまま `Conflict`。"""
    remote, base = job.data["remote"], job.data["base"]
    with _SHARED:
        git.fetch_branch_or_raise(remote, base)
    merged = git.attempt("merge", "-m", f"{base} をマージする", f"{remote}/{base}")
    if merged.returncode != 0:
        files = git.run("status", "--short")
        raise Conflict(f"{base} と衝突した", f"{base} をマージすると衝突した。マーカーが作業場所に残っている\n{files}\n{merged.stdout}")
    git.run("push", remote, job.data["branch"])


def wrap_up(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    job.outside.close_issue(job.number)
    git, branch = Git(job.main), job.data["branch"]
    with _SHARED:
        git.attempt("worktree", "remove", "--force", job.data["worktree"])
        git.attempt("branch", "-D", branch)
        git.attempt("push", job.data["remote"], "--delete", branch)  # GitHub がマージの後に消していれば失敗する


ACTIONS: dict[str, Action] = {f.__name__: f for f in (prepare, ai, check, docs, pr, verify, merge, wrap_up)}
