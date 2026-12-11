"""作り直し用の作業場所の記録・作成・今の作業場所へのマージ・片付け（#4520 の決定 8）。

マージ済みの設計を開き直すと、現在のベースから作業場所を作り（`ndf worktree create`）、設計の工程の入力 `worktree`・`branch` を
そこへ差し替える。後ろの工程へ戻る前に、ベースを今の作業場所へマージし、マージされていないコミットを `cherry-pick -x` で移して
から、作業場所を外す（`ndf worktree remove`）。打ち直しで直る理由で外せなければ、後ろの工程は止めずに、次の工程を始める前と
完了の前にもう一度外す。記録は事象 `redo_recorded` で、読み方は `redo_decide` が持つ。
止まるときは `Stop`（流れの中の口は `progress` の `stopped` の結果）を返し、打ち直すと記録の所から続ける。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf.adapters import git_index
from ndf.adapters.git import Git, GitError, mask_urls, picked_marker, same_worktree, worktree_identity
from ndf.adapters.git_untracked import untracked_in_the_way
from ndf.adapters.github import GitHubError, Pull
from ndf.contracts import causes, result
from ndf.core import places
from ndf.progress import command, invoke, model, redo_decide, stages, store

TOOL = __package__.rpartition(".")[2]
Record = dict[str, Any]
# 上書きになるファイルのうち、理由に並べる数の上限
OVERWRITTEN_SHOWN = 10
# cherry-pick の衝突を今の側の内容で解くと差分が空になる。`--skip` は `-x` の行を残さず、打ち直しが同じコミットをもう一度移す
EMPTY_RESOLUTION = (
    "解いた結果に差分が無ければ（今の側の内容を採った）、--continue でも --skip でもなく git commit --allow-empty --no-edit で"
    "空のコミットを残す（next はその -x の行で移し済みと判定する）"
)
# 開き直しの時点の設計 PR を読む口。無ければ None
PullOf = Callable[[int], Optional[Pull]]
# head のブランチの PR を読む口（作り直し用のブランチからマージした PR と、その HEAD を確かめる）
PullsOfHead = Callable[[str], list[Pull]]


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

    def write(conn: Any) -> list[int]:
        return store.append_events(conn, machine_id, [draft], store.last_seq(conn, machine_id))

    command.retrying_transaction(st, write)
    return rec


def run_ndf(words: Sequence[str], cwd: Path) -> Optional[dict[str, Any]]:
    """`ndf` のコマンドを別のプロセスで打ち、結果 JSON を返す（読めなければ None）。テストは差し替える。"""
    done = invoke.run_command(invoke.script_argv(words), cwd, dict(os.environ))
    return result.last_line(done.stdout)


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

    開き直していない（か、PR を読む口が無い）なら None。直前の作り直しの作業場所が、今の作業場所へまだマージしていないまま
    残っていれば、PR を読まずにその作業場所を引き継ぐ（そこで出した設計 PR も続けて使う）。片付けが残る前の作業場所は
    `return_to_sprint` が片付ける。"""
    names = redo_decide.design_names(v.snap)
    number = redo_decide.reopen_number(v.events, names, v.rev)
    if number is None:
        return None
    held = redo_decide.redo_records(v.events, v.rev)
    if number in held or pull_of is None:
        return held.get(number)
    unfinished = _unfinished(held)
    if unfinished is not None:
        # 前の作り直しが今の作業場所へマージする前に開き直された。その作業場所と、そこで出した PR を引き継ぐ
        # 今の作業場所へマージする予定は、引き継いだ作業場所で続ける設計の工程の後に作り直す。途中まで移していれば、その開始点は残す
        plan = unfinished["take_in"]
        since = {} if plan is None else {"picked_from": plan["start_head"]}
        return _save_redo(st, v.machine_id, v.rev, {**unfinished, **since, "redo": number, "take_in": None})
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
    return _save_redo(st, v.machine_id, v.rev, rec)


