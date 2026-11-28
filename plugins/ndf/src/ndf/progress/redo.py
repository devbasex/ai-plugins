"""作り直し用の作業場所の記録・作成・今の作業場所へのマージ・片付け（#4520 の決定 8）。

マージ済みの設計を開き直すと、現在のベースから作業場所を作り（`ndf worktree create`）、設計の工程の入力 `worktree`・`branch` を
そこへ差し替える。後ろの工程へ戻る前に、ベースを今の作業場所へマージし、マージされていないコミットを `cherry-pick -x` で移して
から、作業場所を外す（`ndf worktree remove`）。記録は事象 `redo_recorded` で、読み方は `redo_decide` が持つ。
止まるときは `Stop`（流れの中の口は `progress` の `stopped` の結果）を返し、打ち直すと記録の所から続ける。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf.adapters.git import Git, GitError, mask_urls
from ndf.adapters.github import GitHubError, Pull
from ndf.contracts import facts, result
from ndf.core.plan.records import recorded_prs
from ndf.progress import command, invoke, model, redo_decide, stages, store

TOOL = __package__.rpartition(".")[2]
Record = dict[str, Any]
# 開き直しの時点の設計 PR を読む口。無ければ None
PullOf = Callable[[int], Optional[Pull]]


class Stop(Exception):
    """作り直しを続けられない。`kind` は停止理由の表の種類。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind, self.detail = kind, detail


class Machine(Protocol):
    """読んだステートマシン（`run_view.View` が満たす）。"""

    machine_id: str
    rev: int
    snap: stages.Snapshot
    doc: dict[str, Any]
    events: list[model.Event]

    def context(self) -> dict[str, Any]: ...


class Driving(Protocol):
    """工程を流す 1 回の駆動（`run.Drive` が満たす）。"""

    st: store.Store
    cwd: Path
    env: Any

    def warn(self, text: str) -> None: ...


def _save_redo(st: store.Store, machine_id: str, rev: int, rec: Record) -> Record:
    draft = model.EventDraft(redo_decide.REDO_EVENT, model.WORKFLOW_ACTOR, None, payload=dict(rec), rev=rev)

    def write(conn: Any) -> None:
        events = command.read_current(conn, machine_id).events
        store.append_events(conn, machine_id, [draft], events[-1].seq)

    command.retrying_transaction(st, write)
    return rec


def run_ndf(words: Sequence[str], cwd: Path) -> Optional[dict[str, Any]]:
    """`ndf` のコマンドを別のプロセスで打ち、結果 JSON を返す（読めなければ None）。テストは差し替える。"""
    done = invoke.run_command(invoke.script_argv(words), cwd, dict(os.environ))
    return result.last_line(done.stdout)


def _main_worktree(cwd: Path) -> Path:
    return Git(cwd).worktrees()[0].path


def _worktree_words(main: Path, *args: str) -> list[str]:
    return [invoke.PACKAGE, "worktree", "--cwd", str(main), *args]


def _is_design(stage: stages.StageDef) -> bool:
    return stage.id in redo_decide.DESIGN_STAGE_IDS


def current(v: Machine) -> Optional[Record]:
    return redo_decide.current(v.events, redo_decide.design_names(v.snap), v.rev)


def for_stage(v: Machine, stage: stages.StageDef) -> Optional[Record]:
    """工程が使う作り直しの記録。設計の工程でなければ None。"""
    return current(v) if _is_design(stage) else None


def redirect_inputs(rec: Optional[Mapping[str, Any]], inputs: Mapping[str, Any]) -> dict[str, Any]:
    """設計の工程の `worktree`・`branch` を、作った作業場所に差し替える（無いキーは足さない）。"""
    if rec is None or not rec["needed"] or not rec["created"]:
        return dict(inputs)
    made = {"worktree": rec["workspace"]["path"], "branch": rec["workspace"]["branch"]}
    return {k: made[k] if k in made else value for k, value in inputs.items()}


# --- 記録 ------------------------------------------------------------------------------------


