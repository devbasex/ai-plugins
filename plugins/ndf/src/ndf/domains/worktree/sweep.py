"""片付けのスクリプト（`ndf worktree sweep`。`ndf run` の始めに毎回呼ぶ）: マージ・クローズの後に残ったものを消す（#5766）。

人も AI も消す時期を選ばずに済むよう、マージの後のクリーンアップ（`merged`）と退避先の回収（`trash`）を 1 つにまとめる。

1. ローカルブランチの head の PR を GitHub から 1 回のクエリで読み、消すかを決める（`sweep_decide.verdict`）。
   `ndf run` のブランチ（`tracker.run_issue`）は Issue の状態も 1 回のクエリで読み、閉じたと確かめられなければ PR がマージ済みでも残す（#7857）。
   閉じていれば PR が無くても消す（#6751）。
   メインディレクトリが checkout しているブランチ・リモートの既定ブランチ・今の位置の worktree のブランチは見ない。
   実行中の `ndf run` のブランチは、同じ名前のマージ済みの PR があっても残す（呼び手が渡す `in_use`。#5981）。
   ブランチ戦略の設定が読めれば、ベースブランチ・本番ブランチと、本番に含まれる前のスプリントブランチも残す（`merged.keep_reason`）
2. どこにも push していないコミット（リモートのどの参照にも PR の head にも含まれないもの）があれば、消さずに結果で知らせる。
   消すと決めた `ndf run` のブランチを残したときは、項目に Issue の番号（`issue`）を添える（`kept_issue_items`。#6751）
3. ブランチを checkout した worktree を外す（`merged.remove_worktree`。未コミットの変更があれば残して知らせる・locked は残す・
   追跡していないファイルは退避先へ移し、作り直せる生成物は捨てる）。外せたらブランチを消す（push 済みを確かめたので `-D`。
   結果の `restore` が戻し方）
4. マージせずに閉じた PR のブランチは、リモートのブランチも消す（GitHub の Restore branch で戻せる。リモートの HEAD が PR の head と
   違えば戻せないので残す）
5. 退避元のブランチがリリースに入った退避先を消す（`trash.sweep`。リリースは本番ブランチから届く最新のタグ、タグが無ければ本番ブランチ）
6. 閉じた（マージした・マージせずに閉じた）PR の cross-review の記録のフォルダ（`cross-work` の下の `review-pr-<番号>-logs`）を消す（#6634）。
   開いている PR の分は、止まった後の調べに使えるよう残す
7. 作業場所が無く、ネットワークだけが残った compose の環境を消す（`compose_sweep.remove_networks`。#7678）
"""

from __future__ import annotations

import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Protocol

from ndf.adapters.git import Git, GitError, WorktreeEntry
from ndf.adapters.github import Pull
from ndf.core import places, tracker
from ndf.core.branch_strategy import Strategy
from ndf.domains.worktree import compose_sweep, mainlock, merged, ndf_settings, outcomes, sweep_decide, trash

# 結果の items の kind
BRANCH, REMOTE, TRASH, CROSS_LOGS = "branch", "remote_branch", "trash", "cross_logs"
# cross-review の作業の名前（worktree と記録のフォルダ `<名前>-logs` の名前。保存先は `cross-work`）
REVIEW_NAME = "review-pr-{number}"
REVIEW_LOGS = re.compile(r"review-pr-(\d+)-logs")


class PullReader(Protocol):
    """head のブランチごとの PR を読むもの（`adapters.github.GitHub` が満たす。テストは差し替える）。"""

    def pulls_by_head(self, branches: Iterable[str]) -> dict[str, list[Pull]]: ...

    def pulls(self, numbers: Iterable[int]) -> dict[int, Optional[Pull]]: ...

    def nodes(self, numbers: Iterable[int], node: str, fields: str) -> dict[int, dict]: ...


def review_name(number: int) -> str:
    """PR `number` の cross-review の作業の名前。"""
    return REVIEW_NAME.format(number=number)


def strategy_or_none(main_dir: Path) -> Optional[Strategy]:
    """ブランチ戦略の設定。無い・読めないリポジトリでも片付けは進める（守るのは既定ブランチだけになる）。"""
    try:
        return ndf_settings.strategy(main_dir)
    except ndf_settings.NdfSettingsError:  # noqa: NDF401 ファイル: 設定の無いリポジトリでも、PR の状態だけで片付ける
        return None


def _protected(main: Git, main_dir: Path, cwd: Path, remote: str) -> set[str]:
    """見ないブランチ: メインディレクトリと今の位置の worktree が checkout しているもの、リモートの既定ブランチ。"""
    here = Path(os.path.realpath(cwd))
    names = {
        w.branch
        for w in main.worktrees()
        if os.path.realpath(w.path) == os.path.realpath(main_dir) or here.is_relative_to(os.path.realpath(w.path))
    }
    default = main.remote_default_branch(remote)
    return {n for n in (*names, default) if n}