def _unfinished(held: Mapping[int, Record]) -> Optional[Record]:
    """直近の作り直しが作業場所を作り、まだ今の作業場所へマージしていなければ、その記録。"""
    last = list(held.values())[-1] if held else None
    keep = last is not None and last["needed"] and last["created"] and not last["done"] and "left" not in last
    return last if keep else None


# --- 作業場所 --------------------------------------------------------------------------------


def _taken_names(g: Git, remote: str, path: Path, branch: str) -> list[str]:
    """作る予定の名前のうち、既にあるもの。"""
    found = [f"ブランチ {branch}"] if g.has_ref(f"refs/heads/{branch}") or g.has_ref(f"refs/remotes/{remote}/{branch}") else []
    return [*found, f"保存先 {path}"] if path.exists() else found


def _check_workspace(g: Git, rec: Record) -> str:
    """記録済みの作業場所を使う前に、記録のパスとブランチの worktree で、NDF が作ったものであることを確かめ、その HEAD を返す。
    `g` は同じリポジトリのどの worktree でもよい（一覧は 1 回だけ読む）。"""
    workspace = rec["workspace"]
    path = os.path.realpath(workspace["path"])
    found = next((w for w in g.worktrees() if os.path.realpath(w.path) == path and w.branch == workspace["branch"]), None)
    if found is None:
        raise Stop("precondition", f"作り直し用の作業場所 {workspace['path']} がブランチ {workspace['branch']} の worktree でない")
    if not same_worktree(Path(path), rec.get("identity")):
        raise Stop(
            "precondition",
            f"作り直し用の作業場所 {workspace['path']} は、NDF が作ったものと確かめられない（外した後に作り直されたか、"
            "識別の値を読めない）ので使わない",
        )
    return found.head


def _plan_workspace(st: store.Store, v: Machine, main: Path, rec: Record) -> Record:
    """作る予定のパスとブランチを記録する。同じ名前があるか、予定の記録だけが残っていて何かできていれば引き継がない。"""
    planned = rec["workspace"]
    if planned is None:
        context = v.context()
        issue = context["issues"][0] if context.get("issues") else 0
        branch = redo_decide.branch_name(issue, v.machine_id, rec["generation"])
        planned = {"path": str(main / places.relpath("worktrees") / branch), "branch": branch}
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
    if rec["created"]:
        _check_workspace(Git(cwd), rec)
        return rec
    main = places.main_dir(cwd)
    rec = _plan_workspace(st, v, main, rec)
    branch = rec["workspace"]["branch"]
    # 取得に失敗したら作らずに止める（取得済みの古い参照から切ると、マージしたばかりの設計が入らない）
    got = run_ndf(_worktree_words(main, "create", branch, "--from", rec["base"], "--require-fetch"), main)
    if got is None or got["status"] != result.OK:
        cause = got["cause"] if got is not None and "cause" in got else None
        kind = cause["kind"] if cause else "unknown"
        why = cause["detail"] if cause else "ndf worktree create の結果を読めない"
        raise Stop(kind, f"作り直し用の作業場所を作れない: {why}")
    if not got["items"][0]["new_branch"]:
        _save_redo(st, v.machine_id, v.rev, {**rec, "workspace": None})
        raise Stop("precondition", f"ブランチ {branch} が既にあったので使わない。中身を確かめて外してから ndf progress next を打つ")
    made = Path(rec["workspace"]["path"])
    start = Git(made).rev_parse("HEAD")
    # 片付けで、同じパスとブランチで作り直された worktree と見分ける
    return _save_redo(st, v.machine_id, v.rev, {**rec, "created": True, "start": start, "identity": worktree_identity(made)})


