"""割り当ての無い環境の見回り（`ndf worktree testenv sweep` と `merged` のクリーンアップ。#5458）。

作業場所で直に打った `docker compose run` の環境は割り当て表に載らず、`reap`・`reclaim`・`down` が働かない。compose のラベルの
作業ディレクトリが保存先 `.worktrees/` の下のプロジェクトを探し、判定（`compose_sweep_decide`）に従って止めるか外す。

次のものは対象にしない（結果にも載せない）。

- 作業ディレクトリが 1 つでも `.worktrees/` の外にあるプロジェクト（メインディレクトリの環境・ほかのリポジトリの環境）
- 開発コンテナ（`devcontainer.local_folder` のラベルか、`.devcontainer` の下の作業ディレクトリを持つもの）
- 割り当て表に有効な行のあるプロジェクト（`reap`・`reclaim`・`down` が扱う）

コンテナが 1 つも無く、ネットワークだけが残った環境は `compose_sweep_networks` が受け持つ（#7678）。

外すのはコンテナとネットワークで、ボリュームは求められたときだけ消す。compose の定義は読まない。
"""

from __future__ import annotations

import calendar
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

from ndf import identity
from ndf.adapters.git import Git, GitError, WorktreeEntry
from ndf.adapters.github import GitHubError
from ndf.core import places
from ndf.domains.worktree import allocations, compose_sweep_decide, compose_sweep_networks, container, outcomes
from ndf.domains.worktree.compose_sweep_decide import REASONS, REMOVES, STOPS, TESTING, Facts

ONEOFF_LABEL = "com.docker.compose.oneoff"
DEVCONTAINER_LABEL = "devcontainer.local_folder"
DEVCONTAINER_DIR = ".devcontainer"

# 渡したブランチのうちマージ済みのものを返す関数（`merged.merged_branches`）
Landed = Callable[[Iterable[str]], set[str]]


@dataclass(frozen=True)
class _Row:
    """`docker ps -a` の 1 件。"""

    project: str
    workdir: str
    oneoff: bool
    devcontainer: bool
    running: bool
    cid: str


@dataclass(frozen=True)
class _Env:
    """割り当ての無い環境 1 つ。`place` は作業場所（無ければ `None`）、`shown` は結果に載せる位置。"""

    name: str
    rows: tuple[_Row, ...]
    place: Optional[Path]
    shown: str
    branch: Optional[str]

    @property
    def running(self) -> list[str]:
        return [r.cid for r in self.rows if r.running]


def _containers(shell: container.Shell) -> Optional[list[_Row]]:
    """compose のコンテナ（停止済みを含む）。調べられなければ `None`。"""
    labels = (container.PROJECT_LABEL, container.WORKDIR_LABEL, ONEOFF_LABEL, DEVCONTAINER_LABEL)
    found = shell.compose_rows(*(f'{{{{.Label "{x}"}}}}' for x in labels), "{{.State}}", "{{.ID}}")
    if found is None:
        return None
    return [_Row(p, w, o == "True", bool(d), s in ("running", "restarting", "paused"), c) for p, w, o, d, s, c in found]


def _place(workdir: str, root: str) -> Optional[str]:
    """作業ディレクトリを含む作業場所（`.git` を持つ最も近い親）。`root` の下に無ければ `None`。"""
    at = workdir
    while at != root:
        if os.path.lexists(os.path.join(at, ".git")):
            return at
        at = os.path.dirname(at)
    return None


def _outside(mine: tuple[_Row, ...], workdirs: set[str], root: str, scratch: str) -> bool:
    """worktree の保存先（`root`）の外か NDF の退避先の下にあるか、devcontainer の環境か。"""
    if not all(w.startswith(root + os.sep) and not (w + os.sep).startswith(scratch + os.sep) for w in workdirs):
        return True
    return any(r.devcontainer for r in mine) or any(DEVCONTAINER_DIR in Path(w).parts for w in workdirs)


def _under_locked(workdirs: set[str], trees: dict[str, WorktreeEntry]) -> bool:
    """作業ディレクトリのどれかが locked の worktree の下にあるか。"""
    return any(t.locked and w.is_relative_to(p) for p, t in trees.items() for w in map(Path, workdirs))