def redo_record(st: store.Store, v: Machine, cwd: Path, pull_of: Optional[PullOf]) -> Optional[Record]:
    """直近の開き直しの記録を返す。無ければ開き直しの時点の `design_pr` を 1 回読み、要否を決めて記録する（不要も記録する）。

    開き直していない（か、PR を読む口が無い）なら None。前の開き直しの作業場所が残っていれば、先に片付ける。"""
    names = redo_decide.design_names(v.snap)
    number = redo_decide.reopen_number(v.events, names, v.rev)
    if number is None:
        return None
    held = redo_decide.redo_records(v.events, v.rev)
    if number in held or pull_of is None:
        return held.get(number)
    pr = redo_decide.pr_at_reopen(v.events, v.rev, number, v.doc["context"])
    try:
        pull = pull_of(pr) if pr is not None else None
        merged = pull is not None and pull.merged
        rec: Record = {"redo": number, "needed": redo_decide.redo_needed(held.get(number), merged), "generation": len(held) + 1}
        if rec["needed"]:
            assert pull is not None
            context = v.context()
            rec.update(
                design_pr=pr,
                design_head=pull.head_sha,
                worktree=context.get("worktree"),
                branch=context.get("branch"),
                base=command.strategy(cwd).base,
                remote=Git(cwd).remote(),
                workspace=None,
                created=False,
                start=None,
                merged=[],
                take_in=None,
                done=False,
            )
    except (GitHubError, GitError) as exc:
        raise Stop("transient", f"作り直すかを決めるための設計 PR #{pr} を読めない: {exc}") from None
    except command.FactUnknown as exc:
        raise Stop("precondition", str(exc)) from None
    for old in held.values():
        discard_workspace(st, v, cwd, old)
    return _save_redo(st, v.machine_id, v.rev, rec)


# --- 作業場所 --------------------------------------------------------------------------------


def _taken_names(g: Git, remote: str, path: Path, branch: str) -> list[str]:
    """作る予定の名前のうち、既にあるもの。"""
    found = [f"ブランチ {branch}"] if g.has_ref(f"refs/heads/{branch}") or g.has_ref(f"refs/remotes/{remote}/{branch}") else []
    return [*found, f"保存先 {path}"] if path.exists() else found


def _check_workspace(g: Git, workspace: Mapping[str, str]) -> None:
    path = os.path.realpath(workspace["path"])
    if not any(os.path.realpath(w.path) == path and w.branch == workspace["branch"] for w in g.worktrees()):
        raise Stop("precondition", f"作り直し用の作業場所 {workspace['path']} がブランチ {workspace['branch']} の worktree でない")


def _plan_workspace(st: store.Store, v: Machine, main: Path, rec: Record) -> Record:
    """作る予定のパスとブランチを記録する。同じ名前があるか、予定の記録だけが残っていて何かできていれば引き継がない。"""
    planned = rec["workspace"]
    if planned is None:
        context = v.context()
        issue = context["issues"][0] if context.get("issues") else 0
        branch = redo_decide.branch_name(issue, v.machine_id, rec["generation"])
        planned = {"path": str(main / facts.value("locations", "worktrees", "path") / branch), "branch": branch}
    taken = _taken_names(Git(main), rec["remote"], Path(planned["path"]), planned["branch"])
    if taken:
        raise Stop(
            "precondition",
            f"作り直し用の作業場所を作れない: {'・'.join(taken)} が既にあり、このステートマシンが作った記録が無い。"
            "中身を確かめて外してから ndf progress next を打つ（NDF は使わず、消さない）",
        )
    return rec if rec["workspace"] is not None else _save_redo(st, v.machine_id, v.rev, {**rec, "workspace": planned})


def ensure_workspace(st: store.Store, v: Machine, cwd: Path, rec: Record) -> Record:
    """作り直し用の作業場所を用意して記録を返す。作れなければ `Stop`。"""
    if not rec["needed"] or rec["done"]:
        return rec
    main = _main_worktree(cwd)
    if rec["created"]:
        _check_workspace(Git(main), rec["workspace"])
        return rec
    rec = _plan_workspace(st, v, main, rec)
    branch = rec["workspace"]["branch"]
    got = run_ndf(_worktree_words(main, "create", branch, "--from", rec["base"]), main)
    if got is None or got["status"] != result.OK:
        cause = got["cause"] if got is not None and "cause" in got else None
        kind = cause["kind"] if cause else "unknown"
        why = cause["detail"] if cause else "ndf worktree create の結果を読めない"
        raise Stop(kind, f"作り直し用の作業場所を作れない: {why}")
    if not got["items"][0]["new_branch"]:
        _save_redo(st, v.machine_id, v.rev, {**rec, "workspace": None})
        raise Stop("precondition", f"ブランチ {branch} が既にあったので使わない。中身を確かめて外してから ndf progress next を打つ")
    start = Git(Path(rec["workspace"]["path"])).rev_parse("HEAD")
    return _save_redo(st, v.machine_id, v.rev, {**rec, "created": True, "start": start})