def note_merged(st: store.Store, v: Machine, rec: Optional[Record], heads_of: Optional[PullsOfHead]) -> list[str]:
    """作り直し用の作業場所でマージのステップが終わったら、そのブランチからベースへマージ済みと GitHub で確かめた PR の番号と、
    GitHub の head の SHA を記録に足す。ステップの載せた PR の番号（`prs.json`）は使わない（承認待ちや停止の番号も残り、
    マージを probe で確かめた経路では載らない）。読めなければ未確認（`unconfirmed`）と記録して警告を返し、今の作業場所へ
    マージする前に読み直す。"""
    if rec is None or not rec["needed"] or not rec["created"] or heads_of is None:
        return []
    try:
        merged = _confirmed_pulls(rec, heads_of)
    except GitHubError as exc:
        _save_redo(st, v.machine_id, v.rev, {**rec, "unconfirmed": True})
        branch = rec["workspace"]["branch"]
        return [f"作り直し用のブランチ {branch} からマージした PR を読めない（今の作業場所へマージする前に読み直す）: {exc}"]
    if merged != rec["merged"] or rec.get("unconfirmed"):
        _save_redo(st, v.machine_id, v.rev, {**rec, "merged": merged, "unconfirmed": False})
    return []


def _confirmed_pulls(rec: Record, heads_of: PullsOfHead) -> list[dict[str, Any]]:
    """記録のマージ済みの PR に、作り直し用のブランチからベースへマージ済みと GitHub で確かめた PR を足した並び。"""
    branch = rec["workspace"]["branch"]
    pulls = heads_of(branch)
    ours = [p for p in pulls if p.merged and not p.cross_repository and (p.head_ref, p.base_ref) == (branch, rec["base"])]
    new = [{"pr": p.number, "head": p.head_sha} for p in ours]
    return [*rec["merged"], *(m for m in new if m not in rec["merged"])]


def _confirm_merged(st: store.Store, v: Machine, rec: Record, heads_of: Optional[PullsOfHead]) -> Record:
    """未確認と記録していれば、移すコミットを決める前にマージ済みの PR を読み直す。読めなければ `Stop`（マージ済みのコミットを
    移し直して衝突させない）。"""
    if not rec.get("unconfirmed"):
        return rec
    branch = rec["workspace"]["branch"]
    if heads_of is None:
        raise Stop("precondition", f"作り直し用のブランチ {branch} からマージした PR を確かめられない（GitHub を読む口が無い）")
    try:
        merged = _confirmed_pulls(rec, heads_of)
    except GitHubError as exc:
        raise Stop("transient", f"作り直し用のブランチ {branch} からマージした PR を読めない: {exc}") from None
    return _save_redo(st, v.machine_id, v.rev, {**rec, "merged": merged, "unconfirmed": False})


# --- 今の作業場所へのマージ --------------------------------------------------------------------------------


def _movable(g: Git, rec: Record, tip: Optional[str], base_commit: str) -> tuple[list[str], list[str]]:
    """作業場所のブランチのコミットのうち、今の作業場所へ移すもの（古い順）と、そのうちのマージコミット。作業場所を作って
    いなければ無し。ブランチの第 1 親をたどるので、マージコミット（作業中にベースをマージして衝突を解いたものなど）も移す。

    ブランチ名からは対象を決めない（同じ名前で作り直された別の作業のコミットを移さない）。`tip` は、NDF が作った作業場所と
    確かめた worktree の HEAD（`_check_workspace`）で、作業場所を作っていなければ None。"""
    if tip is None:
        return [], []
    listed = g.run("rev-list", "--reverse", "--first-parent", "--parents", tip, f"^{rec['start']}", f"^{base_commit}", "^HEAD")
    rows = [line.split() for line in listed.splitlines()]
    commits = redo_decide.commits_to_move([r[0] for r in rows], [m["head"] for m in rec["merged"]], [])
    merges = {r[0] for r in rows if len(r) > 2}
    return commits, [c for c in commits if c in merges]


def _in_progress(g: Git) -> bool:
    return g.commit_or_none("MERGE_HEAD") is not None or g.commit_or_none("CHERRY_PICK_HEAD") is not None


def _unmerged(g: Git) -> list[str]:
    return [p for p in g.run("diff", "--name-only", "-z", "--diff-filter=U").split("\0") if p]