def _unpushed(main: Git, branch: str, pulls: list[Pull]) -> int:
    """リモートのどの参照にも PR の head にも含まれないコミットの数。"""
    heads = [p.head_sha for p in pulls if p.head_sha and main.commit_or_none(p.head_sha) is not None]
    out = main.run("rev-list", "--count", f"refs/heads/{branch}", "--not", "--remotes", *heads)
    return int(out.strip() or "0")


def _delete_pushed(main: Git, branch: str, rec: merged.Record) -> bool:
    sha = main.rev_parse(f"refs/heads/{branch}")
    done = main.attempt("branch", "-D", branch)
    if done.returncode != 0:
        rec.add(BRANCH, branch, outcomes.KEPT, f"git branch -D が断った: {done.stderr.strip()}")
        return False
    rec.add(BRANCH, branch, outcomes.DELETED, sha=sha, restore=f"git branch {branch} {sha}")
    return True


def _drop_remote(main: Git, remote: str, branch: str, pull: Pull, rec: merged.Record) -> None:
    """閉じた PR のリモートのブランチを消す。HEAD が PR の head と同じときだけ（Restore branch で戻せる）。"""
    try:
        head = main.remote_head(remote, branch)
    except GitError as exc:
        rec.add(REMOTE, branch, outcomes.KEPT, str(exc))
        return
    if head is None:
        return
    if head != pull.head_sha:
        rec.add(REMOTE, branch, outcomes.KEPT, f"HEAD {head[:12]} が PR #{pull.number} の head と違い、Restore branch で戻せない")
        return
    done = main.attempt("push", remote, "--delete", branch)
    if done.returncode != 0:
        rec.add(REMOTE, branch, outcomes.KEPT, f"git push --delete が断った: {done.stderr.strip()}")
        return
    rec.add(REMOTE, branch, outcomes.DELETED, restore=f"PR #{pull.number} の Restore branch")


def closed_on_github(hub: PullReader) -> Callable[[Iterable[int]], set[int]]:
    """GitHub の Issue のうち閉じた番号を返す関数。読めない番号（Issue でない・無い）は閉じたとみなさない。"""
    return lambda numbers: {n for n, node in hub.nodes(numbers, "issue", "state").items() if node.get("state") == "CLOSED"}


def _issue_fields(n: Optional[int], trees: list[WorktreeEntry]) -> dict[str, Any]:
    """残した `ndf run` の作業ブランチの項目に添える Issue の番号 `n` と worktree（`kept_issue_items`）。ほかのブランチは空。"""
    return {"issue": n, "worktrees": [str(w.path) for w in trees]} if n is not None else {}


def _unremoved_reason(items: list[dict[str, Any]]) -> str:
    """worktree を外せずにブランチを残す理由。`items` は外そうとした間に足した項目。"""
    why = "・".join(i["reason"] for i in items if i["result"] == outcomes.KEPT and i.get("reason"))
    return f"worktree を外せなかったため残す（{why}）" if why else "worktree を外せなかったため残す"


def _remove_branch(main: Git, branch: str, pulls: list[Pull], verdict: str, rec: merged.Record, number: Optional[int]) -> None:
    """worktree を外してブランチを消す。`number` は `ndf run` の作業ブランチの Issue の番号（ほかのブランチは None）。"""
    trees = [w for w in main.worktrees() if w.branch == branch]
    issue = _issue_fields(number, trees)
    left = _unpushed(main, branch, pulls)
    if left:
        rec.add(BRANCH, branch, outcomes.KEPT, f"どこにも push していないコミットが {left} 件ある", **issue)
        return
    merge = next((p.merge_sha for p in pulls if p.merged and p.merge_sha), "")
    start = len(rec.items)
    removed = [merged.remove_worktree(main, w, rec, merge) for w in trees]
    if not all(removed):
        rec.add(BRANCH, branch, outcomes.KEPT, _unremoved_reason(rec.items[start:]), **issue)
        return
    if _delete_pushed(main, branch, rec) and verdict == sweep_decide.CLOSED:
        _drop_remote(main, main.remote(), branch, pulls[0], rec)


def _release_ref(main: Git, strategy: Optional[Strategy], remote: str) -> Optional[str]:
    """リリースに入ったかを確かめる先。本番ブランチから届く最新のタグ、無ければ本番ブランチ。本番ブランチが無ければ None。"""
    production = strategy.production if strategy is not None else main.remote_default_branch(remote)
    ref = f"refs/remotes/{remote}/{production}"
    if not production or not main.has_ref(ref):
        return None
    tag = main.attempt("describe", "--tags", "--abbrev=0", ref)
    return tag.stdout.strip() if tag.returncode == 0 and tag.stdout.strip() else ref