def note_merged(st: store.Store, v: Machine, rec: Optional[Record], step_dir: Path) -> None:
    """作り直し用の作業場所でマージのステップが終わったら、PR の番号（`prs.json`）と作業場所の HEAD を記録に足す。"""
    if rec is None or not rec["needed"] or not rec["created"]:
        return
    head = Git(Path(rec["workspace"]["path"])).rev_parse("HEAD")
    new = [{"pr": n, "head": head} for n in recorded_prs(step_dir)]
    new = [m for m in new if m not in rec["merged"]]
    if new:
        _save_redo(st, v.machine_id, v.rev, {**rec, "merged": [*rec["merged"], *new]})


# --- 今の作業場所へのマージ --------------------------------------------------------------------------------


def _movable(g: Git, rec: Record, base_commit: str) -> list[str]:
    """作業場所のブランチのコミットのうち、今の作業場所へ移すもの（古い順）。作業場所を作っていなければ無し。"""
    if not rec["created"]:
        return []
    ref = f"refs/heads/{rec['workspace']['branch']}"
    own = g.run("rev-list", "--reverse", "--topo-order", "--no-merges", ref, f"^{rec['start']}", f"^{base_commit}", "^HEAD").split()
    return redo_decide.commits_to_move(own, [m["head"] for m in rec["merged"]], [])


def _in_progress(g: Git) -> bool:
    return g.commit_or_none("MERGE_HEAD") is not None or g.commit_or_none("CHERRY_PICK_HEAD") is not None


def _unmerged(g: Git) -> list[str]:
    return [p for p in g.run("diff", "--name-only", "-z", "--diff-filter=U").split("\0") if p]


def _conflict(g: Git, files: Sequence[str], plan: Mapping[str, Any]) -> Stop:
    steps = [f"git merge {plan['base_commit']}", *(f"git cherry-pick -x {c}" for c in plan["commits"])]
    return Stop(
        "precondition",
        f"今の作業場所へのマージが衝突した（{', '.join(files)}）ので取りやめた。{g.cwd} で {' → '.join(steps)} を打って解消し、"
        "ndf progress next を打つ（適用済みは飛ばす）",
    )


def _take_base_side(g: Git, files: Sequence[str], design_head: str) -> list[str]:
    """マージの衝突のうち、ブランチ側の中身が開き直しの時点の設計 PR の HEAD と同じファイルはベース側を採る。残りを返す。"""
    if g.commit_or_none(design_head) is None:
        return list(files)
    left = []
    for path in files:
        ours, designed, theirs = g.blobs(f"HEAD:{path}", f"{design_head}:{path}", f"MERGE_HEAD:{path}")
        if ours != designed:
            left.append(path)
        elif theirs is None:
            g.run("rm", "-q", "-f", "--", path)
        else:
            g.run("restore", "--source=MERGE_HEAD", "--staged", "--worktree", "--", path)
    return left


def _merge_the_base(g: Git, rec: Record, plan: Mapping[str, Any]) -> None:
    done = g.attempt("merge", "--no-edit", "-q", plan["base_commit"])
    if done.returncode == 0:
        return
    files = _unmerged(g)
    if not files:
        raise Stop("precondition", f"{g.cwd} へベースをマージできない: {done.stderr.strip()}")
    left = _take_base_side(g, files, rec["design_head"])
    if left:
        g.run("merge", "--abort")
        raise _conflict(g, left, plan)
    g.run("commit", "--no-edit", "-q")


def _pick_commits(g: Git, plan: Mapping[str, Any]) -> None:
    """記録したコミットを順に `cherry-pick -x` する。適用済みと、結果が空になるものは飛ばす。"""
    for commit in plan["commits"]:
        if redo_decide.moved_marker(commit) in g.log_of(f"{plan['start_head']}..HEAD", "--format=%B"):
            continue
        done = g.attempt("cherry-pick", "-x", commit)
        if done.returncode == 0:
            continue
        files = _unmerged(g)
        picking = g.commit_or_none("CHERRY_PICK_HEAD") is not None
        if not files and picking and g.attempt("diff", "--cached", "--quiet").returncode == 0:
            g.run("cherry-pick", "--skip")
            continue
        if picking:
            g.run("cherry-pick", "--abort")
        if not files:
            raise Stop("precondition", f"{g.cwd} で {commit} を cherry-pick できない: {done.stderr.strip()}")
        raise _conflict(g, files, plan)