def _pick_words(commit: str, plan: Mapping[str, Any]) -> list[str]:
    """コミットを移す `git cherry-pick` の引数。マージコミットは第 1 親との差分を移す（`-m 1`）。"""
    return ["cherry-pick", "-x", *(["-m", "1"] if commit in plan["merges"] else []), commit]


def _merge_conflict(g: Git, files: Sequence[str], plan: Mapping[str, Any]) -> Stop:
    return Stop(
        "precondition",
        f"今の作業場所へベースのコミット {plan['base_commit']} をマージすると衝突した（{', '.join(files)}）ので、マージを取りやめた。"
        f"{g.cwd} で git merge {plan['base_commit']} を打ち、衝突を解いてコミットしてから ndf progress next を打つ"
        "（作り直し用のブランチのコミットの移しは next が続ける）",
    )


def _pick_conflict(g: Git, files: Sequence[str], commit: str, plan: Mapping[str, Any]) -> Stop:
    return Stop(
        "precondition",
        f"コミット {commit} の cherry-pick が衝突した（{', '.join(files)}）ので、その cherry-pick を取りやめた。それより前のコミットは移し済み。"
        f"{g.cwd} で git {' '.join(_pick_words(commit, plan))} を打ち、衝突を解いて git cherry-pick --continue で終えてから"
        f" ndf progress next を打つ（残りのコミットは next が移す）。{EMPTY_RESOLUTION}",
    )


def _tree_entries(g: Git, commit: str, paths: Sequence[str]) -> dict[str, tuple[str, str]]:
    """`commit` の `paths` の項目（モードとオブジェクト）。無いパスは載らない。パスは文字どおりに読む。"""
    found: dict[str, tuple[str, str]] = {}
    for line in g.run("--literal-pathspecs", "ls-tree", "-z", commit, "--", *paths).split("\0"):
        meta, _, name = line.partition("\t")
        if name:
            mode, _, oid = meta.split()
            found[name] = (mode, oid)
    return found


def _take_base_side(g: Git, files: Sequence[str], design_head: str) -> list[str]:
    """マージの衝突のうち、ブランチ側が開き直しの時点の設計 PR の HEAD と同じファイル（中身・種類・実行権限のモードまで）は
    ベース側を採る。残りを返す。

    比べるのは、衝突の項目の両側が `HEAD` と `MERGE_HEAD` の同じパスの項目であるときだけである。ファイルとディレクトリの衝突では
    git が片側を `<パス>~HEAD` などへ移し、その名前はどのツリーにも無いので、手で解く側に残す。"""
    if g.commit_or_none(design_head) is None:
        return list(files)
    index = git_index.unmerged_entries(g)
    ours, designed, theirs = (_tree_entries(g, c, files) for c in ("HEAD", design_head, "MERGE_HEAD"))
    left = []
    for path in files:
        known = index.get((path, "2")) == ours.get(path) and index.get((path, "3")) == theirs.get(path)
        if not known or ours.get(path) != designed.get(path):
            left.append(path)
        elif path not in theirs:
            g.run("--literal-pathspecs", "rm", "-q", "-f", "--", path)
        else:
            g.run("--literal-pathspecs", "restore", "--source=MERGE_HEAD", "--staged", "--worktree", "--", path)
    return left


def _refuse_overwrite(g: Git, commit: str, since: str) -> None:
    """`since` との分岐点から `commit` までに足すか変えるパスに追跡していないファイル（無視するものを含む）があれば、`commit` のマージも cherry-pick もせずに
    `Stop`。git が守るのは無視しないものだけで、無視するファイルは黙って上書きする（`--no-overwrite-ignore` が効くのは
    fast-forward だけ）。マージでは `since` に `HEAD` を、cherry-pick では `commit` の第 1 親を渡し、操作が書かないパスは調べない。"""
    found = untracked_in_the_way(g, commit, since)
    if found:
        raise Stop(
            "precondition",
            f"{g.cwd} の追跡していないファイル（{', '.join(found[:OVERWRITTEN_SHOWN])}）が {commit} のパスと重なり上書きになるので、"
            "マージも cherry-pick もしない。中身を確かめて移すか消してから ndf progress next を打つ",
        )