def _drop_review_logs(main_dir: Path, hub: PullReader, rec: merged.Record) -> None:
    """閉じた PR の cross-review の記録のフォルダを消す。PR が無い番号は消さない（読めなかったものを閉じたとみなさない）。"""
    base = places.resolve("cross-work", main_dir)
    folders = {int(m[1]): p for p in base.iterdir() if p.is_dir() and (m := REVIEW_LOGS.fullmatch(p.name))} if base.is_dir() else {}
    if not folders:
        return
    for number, pull in hub.pulls(list(folders)).items():
        if pull is not None and pull.state == "closed":
            shutil.rmtree(folders[number], ignore_errors=True)
            rec.add(CROSS_LOGS, folders[number].name, outcomes.REMOVED, f"PR #{number} が閉じた")


def _branch_pulls(
    main: Git, main_dir: Path, hub: PullReader, cwd: Path, remote: str, closed: Optional[Callable[[Iterable[int]], set[int]]]
) -> list[tuple[str, list[Pull], Optional[bool]]]:
    """見るブランチ（`_protected` を除く）ごとの、head の PR（ほかのリポジトリからのものを除く）と、`ndf run` のブランチの Issue が
    閉じているか（ほかのブランチは None）。"""
    skip = _protected(main, main_dir, cwd, remote)
    names = [b for b in main.run("for-each-ref", "--format=%(refname:short)", "refs/heads").split() if b not in skip]
    found = {b: [p for p in pulls if not p.cross_repository] for b, pulls in hub.pulls_by_head(names).items()} if names else {}
    issues = {b: n for b in names if (n := tracker.run_issue(b, main_dir)) is not None}
    if closed is None and tracker.kind_of(main_dir) != tracker.REDMINE:  # チケットの番号で、別物の GitHub の Issue を読まない（#7045）
        closed = closed_on_github(hub)
    shut = closed(issues.values()) if issues and closed is not None else set()
    return [(b, found[b], issues[b] in shut if b in issues else None) for b in names]


def sweep(
    main_dir: Path,
    hub: PullReader,
    in_use: Callable[[str], bool],
    cwd: Optional[Path] = None,
    now: Optional[datetime] = None,
    closed: Optional[Callable[[Iterable[int]], set[int]]] = None,
) -> merged.Record:
    """片付けを行い、記録を返す。`items` の `kept` は、消さずに知らせるもの。
    `closed` は渡した Issue の番号のうち閉じたものを返す（Issue の管理先。無ければ GitHub の Issue を読み、
    管理先が Redmine なら、閉じたかを確かめられないので閉じていないとみなす）。

    `in_use` はブランチを実行中の `ndf run` が使っているか（`run.report.branch_in_use`）。途中で始まった実行も見るよう、消す直前に呼ぶ。"""
    main = Git(main_dir)
    when = now if now is not None else datetime.now(timezone.utc)
    remote, strategy, rec = main.remote(), strategy_or_none(main_dir), merged.Record()
    with mainlock.held(main):
        main.run("worktree", "prune")  # 保存先の消えた worktree を先に片付ける（外す対象に数えない）
        for branch, pulls, issue_closed in _branch_pulls(main, main_dir, hub, cwd if cwd is not None else main_dir, remote, closed):
            states = [sweep_decide.PullState(p.state, p.merged, p.closed_at) for p in pulls]
            verdict = sweep_decide.verdict(states, when, issue_closed)
            if verdict not in sweep_decide.REMOVES or in_use(branch):
                continue
            keep = merged.keep_reason(main, main_dir, branch, strategy, remote) if strategy is not None else None
            if keep is not None:
                rec.add(BRANCH, branch, outcomes.KEPT, keep)
                continue
            _remove_branch(main, branch, pulls, verdict, rec, tracker.run_issue(branch, main_dir))
        ref = _release_ref(main, strategy, remote)
        for name in trash.sweep(main, ref) if ref is not None else []:
            rec.add(TRASH, name, outcomes.REMOVED, f"退避元のブランチが {ref} に入った")
        _drop_review_logs(main_dir, hub, rec)
    rec.items.extend(compose_sweep.remove_networks(main_dir))  # docker を待つ間、排他を持たない
    return rec


def kept_issue_items(rec: merged.Record) -> list[dict[str, Any]]:
    """消すと決めたが、未コミットの変更・push していないコミットなどで残した `ndf run` の作業ブランチの項目（`issue` を持つ）。"""
    return [i for i in rec.items if i["kind"] == BRANCH and i["result"] == outcomes.KEPT and "issue" in i]


def kept_notes(rec: merged.Record) -> list[str]:
    """消さずに残したもの（未コミットの変更・push していないコミットなど）を知らせる文。"""
    return [f"{i['kind']} {i['name']} を残した: {i['reason']}" for i in rec.items if i["result"] == outcomes.KEPT]