def take_in(st: store.Store, v: Machine, rec: Record) -> Record:
    """ベースを固定して今の作業場所へマージし、マージされていないコミットを移す。使うコミットは始める前に記録し、
    打ち直しは記録を使う。止まれば `Stop`。"""
    g = Git(Path(rec["worktree"]))
    try:
        if _in_progress(g):
            raise Stop(
                "precondition",
                f"{g.cwd} にマージか cherry-pick の途中の状態が残る。git commit か git cherry-pick --continue で終えるか、"
                "--abort で戻してから ndf progress next を打つ",
            )
        if g.head_name() != rec["branch"]:
            raise Stop("precondition", f"{g.cwd} がブランチ {rec['branch']} に居ない。戻してから ndf progress next を打つ")
        plan = rec["take_in"]
        if plan is None:
            fetched = g.fetch_branch(rec["remote"], rec["base"])
            if fetched.returncode != 0:
                raise Stop("transient", f"{rec['remote']} の {rec['base']} の fetch に失敗した: {mask_urls(fetched.stderr.strip())}")
            base_commit = g.rev_parse(f"refs/remotes/{rec['remote']}/{rec['base']}")
            plan = {"base_commit": base_commit, "commits": _movable(g, rec, base_commit), "start_head": g.rev_parse("HEAD")}
            rec = _save_redo(st, v.machine_id, v.rev, {**rec, "take_in": plan})
        _merge_the_base(g, rec, plan)
        _pick_commits(g, plan)
    except GitError as exc:
        raise Stop("precondition", f"{rec['worktree']} へマージできない: {exc}") from None
    return _save_redo(st, v.machine_id, v.rev, {**rec, "done": True})


def discard_workspace(st: store.Store, v: Machine, cwd: Path, rec: Record) -> list[str]:
    """作り直し用の作業場所を `ndf worktree remove` で外し、残ったものを記録して警告で返す。済んでいれば何もしない。"""
    if not rec["needed"] or not rec["created"] or "left" in rec:
        return []
    main = _main_worktree(cwd)
    got = run_ndf(_worktree_words(main, "remove", "--machine", v.machine_id, "--redo", str(rec["redo"])), main)
    if got is None or got["status"] != result.OK:
        why = got["summary"] if got is not None else "ndf worktree remove の結果を読めない"
        left = [f"作り直し用の作業場所 {rec['workspace']['path']}（ブランチ {rec['workspace']['branch']}）を残した: {why}"]
    else:
        left = list(got["warnings"]) if "warnings" in got else []
    _save_redo(st, v.machine_id, v.rev, {**rec, "left": left})
    return left


# --- 工程を流す駆動の口 ----------------------------------------------------------------------


def _due(v: Any, rec: Record) -> bool:
    """今の作業場所へマージする時か。作り直すと決め、まだマージしていなくて、設計の工程がすべて終わっている。"""
    rows = v.rows
    ended = all(n in rows and model.is_terminal(rows[n].state) for n in redo_decide.design_names(v.snap))
    return rec["needed"] and not rec["done"] and ended


def return_to_sprint(d: Driving, v: Any, stage: Optional[stages.StageDef] = None) -> Optional[dict[str, Any]]:
    """後ろの工程 `stage` を流す前とスプリントを完了する前（`stage` 無し）に、今の作業場所へマージして片付ける。
    設計の工程では何もしない。止まれば `stopped` の結果。"""
    rec = current(v)
    if rec is None or not rec["needed"] or (stage is not None and _is_design(stage)):
        return None
    try:
        if _due(v, rec):
            rec = take_in(d.st, v, rec)
        if rec["done"]:
            for text in discard_workspace(d.st, v, d.cwd, rec):
                d.warn(text)
    except Stop as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    return None


def before_stage(d: Driving, v: Any, stage: stages.StageDef) -> tuple[Optional[Record], Optional[dict[str, Any]]]:
    """工程を始める前の手。設計の工程は要否を決めて作業場所を用意し、使う記録を返す。ほかの工程は今の作業場所へマージして片付ける。

    返すのは（工程が使う記録, 止まった結果）。"""
    if not _is_design(stage):
        return None, return_to_sprint(d, v, stage)
    try:
        rec = redo_record(d.st, v, d.cwd, d.env.pull_of)
        return (None if rec is None else ensure_workspace(d.st, v, d.cwd, rec)), None
    except Stop as exc:
        return None, result.stopped(TOOL, exc.kind, exc.detail)


def left_workspaces(v: Machine) -> list[str]:
    """片付けで残ったもの（スプリントの完了の結果に載せる）。"""
    held = redo_decide.redo_records(v.events, v.rev).values()
    return [text for rec in held if "left" in rec for text in rec["left"]]