def _merge_the_base(g: Git, rec: Record, plan: Mapping[str, Any]) -> None:
    _refuse_overwrite(g, plan["base_commit"], "HEAD")
    done = g.attempt("merge", "--no-edit", "-q", plan["base_commit"])
    if done.returncode == 0:
        return
    files = _unmerged(g)
    if not files:
        raise Stop("precondition", f"{g.cwd} へベースをマージできない: {done.stderr.strip()}")
    left = _take_base_side(g, files, rec["design_head"])
    if left:
        g.run("merge", "--abort")
        raise _merge_conflict(g, left, plan)
    g.run("commit", "--no-edit", "-q")


def _pick_commits(g: Git, plan: Mapping[str, Any]) -> list[str]:
    """記録したコミットを順に `cherry-pick -x` し、結果が空になって飛ばしたもの（内容がベースのマージで入っていた）を返す。
    `cherry-pick -x` が残す元のコミットの行は始める前に 1 回だけ読み、その行があるコミット（移し済み）は飛ばす。"""
    applied = g.log_of(f"{plan['start_head']}..HEAD", "--format=%B")
    empty: list[str] = []
    for commit in plan["commits"]:
        if picked_marker(commit) in applied:
            continue
        _refuse_overwrite(g, commit, f"{commit}^1")
        done = g.attempt(*_pick_words(commit, plan))
        if done.returncode == 0:
            continue
        files = _unmerged(g)
        picking = g.commit_or_none("CHERRY_PICK_HEAD") is not None
        if not files and picking and g.attempt("diff", "--cached", "--quiet").returncode == 0:
            g.run("cherry-pick", "--skip")
            empty.append(commit)
            continue
        if picking:
            g.run("cherry-pick", "--abort")
        if not files:
            raise Stop("precondition", f"{g.cwd} で {commit} を cherry-pick できない: {done.stderr.strip()}")
        raise _pick_conflict(g, files, commit, plan)
    return empty


def take_in(st: store.Store, v: Machine, rec: Record, heads_of: Optional[PullsOfHead] = None) -> Record:
    """ベースを固定して今の作業場所へマージし、マージされていないコミットを移す。使うコミットは始める前に記録し、
    打ち直しは記録を使う。止まれば `Stop`。"""
    g = Git(Path(rec["worktree"]))
    try:
        if _in_progress(g):
            raise Stop(
                "precondition",
                f"{g.cwd} にマージか cherry-pick の途中の状態が残る。git commit か git cherry-pick --continue で終えるか、"
                f"--abort で戻してから ndf progress next を打つ。{EMPTY_RESOLUTION}",
            )
        if g.head_name() != rec["branch"]:
            raise Stop("precondition", f"{g.cwd} がブランチ {rec['branch']} に居ない。戻してから ndf progress next を打つ")
        plan = rec["take_in"]
        if plan is None:
            # 作り直し用の作業場所を確かめられなければ、GitHub の照会・fetch・記録の追記の前に止まる
            tip = _check_workspace(g, rec) if rec["created"] else None
            rec = _confirm_merged(st, v, rec, heads_of)
            fetched = g.fetch_branch(rec["remote"], rec["base"])
            if fetched.returncode != 0:
                raise Stop("transient", f"{rec['remote']} の {rec['base']} の fetch に失敗した: {mask_urls(fetched.stderr.strip())}")
            base_commit = g.rev_parse(f"refs/remotes/{rec['remote']}/{rec['base']}")
            commits, merges = _movable(g, rec, tip, base_commit)
            start_head = rec["picked_from"] if "picked_from" in rec else g.rev_parse("HEAD")
            plan = {"base_commit": base_commit, "commits": commits, "merges": merges, "start_head": start_head}
            rec = _save_redo(st, v.machine_id, v.rev, {**rec, "take_in": plan})
        _merge_the_base(g, rec, plan)
        empty = _pick_commits(g, plan)
    except GitError as exc:
        raise Stop("precondition", f"{rec['worktree']} へマージできない: {exc}") from None
    return _save_redo(st, v.machine_id, v.rev, {**rec, "take_in": {**plan, "empty": empty}, "done": True})


