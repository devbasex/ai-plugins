"""作業場所の用意: ブランチの worktree を `<メインディレクトリ>/.worktrees/<ブランチ>` に作る。

起点は `start` を渡せばそれ、無ければスプリントの起点（ブランチ戦略の設定 `.ndf/project.json` の `branch_strategy` の
`Strategy.sprint_start_ref`。`sprint.start` が `base` なら `branches.base`、`production` なら `branches.production`）である。
設定が無い・旧いキーが残る・スキーマに落ちるときは既定ブランチへ倒さずに止める（旧いキーは位置と移行のコマンドを出す）。
設定は書き換えない。課題の worktree はスプリントブランチを `start` に渡して切る。

`state_dir` を渡すと（スプリントの開始）、セクションの全体をその下へスナップショットとして書く（`ndf_settings.write_start_snapshot`）。

- 取得（`git fetch origin`）は作る前に 1 回だけ行う。失敗しても止めず `warnings` に載せる（origin の無い
  リポジトリでもローカルのブランチから切れる）。`require_fetch` を渡すと、起点にするブランチ（と、作るブランチと同じ名前で始まる
  ブランチ）を refspec で指定して 1 回で取得し、起点は今回取得した `refs/remotes/<リモート名>/<起点>` に限る。失敗したら何も
  作らずに止める（開き直した設計の作り直しは、マージしたばかりの設計を含む今のベースから切る必要がある。fetch の refspec を
  絞ったクローンでは、指定の無い fetch が起点を取得しないまま成功する）。hook は取得しない（hook の外で通信する決まり）
- 起点は origin に参照があればそれ、無ければローカルのブランチから切る。どちらにも無ければ作らずに止める
- ブランチが既にあれば、そのブランチを checkout した worktree を作る（新しいブランチを切らない）。ローカルに無く origin に
  あれば（CD が作った版上げのブランチなど）、origin のブランチを追うローカルのブランチを作る（起点から切り直さない）
- 保存先が既にある・ブランチ名として使えないときは作らずに止める。保存先 `.worktrees/` は用意するときに中の `.gitignore` で
  無視させるので、根の `.gitignore` の登録は求めず、書き換えもしない
- worktree の設定があるリポジトリでは、個人設定の無視の行を `.ndf/.gitignore` に用意する。足せなければ警告にして作る
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import Git, mask_urls, tracking_refspec
from ndf.core import places
from ndf.domains.worktree import ndf_settings, repo, setup


class CreateError(Exception):
    """作れない。`kind` は停止理由の表の種類（`invalid`・`precondition`・`refused`・`transient`・`unknown`）。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind


@dataclass(frozen=True)
class Created:
    path: Path
    branch: str
    base: str
    start_ref: str
    new_branch: bool
    warnings: list[str] = field(default_factory=list)
    snapshot: Optional[dict[str, Any]] = None


def start_branch(main_dir: Path) -> str:
    """スプリントの起点（ブランチの名前）。決められなければ `CreateError`（precondition）。"""
    try:
        return ndf_settings.sprint_start(main_dir)
    except ndf_settings.NdfSettingsError as exc:
        raise CreateError("precondition", str(exc)) from exc


def _check_name(git: Git, branch: str) -> None:
    done = git.attempt("check-ref-format", "--branch", branch)
    if done.returncode != 0 or branch.startswith("-"):
        raise CreateError("invalid", f"ブランチ名として使えない: {branch}")


def _check_location(target: Path) -> None:
    if target.exists():
        raise CreateError("refused", f"worktree の保存先が既にある: {target}")


def _target(main_dir: Path, branch: str) -> Path:
    try:
        return repo.worktree_path(main_dir, branch)
    except places.PlaceError as exc:
        raise CreateError(exc.kind, str(exc)) from exc


def _fetch(git: Git, remote: str) -> list[str]:
    done = git.attempt("fetch", "-q", "--", remote)
    return [] if done.returncode == 0 else [f"git fetch {remote} が失敗した（取得済みの参照で続けた）: {done.stderr.strip()}"]


def _fetch_declared(git: Git, remote: str, base: str, branch: str) -> str:
    """ベースブランチを取得して、その追跡参照の完全な名前を返す。取れなければ `CreateError`（transient）。

    同じ 1 回で、作るブランチと同じ名前のリモートのブランチも取る（あれば作り直さない）。末尾の `*` は、そのブランチが
    リモートに無くても fetch を失敗させないためである。
    """
    done = git.fetch(remote, tracking_refspec(remote, base), tracking_refspec(remote, f"{branch}*"))
    if done.returncode != 0:
        why = mask_urls(done.stderr.strip())
        raise CreateError("transient", f"git fetch {remote} で {base} を取得できないので作らない（打ち直す）: {why}")
    return f"refs/remotes/{remote}/{base}"


def _start_ref(git: Git, base: str, remote: str) -> str:
    if git.has_ref(f"refs/remotes/{remote}/{base}"):
        return f"{remote}/{base}"
    if git.has_ref(f"refs/heads/{base}"):
        return base
    raise CreateError("precondition", f"ベースブランチがリモート {remote} にもローカルにも無い: {base}")


def _snapshot(main_dir: Path, state_dir: Optional[Path]) -> Optional[dict[str, Any]]:
    if state_dir is None:
        return None
    try:
        return ndf_settings.write_start_snapshot(main_dir, state_dir)
    except ndf_settings.NdfSettingsError as exc:
        raise CreateError("precondition", str(exc)) from exc
    except OSError as exc:
        raise CreateError("unknown", f"スプリントの開始時のスナップショットを書けない: {exc}") from exc


def create(
    main_dir: Path,
    branch: str,
    start: Optional[str] = None,
    git: Optional[Git] = None,
    state_dir: Optional[Path] = None,
    require_fetch: bool = False,
) -> Created:
    """worktree を作る。git の失敗は `GitError` のまま返す（呼び手が結果 JSON にする）。"""
    g = git if git is not None else Git(main_dir)
    _check_name(g, branch)
    target = _target(main_dir, branch)
    _check_location(target)
    try:
        settings = ndf_settings.load(main_dir)  # 旧いキーの残る worktree の設定では作らない
    except ndf_settings.NdfSettingsError as exc:
        raise CreateError("precondition", str(exc)) from exc
    base = start_branch(main_dir) if start is None else start
    snap = _snapshot(main_dir, state_dir)
    remote = g.remote()
    warnings = [] if settings is None else list(setup.ignore_local(g.cwd or main_dir))
    if require_fetch:
        ref = _fetch_declared(g, remote, base, branch)
    else:
        warnings += _fetch(g, remote)
        ref = _start_ref(g, base, remote)
    if g.has_ref(f"refs/heads/{branch}"):
        g.run("worktree", "add", "-q", str(target), branch)
        return Created(target, branch, base, branch, False, warnings, snap)
    if g.has_ref(f"refs/remotes/{remote}/{branch}"):
        g.run("worktree", "add", "-q", "--track", "-b", branch, str(target), f"{remote}/{branch}")
        return Created(target, branch, base, f"{remote}/{branch}", False, warnings, snap)
    g.run("worktree", "add", "-q", "--no-track", "-b", branch, str(target), ref)
    return Created(target, branch, base, ref, True, warnings, snap)