def _target_env(name: str, mine: tuple[_Row, ...], place: Optional[str], workdirs: set[str], trees: dict[str, WorktreeEntry]) -> _Env:
    """作業場所 `place`（見つからなければ `None`）の環境 1 つ。位置は作業場所か、無ければ最小の作業ディレクトリ。"""
    tree = trees.get(place) if place is not None else None
    return _Env(name, mine, Path(place) if place is not None else None, place or min(workdirs), tree.branch if tree else None)


def _assigned_projects(main: Git) -> set[str]:
    """割り当て表に有効な行のあるプロジェクトの名前。"""
    return {str(r.get("environment")) for r in allocations.Allocations.of(main).rows() if allocations.active(r)}


def _envs(main: Git, main_dir: Path, rows: list[_Row], assigned: set[str]) -> list[_Env]:
    """対象の環境。作業場所を 1 つに決められないものは、外さない側へ倒して対象にしない。"""
    root = os.path.realpath(places.resolve("worktrees", main_dir))
    scratch = os.path.join(root, identity.FIXED_WORDS["ndf_settings_dir"])
    trees = {os.path.realpath(w.path): w for w in main.worktrees()}
    out = []
    for name in sorted({r.project for r in rows} - assigned):
        mine = tuple(r for r in rows if r.project == name)
        workdirs = {os.path.realpath(r.workdir) if r.workdir else "" for r in mine}
        if _outside(mine, workdirs, root, scratch):
            continue
        found = {_place(w, root) for w in workdirs}
        if len(found) != 1:
            continue
        [place] = found
        if place is None and _under_locked(workdirs, trees):
            continue  # locked の worktree は保存先が見えないだけのことがある
        out.append(_target_env(name, mine, place, workdirs, trees))
    return out


def _started_at(shell: container.Shell, ids: list[str]) -> dict[str, float]:
    """コンテナの ID → 起動した時刻。調べられなければ空。"""
    done = shell.docker_run("inspect", "-f", "{{.Id}} {{.State.StartedAt}}", *ids) if ids else None
    if done is None or done.returncode != 0:
        return {}
    pairs = [line.split() for line in done.stdout.splitlines() if line.strip()]
    return {i: float(calendar.timegm(time.strptime(at[:19], "%Y-%m-%dT%H:%M:%S"))) for i, at in pairs}


def _index_updated(place: Optional[Path]) -> list[float]:
    """作業場所の git の index の更新の時刻（読めなければ空）。"""
    if place is None:
        return []
    try:
        return [(place / Git(place).run("rev-parse", "--git-path", "index").strip()).stat().st_mtime]
    except (GitError, OSError):  # index を読めない作業場所は、コンテナの起動の時刻だけで決める
        return []


def _last_used(env: _Env, started: dict[str, float], now: float) -> float:
    """最後に使った時刻: コンテナの起動と、作業場所の git の index の更新のうち新しい方。どちらも読めなければ今（止めない側）。

    `docker compose run` は動いている DB を起動し直さないので、コンテナの起動だけでは使い続けている環境を古いと取り違える。
    """
    times = [at for cid, at in started.items() if any(cid.startswith(r) for r in env.running)]
    return max([*times, *_index_updated(env.place)], default=now)


def _testing_now(shell: container.Shell, name: str) -> bool:
    """止める・外す直前の確かめ直し（判定の後に始まったテストを止めない）。調べられなければ実行中として扱う。"""
    labels = (f"label={container.PROJECT_LABEL}={name}", f"label={ONEOFF_LABEL}=True")
    done = shell.docker_run("ps", "-q", *(x for label in labels for x in ("--filter", label)))
    return done.returncode != 0 or bool(done.stdout.strip())


def _settle(shell: container.Shell, env: _Env, verdict: str, volumes: bool) -> tuple[str, str]:
    """判定のとおりに止めるか外し、(結果, 理由) を返す。"""
    if _testing_now(shell, env.name):
        return outcomes.KEPT, REASONS[TESTING]
    if verdict in STOPS:
        if shell.docker_run("stop", *env.running).returncode != 0:
            return outcomes.KEPT, f"{REASONS[verdict]}が、止められない"
        return outcomes.STOPPED, REASONS[verdict]
    failed = shell.remove_project(env.name, volumes=volumes)
    if failed:
        return outcomes.KEPT, f"{REASONS[verdict]}が、{'・'.join(failed)}の削除に失敗した"
    return outcomes.RECLAIMED, REASONS[verdict]