def check_resumed(v: Machine, stage: stages.StageDef, cwd: Path) -> Optional[dict[str, Any]]:
    """実行中の設計の工程の続きを流す前に、使う作業場所を確かめ直す。使えなければ `stopped` の結果。"""
    rec = for_stage(v, stage)
    if rec is None or not rec["needed"] or not rec["created"] or rec["done"]:
        return None
    try:
        _check_workspace(Git(cwd), rec)
    except Stop as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    return None


def discard_workspace(st: store.Store, v: Machine, cwd: Path, rec: Record, wait: bool) -> list[str]:
    """作り直し用の作業場所を `ndf worktree remove` で外し、残ったものを記録して警告で返す。済んでいれば何もしない。

    打ち直しで直る失敗（排他を取れないなど）は何も記録せずに `Stop` し、次の呼び出しがもう一度片付ける。`wait` が偽なら
    メインディレクトリの排他を待たない。"""
    if not rec["needed"] or not rec["created"] or "left" in rec:
        return []
    main = places.main_dir(cwd)
    words = ["remove", model.MACHINE_FLAG, v.machine_id, "--redo", str(rec["redo"]), *([] if wait else ["--no-wait"])]
    got = run_ndf(_worktree_words(main, *words), main)
    if got is None or got["status"] != result.OK:
        why = got["summary"] if got is not None else "ndf worktree remove の結果を読めない"
        kind = causes.kind_of(got.get("cause")) if got is not None else None
        if kind is not None and causes.has(kind) and causes.row(kind).route == "retry":
            raise Stop(kind, f"作り直し用の作業場所 {rec['workspace']['path']} の片付けが未完了: {why}")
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


def _uncleaned(held: Mapping[int, Record]) -> list[Record]:
    """今の作業場所へのマージが済み、作業場所の片付けが残る記録。後の記録へ引き継いだ作業場所は、引き継いだ記録で扱う。"""
    return [r for r in held.values() if r["needed"] and r["created"] and r["done"] and "left" not in r and not stages.taken_over(held, r)]


def return_to_sprint(d: Driving, v: Any, stage: Optional[stages.StageDef] = None, resumed: bool = False) -> Optional[dict[str, Any]]:
    """後ろの工程 `stage` を流す前とスプリントを完了する前（`stage` 無し）に、今の作業場所へマージして片付ける。
    設計の工程では何もしない。止まれば `stopped` の結果。

    実行中の工程の続き（`resumed`）ではマージだけを行い、片付けない（ステップのたびに片付けのコマンドを起動しない）。
    打ち直しで直る片付けの失敗は、後ろの工程を始める前では排他を待たずに警告にして先へ進み、次の工程を始める前か完了の前に片付け直す。
    完了の前は排他を待ち、それでも片付かなければ完了させずに、打ち直す手（`next`）を返す。"""
    if stage is not None and _is_design(stage):
        return None
    held = redo_decide.redo_records(v.events, v.rev)
    rec = current(v)
    try:
        if rec is not None and _due(v, rec):
            held[rec["redo"]] = take_in(d.st, v, rec, d.env.pulls_of_head)
    except Stop as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    if resumed:
        return None
    completing = stage is None
    for old in _uncleaned(held):
        try:
            for text in discard_workspace(d.st, v, d.cwd, old, completing):
                d.warn(text)
        except Stop as exc:
            if completing:
                return result.stopped(TOOL, exc.kind, exc.detail, next=result.command(TOOL, "next", v.machine_id))
            d.warn(f"{exc.detail}（次の工程を始める前か完了の前に片付け直す）")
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
