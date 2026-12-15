"""マージの後のクリーンアップ: マージ済みの PR のブランチの worktree とローカルブランチを外し、メインディレクトリをマージする。

PR 1 件ごとに、メインディレクトリの排他（`mainlock`）を取ってから次を行う（並列のレーンの間で 1 本ずつ）。

1. PR を GitHub から読む（`adapters.github.GitHub.pulls`）。マージされていなければ何も消さない
2. PR の head がベースブランチか本番ブランチなら何も消さない（`merged_decide.long_lived_keep`。develop から main への
   リリースの PR）。スプリントブランチを残すかを決める（`merged_decide.sprint_keep`）

ベースブランチ・本番ブランチ・リリース方式は、スプリントの開始時のスナップショット（`ndf_settings.write_start_snapshot` が
書いたファイル）があればそれ、無ければ今のブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）から読む。
3. ブランチを checkout した worktree を外す。追跡しているファイルに未コミットの変更があれば外さない。外す前に公開を閉じて
   テスト環境を破棄する（できなければ外さない）。locked の worktree は何も動かさずに残す。追跡していないファイル
   （無視したものを含む。`git worktree remove` は無視したファイルを黙って消す）があれば、先に退避（`trash.evacuate`）
   してから `--force` を付けずに外す。退避できないファイルがあったとき・git が断ったときは外さずに理由を返す
   （git が断ったときは退避したファイルを worktree へ戻す。`trash.restore`）
   （`--force` は戻せない削除で人の承認が要るため、この経路では使わない。C4）
4. ローカルブランチを `git branch -d` で消す（`-D` は使わない。git がマージ済みと認めなければ残して理由を返す）

片付けの前に、メインディレクトリがベースブランチにいれば、`git fetch` で `refs/remotes/<リモート名>/<ベースブランチ>` を
更新してから `git merge --ff-only <リモート名>/<ベースブランチ>` でマージする（`git branch -d` は HEAD に含まれたブランチだけを消す）。
読み手役に読ませた承認資料のコピー（表 ndf-files の reading-materials）は、渡した PR に限らず、閉じた PR のものを消す。渡していない PR の状態は、渡した PR を読むクエリが
100 件に満たない残りの分で読む。読めなかった PR のコピーは残し、次のクリーンアップで確かめる（#4446）。
最後に `git worktree prune` を打ち、worktree の消えた割り当てのテスト環境を回収し（`testenv.reclaim`）、割り当ての無い環境を見回って
片付ける（`compose_sweep.sweep`。#5458）。
`git pull` は使わない（`FETCH_HEAD` をほかのセッションの fetch と取り合い、マージが止まる。#3317）。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Protocol

from ndf import identity
from ndf.adapters.git import Git, WorktreeEntry, picked_marker, same_worktree
from ndf.adapters.github import Pull
from ndf.contracts import facts
from ndf.core import places
from ndf.core.branch_strategy import Strategy
from ndf.domains.worktree import (
    compose_sweep,
    compose_sweep_decide,
    mainlock,
    merged_decide,
    ndf_settings,
    outcomes,
    removal,
    repo,
    testenv,
    trash,
)

# 未コミットの変更を理由に並べるパスの上限
LISTED = 5
# 消してよい承認資料のコピーの名前（<gate>-<PR の番号>.md）。ほかの名前のファイルは NDF が作ったものと扱わない
MATERIAL_COPY = re.compile(r"(?:design|release)-([0-9]+)\.md")


class PullsReader(Protocol):
    """番号ごとの PR を読むもの（`adapters.github.GitHub` が満たす。テストは差し替える）。"""

    repo: str

    def pulls(self, numbers: Iterable[int], spare: Iterable[int] = ()) -> dict[int, Optional[Pull]]: ...

    def pulls_by_head(self, branches: Iterable[str]) -> dict[str, list[Pull]]: ...


@dataclass
class Record:
    """クリーンアップの記録。`items` は 1 件ごとの `{kind, name, result, reason?}`。"""

    items: list[dict[str, Any]] = field(default_factory=list)
    stopped: Optional[str] = None

    def add(self, kind: str, name: str, result: str, reason: str = "", **extra: Any) -> None:
        item: dict[str, Any] = {"kind": kind, "name": name, "result": result, **extra}
        if reason:
            item["reason"] = reason
        self.items.append(item)

    def count(self, kind: str, result: str) -> int:
        return sum(1 for i in self.items if i["kind"] == kind and i["result"] == result)


def remove_worktree(main: Git, item: repo.Worktree, rec: Record, merge: str = "") -> bool:
    """worktree を外す。外せたかを返す。`merge` は PR のマージコミット（退避のジャーナルへ書く）。"""
    if item.path.is_dir():
        dirty = repo.dirty_paths(Git(item.path))
        if dirty:
            names = ", ".join(line[3:] for line in dirty[:LISTED]) + ("…" if len(dirty) > LISTED else "")
            rec.add("worktree", str(item.path), outcomes.KEPT, f"追跡しているファイルに未コミットの変更が {len(dirty)} 件ある（{names}）")
            return False
    if item.locked:  # 公開を閉じる・テスト環境を破棄するより先に見る（locked は何も動かさずに残す）
        rec.add("worktree", str(item.path), outcomes.KEPT, "locked の worktree（git worktree unlock の後に片付ける）")
        return False

    def remove() -> Optional[str]:
        done = main.attempt("worktree", "remove", str(item.path))
        return None if done.returncode == 0 else f"git worktree remove が断った: {done.stderr.strip()}"

    got = removal.remove_evacuating(main, item, merge, remove)
    if got.closed is not None:
        rec.add("worktree", str(item.path), outcomes.KEPT, got.closed)
        return False
    if got.trash_error is not None:
        rec.add("worktree", str(item.path), outcomes.KEPT, f"退避できないため外さない: {got.trash_error}")
        return False
    if got.refused is not None:
        rec.add("worktree", str(item.path), outcomes.KEPT, "。".join(filter(None, [got.refused, got.back])))
        return False
    rec.add("worktree", str(item.path), outcomes.REMOVED, _evacuated_note(got.got))
    return True


def _evacuated_note(got: Optional[trash.Evacuated]) -> str:
    """退避の結果の説明（退避していなければ空。捨てた生成物も添える）。"""
    if got is None:
        return ""
    why = f"退避先 {got.dest}" if got.dest is not None else "退避するものは無かった"
    if got.discarded:
        why += f"（捨てた生成物: {', '.join(got.discarded)}）"
    return why


def _delete_branch(main: Git, branch: str, rec: Record) -> None:
    if not main.has_ref(f"refs/heads/{branch}"):
        rec.add("branch", branch, outcomes.ABSENT)
        return
    sha = main.rev_parse(f"refs/heads/{branch}")
    refused = repo.delete_merged_branch(main, branch)
    if refused is None:
        rec.add("branch", branch, outcomes.DELETED, sha=sha, restore=f"git branch {branch} {sha}")
        return
    why = f"git がマージ済みと認めない（{repo.MANUAL_FORCE}）: {refused}"
    rec.add("branch", branch, outcomes.KEPT, why, sha=sha)


def _clean_branch(main: Git, main_dir: Path, branch: str, rec: Record, merge: str = "") -> None:
    free = True
    for item in main.worktrees():
        if item.branch != branch:
            continue
        if item.path == main_dir:
            rec.add("worktree", str(item.path), outcomes.KEPT, "メインディレクトリがこのブランチを checkout している")
            free = False
            continue
        free = remove_worktree(main, item, rec, merge) and free
    if free:
        _delete_branch(main, branch, rec)


def remove_one(main: Git, branch: str, path: Path, rec: Record, delete_from: Git) -> None:
    """ブランチ `branch` の worktree `path` を外し（未コミットは残す・追跡外は退避・`--force` なし）、`delete_from` の HEAD を
    基準に `git branch -d` でブランチを消す。worktree が無いときは `_delete_branch` に進むので、呼び出し側はブランチを消して
    よいことを先に確かめる。"""
    real = os.path.realpath(path)
    item = next((i for i in main.worktrees() if os.path.realpath(i.path) == real and i.branch == branch), None)
    if item is None or remove_worktree(main, item, rec):
        _delete_branch(delete_from, branch, rec)


def _moved_in(main: Git, redo: Mapping[str, Any]) -> set[str]:
    """今の作業場所のブランチへ移したと確かめられるコミット。`cherry-pick -x` が残す元のコミットの行が、移す先のブランチの
    開始時の HEAD より後のコミットにあるものと、移すと空になった（内容が入っていた）と記録したもの。移し終えていなければ空。"""
    plan = redo["take_in"]
    if plan is None:
        return set()
    text = main.log_of(f"{plan['start_head']}..refs/heads/{redo['branch']}", "--format=%B")
    return {c for c in plan["commits"] if picked_marker(c) in text} | set(plan["empty"])


def _redo_refusal(main: Git, redo: Mapping[str, Any], taken_over: bool) -> Optional[str]:
    """作り直し用の作業場所を消さない理由（消してよければ None）。`mainlock` の中で、外す直前に呼ぶ。

    作業場所を後の開き直しの記録が引き継いでいないことと、この作り直しの今の作業場所へのマージが済んでいることが要る。
    記録のパスがあれば、記録のブランチの worktree で、NDF が作ったときの識別の値（`worktree_identity`）と同じであること。
    ブランチが残るのに worktree が無ければ、そのブランチが NDF の作ったものか（利用者が同じ名前で作り直していないか）を
    確かめられないので消さない。移す先（元の作業場所）の worktree が今も記録のブランチを checkout していて、ブランチの独自の
    コミットがすべて、記録のマージ済みの PR の HEAD までか、移す先のブランチに入っていること。"""
    if not redo.get("needed") or not redo.get("created"):
        return "NDF が作った記録が無い"
    if taken_over:
        return "後の開き直しがこの作業場所を引き継いで使っている"
    if not redo["done"]:
        return "この作り直しのコミットは、まだ今の作業場所へマージし終えていない"
    path, branch = os.path.realpath(redo["workspace"]["path"]), redo["workspace"]["branch"]
    trees = main.worktrees()
    item = next((i for i in trees if os.path.realpath(i.path) == path), None)
    present = item is not None and os.path.lexists(path)
    refused = _workspace_refusal(path, branch, item, present, redo.get("identity"))
    if refused is not None:
        return refused
    if not main.has_ref(f"refs/heads/{branch}"):
        return None if item is None else f"ブランチ {branch} が無いのに worktree {path} がある"
    if not present:
        return f"worktree {path} が無く、ブランチ {branch} が NDF の作ったものと確かめられない。要らなければ中身を確かめて git branch -d {branch}"
    return _commits_refusal(main, redo, trees, branch)


def _workspace_refusal(path: str, branch: str, item: Optional[WorktreeEntry], present: bool, made: Optional[str]) -> Optional[str]:
    """記録のパス `path` の worktree（`item`。無ければ None）がブランチ `branch` のもので、NDF が作ったもの（識別の値 `made`）で
    なければ、その理由。"""
    if (item is None and os.path.lexists(path)) or (item is not None and item.branch != branch):
        return f"記録のパス {path} がブランチ {branch} の worktree でない"
    if present and not same_worktree(Path(path), made):
        return f"記録のパス {path} の worktree は、NDF が作ったものと確かめられない（外した後に作り直されたか、識別の値を読めない）"
    return None


def _commits_refusal(main: Git, redo: Mapping[str, Any], trees: list[WorktreeEntry], branch: str) -> Optional[str]:
    """移す先の作業場所が記録のブランチを checkout していないか、ブランチ `branch` にマージも cherry-pick もしていないコミットがあれば、その理由。"""
    target, into = os.path.realpath(redo["worktree"]), redo["branch"]
    if not any(os.path.realpath(i.path) == target and i.branch == into for i in trees):
        return f"マージする先の作業場所 {target} がブランチ {into} を checkout していない。戻してから打ち直す"
    kept = [m["head"] for m in redo["merged"]]
    outside = [f"^{sha}" for sha in (redo["start"], *kept) if main.commit_or_none(sha) is not None]
    own = main.run("rev-list", "--first-parent", f"refs/heads/{branch}", *outside, f"^refs/heads/{into}").split()
    moved = _moved_in(main, redo)
    left = [c for c in own if c not in moved]
    if left:
        return f"ブランチ {branch} に、マージも cherry-pick もしていないコミットがある（{', '.join(c[:12] for c in left[:LISTED])}）"
    return None


# 作り直しの記録の読み取りの結果（対象の記録, 後の記録がその作業場所を引き継いでいるか）。記録が無ければ None
RedoRead = Optional[tuple[Mapping[str, Any], bool]]


def remove_redo(main: Git, read: Callable[[], RedoRead], wait: bool = True) -> tuple[Record, Optional[Mapping[str, Any]]]:
    """`read` が返す作り直しの記録の作業場所とブランチを外し、クリーンアップの記録と読んだ作り直しの記録（無ければ None で、何もしない）を返す。

    NDF が作り、後の記録が引き継いでおらず、今の作業場所へのマージが済み、全コミットがマージ済みの PR か今の作業場所に入っている
    ときだけ消す。`read` は `mainlock` の中で 1 回だけ呼び、条件を確かめてそのまま外す（待つ間に引き継がれたか作り直された
    worktree を対象にしない）。満たさなければ何も消さず、`stopped` に理由を書く。`wait` が偽なら排他を待たず、
    取れなければすぐに `filelock.Timeout`。"""
    rec = Record()
    with mainlock.held(main, None if wait else 0):
        got = read()
        if got is None:
            return rec, None
        redo, taken_over = got
        rec.stopped = _redo_refusal(main, redo, taken_over)
        if rec.stopped is None:
            remove_one(main, redo["workspace"]["branch"], Path(redo["workspace"]["path"]), rec, Git(Path(redo["worktree"])))
    return rec, redo


def keep_reason(main: Git, main_dir: Path, branch: str, strategy: Strategy, remote: str) -> Optional[str]:
    """ブランチを残す理由（消してよければ `None`）。"""
    keep = merged_decide.long_lived_keep(branch, strategy.base, strategy.production)
    if keep is None:
        contained = repo.contained_in_production(main, branch, strategy.production, remote)
        keep = merged_decide.sprint_keep(branch, strategy, contained, remote, main_dir)
    return keep


def merged_branches(main: Git, main_dir: Path, hub: PullsReader, strategy: Optional[Strategy], remote: str) -> compose_sweep.Landed:
    """渡したブランチのうち、PR がマージ済みで、開いた PR が無く、残す理由（`keep_reason`）の無いものを返す関数。"""

    def pick(branches: Iterable[str]) -> set[str]:
        found = {b: [p for p in pulls if not p.cross_repository] for b, pulls in hub.pulls_by_head(branches).items()}
        done = [b for b, pulls in found.items() if any(p.merged for p in pulls) and all(p.state != "open" for p in pulls)]
        return {b for b in done if strategy is None or keep_reason(main, main_dir, b, strategy, remote) is None}

    return pick


def _one(main: Git, main_dir: Path, pull: Pull, keep: Optional[str], rec: Record) -> None:
    if keep is not None:
        rec.add("branch", pull.head_ref, outcomes.KEPT, keep)
        return
    _clean_branch(main, main_dir, pull.head_ref, rec, pull.merge_sha)


def sync_main(main: Git, base: str, remote: str, rec: Record) -> None:
    """メインディレクトリがベースブランチにいれば fast-forward でマージする。失敗は `rec.stopped` に書く。"""
    skip = merged_decide.pull_skip(repo.current_branch(main), base)
    if skip is not None:
        rec.add("main_dir", str(main.cwd), outcomes.KEPT, skip)
        return
    fetched = main.fetch_branch(remote, base)
    if fetched.returncode != 0:
        rec.add("main_dir", str(main.cwd), outcomes.KEPT, f"git fetch が失敗した（マージしない）: {fetched.stderr.strip()}")
        return
    done = main.merge_ff(f"{remote}/{base}")
    if done.returncode == 0:
        rec.add("main_dir", str(main.cwd), outcomes.PULLED)
        return
    dirty = repo.dirty_paths(main)
    if dirty:
        # 利用者の手元の変更には触れない（stash も checkout もしない）。マージだけを見送る
        rec.add("main_dir", str(main.cwd), outcomes.KEPT, f"未コミットの変更（{len(dirty)} 件）がマージを塞いだためマージしない")
        return
    rec.stopped = f"メインディレクトリの git merge --ff-only {remote}/{base} が失敗: {done.stderr.strip()}"
    rec.add("main_dir", str(main.cwd), outcomes.STOPPED, rec.stopped)


def strategy_of(main_dir: Path, snapshot: Optional[Path]) -> Strategy:
    """開始時のスナップショット（渡したとき）か今の設定のセクション。読めなければ `NdfSettingsError`。"""
    return ndf_settings.read_snapshot(snapshot) if snapshot is not None else ndf_settings.strategy(main_dir)


def _material_copies(repo: str) -> dict[int, list[Path]]:
    """リポジトリ `repo` の承認資料のコピーを PR の番号ごとに返す。

    保存先は表（locations の mvv-state と ndf-files の reading-materials）から引く。このパッケージは、書く側の
    `ndf.domains.records.reading` を読めない（子の表の依存の向き）。
    """
    var = facts.value("locations", "mvv-state", "env")
    base = Path(os.environ[var]) if os.environ.get(var) else identity.load().state_dir / places.relpath("mvv-state")
    pattern = facts.value("ndf-files", "reading-materials", "path")
    found: dict[int, list[Path]] = {}
    for path in sorted((base / pattern.replace("<repo>", repo.replace("/", "__"))).parent.glob("*.md")):
        named = MATERIAL_COPY.fullmatch(path.name)
        if named:
            found.setdefault(int(named.group(1)), []).append(path)
    return found


def _drop_closed_copies(copies: dict[int, list[Path]], pulls: dict[int, Optional[Pull]]) -> None:
    """閉じた PR（マージせずに閉じたものを含む）の承認資料のコピーを消す。開いている PR と読めない番号は残す。"""
    for number, paths in copies.items():
        pull = pulls.get(number)
        if pull is not None and pull.state == "closed":
            for path in paths:
                path.unlink(missing_ok=True)


def after_merge(main_dir: Path, numbers: list[int], hub: PullsReader, snapshot: Optional[Path] = None) -> Record:
    """マージの後のクリーンアップを行い、記録を返す。"""
    main = Git(main_dir)
    decl = ndf_settings.load(main_dir)  # 旧いキーの残る worktree の設定では片付けない
    limit = decl.max_running if decl is not None else None
    strategy = strategy_of(main_dir, snapshot)
    copies = _material_copies(hub.repo)
    pulls = hub.pulls(numbers, spare=copies)
    _drop_closed_copies(copies, pulls)
    rec = Record()
    base = strategy.base
    remote = main.remote()  # エントリポイントで 1 回だけ求める（PR ごとに `git worktree list` を打たない）
    # 先にマージする: `git branch -d` はメインディレクトリの HEAD に含まれたブランチだけを消す
    with mainlock.held(main):
        sync_main(main, base, remote, rec)
    for n in numbers:
        pull = pulls.get(n)
        if pull is None or not pull.merged:
            rec.add("pr", str(n), outcomes.KEPT, "PR が見つからない" if pull is None else "PR がマージされていない")
            continue
        with mainlock.held(main):
            _one(main, main_dir, pull, keep_reason(main, main_dir, pull.head_ref, strategy, remote), rec)
    main.run("worktree", "prune")
    # worktree の消えた割り当てのテスト環境を回収する（排他の外で行う。並列のレーンのクリーンアップを待たせない）
    t = testenv.target(main_dir)
    if t is not None:
        try:
            rec.items.extend({**i, "swept": True} for i in testenv.reclaim(t))
        except testenv.TestenvError as exc:  # worktree とブランチは片付け済み。全体を止めず、回収しなかったことを残す
            rec.add("testenv", "reclaim", outcomes.KEPT, f"回収しなかった: {exc}", swept=True)
    found = compose_sweep.sweep(main_dir, merged_branches(main, main_dir, hub, strategy, remote), compose_sweep.Options(limit, apply=True))
    rec.items.extend(i for i in found if i.get("verdict") != compose_sweep_decide.KEEP)
    return rec