@dataclass(frozen=True)
class Options:
    """見回りの指定。`apply` が偽なら見るだけで、何も止めず・外さない（`result` はすべて `kept`）。"""

    limit: Optional[int] = None  # 動かしておく数の上限
    idle: Optional[float] = None  # 使っていないと数える秒（None は判定しない）
    apply: bool = False
    volumes: bool = False  # 外すときにボリュームも消す


def _env_facts(env: _Env, merged: bool, last_used: float) -> Facts:
    """判定（`compose_sweep_decide`）へ渡す、環境 1 つの事実。"""
    testing = any(r.oneoff and r.running for r in env.rows)
    return Facts(env.name, bool(env.running), testing, absent=env.place is None, merged=merged, last_used=last_used)


def _landed_branches(envs: Sequence[_Env], landed: Landed) -> set[str]:
    """環境のブランチのうち、マージ済みのもの。ブランチの分かる環境が無ければ、PR を読まない。"""
    branches = {e.branch for e in envs if e.branch is not None}
    return landed(branches) if branches else set()


def _verdicts(sh: container.Shell, envs: Sequence[_Env], done: set[str], opts: Options) -> dict[str, str]:
    """環境の名前 → 判定。`done` はマージ済みのブランチ。"""
    now = time.time()
    started = _started_at(sh, [cid for e in envs for cid in e.running])
    facts = [_env_facts(e, e.branch in done, _last_used(e, started, now) if e.running else now) for e in envs]
    return compose_sweep_decide.decide(facts, now, opts.idle, opts.limit)


def sweep(main_dir: Path, landed: Landed, opts: Options, shell: Optional[container.Shell] = None) -> list[dict[str, Any]]:
    """見回って 1 件ごとの判定と結果を返す。"""
    sh = shell if shell is not None else container.Shell.from_env()
    if not sh.has_docker():
        return []

    def failed(reason: str) -> dict[str, Any]:
        return {"kind": "testenv", "name": "sweep", "result": outcomes.KEPT, "reason": reason}

    rows = _containers(sh)
    if rows is None:
        return [failed("compose の環境を調べられない（docker ps が失敗した）")]
    main = Git(main_dir)
    assigned = _assigned_projects(main)
    envs = _envs(main, main_dir, rows, assigned)
    items: list[dict[str, Any]] = []
    done: set[str] = set()
    try:
        done = _landed_branches(envs, landed)
    except GitHubError as exc:
        items.append(failed(f"PR の状態を読めないため、マージ済みかを判定しない: {exc}"))
    verdicts = _verdicts(sh, envs, done, opts)
    for e in envs:
        verdict = verdicts[e.name]
        acts = opts.apply and verdict in (*REMOVES, *STOPS)
        got, reason = _settle(sh, e, verdict, opts.volumes) if acts else (outcomes.KEPT, REASONS[verdict])
        items.append({"kind": "testenv", "name": e.name, "worktree": e.shown, "verdict": verdict, "result": got, "reason": reason})
    items.extend(compose_sweep_networks.sweep_networks(sh, main_dir, assigned | {r.project for r in rows}, opts.apply))
    return items


def remove_networks(main_dir: Path) -> list[dict[str, Any]]:
    """作業場所の無い、ネットワークだけが残った環境を消し、消したものと消せなかったものを返す（`ndf worktree sweep` が毎回呼ぶ）。

    オーナーを見分けられないものは、`ndf run` のたびに同じ知らせを繰り返さないよう、ここでは返さない（`sweep` が返す）。"""
    main, sh = Git(main_dir), container.Shell.from_env()
    if compose_sweep_networks.repo_or_none(main) is None or not sh.has_docker():
        return []
    rows = _containers(sh)
    if rows is None:
        return []
    found = compose_sweep_networks.sweep_networks(sh, main_dir, _assigned_projects(main) | {r.project for r in rows}, apply=True)
    return [i for i in found if i.get("verdict") in REMOVES]
