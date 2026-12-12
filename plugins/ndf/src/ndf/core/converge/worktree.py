"""レビュー worktree の登録の確かめ・lock・origin への同期・片付け（#2440・#3106・#3109）。

- 作った直後に `git worktree lock` を掛ける。lock は git の管理情報のファイルで、`/tmp` を共有しない別の環境の
  `git worktree prune` も lock した登録は消さない。lock を掛けられなければ worktree を外して止める
- lock の理由は作業のキー（`ndf <tool> pr<N>`）に、掛けたホストと時刻（`host=<名前> at=<ISO 8601>`）を足したもの。
  `lock_of` はキーを返し、`holder_of` がホストと時刻を返す
- オーナーのいない lock（NDF の lock で、掛けたホストがこのホストで、作業場所のディレクトリが無いもの）は
  `sweep_orphans` が外して登録を片付ける。別のホストの lock は、そのホストの作業場所が見えないだけなので触らない
- 打つ前に、worktree の `.git` が指す管理情報（`HEAD`・`commondir`）があるかを確かめ、無ければ
  `WorktreeUnregistered`（worktree のパスと `.git` が指す先）で止める。「リポジトリを決められない」とは書かない
- 流し直しの初めに、worktree を origin の先頭へ合わせ、送っていない自分のコミットだけを載せ直す。衝突したら
  前の HEAD へ戻す（コミットを失わない）。commit していない変更・送っていないマージのコミット（載せ直すと
  マージで足した変更が消える）・origin の先頭が追跡するパスと重なる未追跡のファイル（ignored を含む。reset で
  上書きされる）があれば、何も変えずに止める
- 片付けは、lock の理由が NDF の作業のものだけを unlock してから強制で外す。利用者の lock は外さない。lock の無い
  worktree は NDF が作ったと確かめられないので強制せずに外し、変更が残っていれば外さずに理由を返す

関数は作業の名前（`tool`。`cross-review`・`cross-refactoring`）を受け、cross 系の作業が同じ部品を使う。
"""

from __future__ import annotations

import dataclasses
import re
import shlex
import socket
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple, Optional, TypeVar

from ndf import identity
from ndf.adapters import git, git_index, git_merge
from ndf.adapters.git_untracked import tracked_files as tracked_files
from ndf.adapters.git_untracked import merge_preview, untracked_in_the_way

T = TypeVar("T")

# lock の理由の前置き（NDF が掛けた lock だけを片付けで外す）
LOCK_PREFIX = f"{identity.FIXED_WORDS['entrypoint']} "
# lock の理由（例: `ndf cross-review pr3101`）
LOCK_REASON = LOCK_PREFIX + "{tool} pr{pr}"
# lock の理由の末尾のオーナー（掛けたホストと時刻）
_HOLDER = re.compile(r" host=(?P<host>\S+) at=(?P<at>\S+)$")
# worktree の `.git` ファイルの 1 行
_GITDIR = re.compile(r"^gitdir:\s*(?P<path>.+?)\s*$", re.MULTILINE)
# 管理情報にあるはずのファイル（消えた登録は `ndf/state` などの残りだけになる。#3109）
_ADMIN_FILES = ("HEAD", "commondir")


class WorktreeUnregistered(Exception):
    """worktree の管理情報が無い（別の環境の prune・片付けで消えた）。"""

    def __init__(self, worktree: Path, points_to: Optional[Path]):
        self.worktree = worktree
        self.points_to = points_to
        where = f"、.git が指す {points_to}" if points_to is not None else "、.git が無いか読めない"
        super().__init__(f"worktree の管理情報が無い（{worktree}{where}）")


class LockFailed(Exception):
    """lock を掛けられず、作ったばかりの worktree を外した（外せなければその理由も持つ）。"""


class SyncRefused(Exception):
    """origin へ合わせると worktree の変更・コミット・ファイルを失うので合わせない。"""


class Registration(NamedTuple):
    """worktree と、その管理情報のディレクトリ。"""

    worktree: Path
    gitdir: Path


class SyncResult(NamedTuple):
    """同期の前後の HEAD・載せ直したコミットの数・衝突したファイル（衝突したら `after` は `before`）・取得した PR の
    ブランチの先頭（未送信のコミットを載せ直す前。PR の内容そのものを見るときに使う）・同じ取得で得たベースの先頭のコミット
    （ベースを取らなければ空）。"""

    before: str
    after: str
    replayed: int
    conflicts: tuple[str, ...]
    remote: str
    base: str = ""


class Base(NamedTuple):
    """引数 `--base` から決めたベース。`branch` は MVV を読むブランチ、`commit` は `--base` が指すコミット（ブランチなら None）。"""

    branch: str
    commit: Optional[str]


class Release(NamedTuple):
    """片付けの結果。外さなかったときは理由を持つ。"""

    removed: bool
    reason: Optional[str]


def conflict_detail(synced: SyncResult) -> str:
    """同期で衝突したときの説明（前の HEAD へ戻したことと衝突したファイル）。"""
    return f"自分の未送信のコミットが origin の先頭と衝突したので {synced.before} へ戻した: {', '.join(synced.conflicts)}"


class Holder(NamedTuple):
    """lock の理由を分けたもの。`key` は作業のキー、`host`・`at` は掛けたホストと時刻（オーナーの無い旧い形では None）。"""

    key: str
    host: Optional[str]
    at: Optional[str]


def lock_reason(tool: str, pr: int) -> str:
    """作業のキー（lock の理由からオーナーを除いたもの）。"""
    return LOCK_REASON.format(tool=tool, pr=pr)


def held_reason(tool: str, pr: int, host: Optional[str] = None, at: Optional[str] = None) -> str:
    """lock に書く理由。キーの後ろに、掛けたホスト（既定はこのホスト）と時刻（既定は今の UTC）を足す。"""
    who = host if host is not None else socket.gethostname()
    when = at if at is not None else datetime.now(UTC).isoformat(timespec="seconds")
    return f"{lock_reason(tool, pr)} host={who} at={when}"


def parse_holder(text: str) -> Holder:
    """lock の理由をキーとオーナーへ分ける。オーナーの無い理由は、全体をキーにしてホストと時刻を None にする。"""
    m = _HOLDER.search(text)
    if m is None:
        return Holder(text, None, None)
    return Holder(text[: m.start()], m.group("host"), m.group("at"))


def _gitdir_of(worktree: Path, dotgit: Path) -> Optional[Path]:
    try:
        text = dotgit.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):  # noqa: NDF401 ファイル: .git が無い・読めないのは登録が無いマーカー
        return None
    m = _GITDIR.search(text)
    if m is None:
        return None
    path = Path(m.group("path"))
    return path if path.is_absolute() else (worktree / path).resolve()


def registration(worktree: Path) -> Registration:
    """worktree の管理情報を確かめる。無ければ `WorktreeUnregistered`。主の worktree（`.git` がディレクトリ）はそのまま。"""
    dotgit = worktree / ".git"
    if dotgit.is_dir():
        return Registration(worktree, dotgit)
    gitdir = _gitdir_of(worktree, dotgit)
    if gitdir is None or not all((gitdir / name).is_file() for name in _ADMIN_FILES):
        raise WorktreeUnregistered(worktree, gitdir)
    return Registration(worktree, gitdir)


def lock_review_worktree(repo: git.Git, worktree: Path, tool: str, pr: int) -> str:
    """作ったばかりの worktree に lock を掛け、理由を返す。掛けられなければ worktree を外して `LockFailed`。"""
    reason = lock_reason(tool, pr)
    try:
        repo.run("worktree", "lock", "--reason", held_reason(tool, pr), str(worktree))
    except git.GitError as exc:
        try:
            repo.run("worktree", "remove", "--force", str(worktree))
        except git.GitError as again:
            raise LockFailed(f"lock を掛けられず（{exc}）、worktree も外せない（{again}）: {worktree}") from None
        raise LockFailed(f"lock を掛けられないので worktree を外した（lock の無いまま作業を始めない）: {exc}") from None
    return reason


def _blocks(porcelain: str) -> list[dict[str, str]]:
    """`git worktree list --porcelain` を 1 件 1 辞書（キーは行の先頭の語、値は残り）にする。"""
    out: list[dict[str, str]] = []
    for block in porcelain.strip().split("\n\n"):
        entry: dict[str, str] = {}
        for line in block.splitlines():
            key, _, value = line.partition(" ")
            entry[key] = value
        if entry:
            out.append(entry)
    return out


def _raw_lock(repo: git.Git, worktree: Path) -> Optional[str]:
    """worktree の lock の理由をそのまま。lock されていなければ None、理由の無い lock は空の文字列。"""
    target = worktree.resolve()
    for entry in _blocks(repo.run("worktree", "list", "--porcelain")):
        if "worktree" in entry and Path(entry["worktree"]).resolve() == target:
            return entry["locked"] if "locked" in entry else None
    return None


def lock_of(repo: git.Git, worktree: Path) -> Optional[str]:
    """worktree の lock のキー（理由からオーナーを除いたもの）。lock されていなければ None、理由の無い lock は空の文字列。"""
    raw = _raw_lock(repo, worktree)
    return parse_holder(raw).key if raw is not None else None


def holder_of(repo: git.Git, worktree: Path) -> Optional[Holder]:
    """worktree の lock のキーとオーナー。lock されていなければ None。"""
    raw = _raw_lock(repo, worktree)
    return parse_holder(raw) if raw is not None else None


def orphans(porcelain: str, host: str) -> list[Path]:
    """`git worktree list --porcelain` から、オーナーのいない NDF の lock の worktree（このホストが掛け、ディレクトリが無い）。"""
    found: list[Path] = []
    for entry in _blocks(porcelain):
        if "worktree" not in entry or "locked" not in entry:
            continue
        held = parse_holder(entry["locked"])
        if held.key.startswith(LOCK_PREFIX) and held.host == host and not Path(entry["worktree"]).exists():
            found.append(Path(entry["worktree"]))
    return found


def sweep_orphans(repo: git.Git, host: Optional[str] = None) -> list[Path]:
    """オーナーのいない NDF の lock を外して登録を片付け、片付けた worktree を返す。別のホスト・利用者の lock は触らない。"""
    found = orphans(repo.run("worktree", "list", "--porcelain"), host if host is not None else socket.gethostname())
    for path in found:
        repo.run("worktree", "unlock", str(path))
        repo.run("worktree", "remove", "--force", str(path))
    return found


def resumable(worktree: Path) -> bool:
    """再開の前の確かめ。作業場所のディレクトリが無ければ偽（作り直す）。在って登録が消えていれば `WorktreeUnregistered`。"""
    if not worktree.exists():
        return False
    registration(worktree)
    return True


def release(repo: git.Git, worktree: Path) -> Release:
    """NDF の lock なら外してから worktree を外す。利用者の lock（理由が NDF の前置きでない）は外さずに理由を返す。"""
    reason = lock_of(repo, worktree)
    if reason is None:
        # NDF が作ったと確かめられない。強制せずに外し、利用者の変更が残れば git が拒むのでそのまま返す
        try:
            repo.run("worktree", "remove", str(worktree))
        except git.GitError as exc:
            return Release(False, f"NDF の lock が無く、変更が残るので強制では外さない: {exc}")
        return Release(True, None)
    if not reason.startswith(LOCK_PREFIX):
        return Release(False, f"利用者の lock なので外さない（理由: {reason or '無し'}）")
    repo.run("worktree", "unlock", str(worktree))
    repo.run("worktree", "remove", "--force", str(worktree))
    return Release(True, None)


def detach_clean(g: git.Git, commit: str) -> None:
    """作業場所 `g` を `commit` へ切り離して合わせ、追跡されていないファイルを消す。"""
    g.run("checkout", "-q", "--detach", "--force", commit)
    g.run("clean", "-q", "-fd")


def conflicted_files(g: git.Git) -> tuple[str, ...]:
    """衝突して統合できていないファイル（`-z` で区切るので空白・改行を含むパスも割らない）。"""
    return tuple(p for p in g.run("diff", "--name-only", "-z", "--diff-filter=U").split("\0") if p)


def fetch_head(g: git.Git, head_branch: str, remote: Optional[str] = None, base_branch: Optional[str] = None) -> str:
    """リモート名のリモートの PR のブランチを取り、その先頭のコミットを返す。`remote` を省けば `g.remote()`。

    `base_branch` があれば同じ 1 回の取得でベースのリモート追跡参照も新しくする。どちらかを取れなければ `GitError`。
    """
    return fetch_tips(g, head_branch, remote, base_branch)[0]


def fetch_tips(g: git.Git, head_branch: str, remote: Optional[str], base_branch: Optional[str]) -> tuple[str, str]:
    """`fetch_head` の取得を打ち、PR のブランチとベースの先頭のコミットを返す（ベースを取らなければ空）。"""
    remote = remote if remote is not None else g.remote()
    branches = dict.fromkeys(b for b in (head_branch, base_branch) if b is not None)
    g.run("fetch", "--", remote, *(f"+refs/heads/{b}:refs/remotes/{remote}/{b}" for b in branches))
    tips = dict(zip(branches, g.commits_of(*(f"refs/remotes/{remote}/{b}" for b in branches)), strict=True))
    return tips[head_branch], tips[base_branch] if base_branch is not None else ""


def base_branch(base: str, remote: str) -> str:
    """引数 `--base` の値から先頭の `<remote>/` を 1 回だけ除いたブランチ名（`fetch_base` がまず取得を試みる名前）。"""
    return base.removeprefix(f"{remote}/")


def fetch_base(g: git.Git, base: str, remote: str, fetch: Callable[[str], T], target: Callable[[], str]) -> tuple[T, Base]:
    """引数 `--base` の値 `base` からベースブランチを決めて `fetch` へ渡し、その結果と決めたベースを返す。

    `base` がブランチ（`<リモート>/<ブランチ>` の形も受ける）なら、そのブランチを取得する。コミット（SHA・短縮した SHA・タグなど）
    なら、PR のマージ先のブランチ（`target`）を取得する。渡されたコミットは PR のブランチの途中のことがあり、そこから MVV を読むと、
    PR が自分で書き換えた MVV で自分を確かめることになる。完全な SHA でなければブランチとして取得し、取得できずに手元でブランチで
    ないコミットを指すときだけコミットとして扱う（ブランチ名の起動で Git を余計に打たない）。
    """
    commit = base if git.FULL_SHA.match(base) else None
    if commit is None:
        branch = base_branch(base, remote)
        try:
            return fetch(branch), Base(branch, None)
        except git.GitError:
            commit = g.commit_named(base)
            if commit is None:
                raise
    branch = target()
    return fetch(branch), Base(branch, commit)


def own_commits(g: git.Git, remote: str, head: str) -> list[str]:
    """`head` にあって `remote` に無い自分のコミット（古い順。同じ変更を持つコミットとマージを除く）。"""
    return g.run("rev-list", "--reverse", "--no-merges", "--cherry-pick", "--right-only", f"{remote}...{head}").split()


def _refuse_lossy_sync(g: git.Git, tip: str, before: str) -> None:
    """合わせると失うもの（送っていないマージのコミット・上書きされる未追跡のファイル）があれば `SyncRefused`。"""
    merges = g.run("rev-list", "--merges", f"{tip}..{before}").split()
    if merges:
        raise SyncRefused(
            f"送っていないマージのコミットがあり、載せ直すとマージで足した変更が消える。送ってから流し直す: {', '.join(merges)}"
        )
    clashing = untracked_in_the_way(g, tip)
    if clashing:
        raise SyncRefused(
            f"未追跡のファイルが origin の先頭の追跡するパスと重なり、合わせると上書きされる。移してから流し直す: {', '.join(clashing)}"
        )


def dirty_tracked(g: git.Git) -> list[str]:
    """追跡ファイルのうち commit していない変更があるパスの一覧（`git status --porcelain` の順）。"""
    return [line[3:] for line in g.run("status", "--porcelain", "--untracked-files=no").splitlines() if line.strip()]


def refuse_dirty(g: git.Git) -> None:
    """追跡ファイルに commit していない変更があれば `SyncRefused`。"""
    if dirty_tracked(g):
        raise SyncRefused("worktree に commit していない変更がある。commit してから流し直す")


def sync_worktree(g: git.Git, head_branch: str, remote: Optional[str] = None, base_branch: Optional[str] = None) -> SyncResult:
    """worktree を origin の先頭へ合わせ、送っていない自分のコミットだけを載せ直す（#2440）。失うものがあれば何も変えずに `SyncRefused`。

    `base_branch` があれば同じ 1 回の取得でベースも取り、その先頭のコミットを `base` に返す。
    """
    refuse_dirty(g)
    tip, base = fetch_tips(g, head_branch, remote, base_branch)
    return sync_fetched(g, tip, base)


def sync_fetched(g: git.Git, tip: str, base: str = "") -> SyncResult:
    """取得済みの先頭 `tip` へ合わせ、送っていない自分のコミットを載せ直す。取得はしない（#4566。`sync_worktree` の後半）。

    失うものがあれば何も変えずに `SyncRefused`。衝突したら前の HEAD へ戻して衝突したファイルを返す。
    """
    before = g.rev_parse("HEAD")
    _refuse_lossy_sync(g, tip, before)
    own = own_commits(g, tip, before)
    g.run("reset", "--hard", tip)
    if not own:
        return SyncResult(before, tip, 0, (), tip, base)
    picked = g.runner(["cherry-pick", *own], g.cwd)
    if picked.returncode == 0:
        return SyncResult(before, g.rev_parse("HEAD"), len(own), (), tip, base)
    conflicts = conflicted_files(g)
    g.run("cherry-pick", "--abort")
    g.run("reset", "--hard", before)
    if not conflicts:
        # 空になったコミットなど、衝突のファイル無しで載せ直せなかった。origin へ合っていないので成功とは返さない
        raise SyncRefused(f"自分の未送信のコミットを origin の先頭へ載せ直せないので {before} へ戻した: {picked.stderr.strip()}")
    return SyncResult(before, before, 0, conflicts, tip, base)


class Merged(NamedTuple):
    """`merge_in` の結果。`conflicts` が空でなければ衝突と `MERGE_HEAD` が作業場所に残る（解いてコミットすれば続く）。"""

    before: str
    after: str
    source: str
    conflicts: tuple[str, ...]


# 解き終えていない操作が残す git ref（`in_progress` が探す順）
_OPERATION_HEADS = (git.MERGE_HEAD, "REVERT_HEAD", "CHERRY_PICK_HEAD")
# 解き終えていない操作が worktree の管理情報に残すディレクトリ。`edit`・`break` で止まった rebase と、複数のコミットの途中の
# cherry-pick・revert は、上の git ref が無いことがある
_OPERATION_DIRS = ("rebase-merge", "rebase-apply", "sequencer")
# 利用者の Git の設定（`merge.ff`・`merge.log`・`pull.twohead`）によらず、同じ履歴から同じ結果にする `git merge` の引数。
# fast-forward では、前の確かめの後に置かれた ignored のファイルも git 自身に守らせる
_MERGE_OPTIONS = ("--ff", "--no-squash", "--no-log", "--strategy=ort", "--no-overwrite-ignore")
# ブランチの `mergeOptions` のうち残す、マージ元の署名を検証する引数（後に書いたほうが効く）
_SIGNATURE_OPTIONS = ("--verify-signatures", "--no-verify-signatures")
# git の標準エラーの決まった文と、結果に書く失敗の種類。標準エラーは hook などの出力を含みうるので、種類を選ぶためだけに読む
_REFUSALS = (
    ("GPG signature", "マージ元のコミットの署名を検証できない。署名を必須にした設定か、マージ元の署名を確かめる"),
    ("unrelated histories", "共通の履歴が無い"),
    ("would be overwritten", "作業場所のファイルが上書きされる。移すかコミットする"),
    (".lock': File exists", "ほかの git が作業場所を使っているか、ロックのファイルが残っている"),
    ("ref updates aborted by hook", "git ref の更新を hook が拒んだ"),
    # git 2.5x 以降の文
    ("aborted by the reference-transaction hook", "git ref の更新を hook が拒んだ"),
    ("unable to create file", "作業場所へ書き込めない"),
    ("unable to unlink", "作業場所へ書き込めない"),
    ("Permission denied", "作業場所へ書き込めない"),
    ("No space left", "作業場所へ書き込めない"),
)


def _refusal_reason(stderr: str, otherwise: str) -> str:
    """git の標準エラーから選んだ失敗の種類。決まった文が無ければ `otherwise`。"""
    return next((why for mark, why in _REFUSALS if mark in stderr), otherwise)


def in_progress(g: git.Git) -> Optional[str]:
    """作業場所に残る途中の操作の、git ref（`MERGE_HEAD` など）か管理情報のディレクトリ（`rebase-merge` など）の名前。無ければ None。

    git が解決した管理情報（`git.repo_roots`）のファイルを見るので、サブディレクトリからも読め、git の起動は 1 回で済む。
    """
    gitdir = git.repo_roots(g.workdir()).git_dir
    if (gitdir / "reftable").is_dir():
        # reftable の形式では `REVERT_HEAD`・`CHERRY_PICK_HEAD` がファイルにならないので、git に 1 回で尋ねる
        missing = g.missing_objects(_OPERATION_HEADS)
        heads = [name for name in _OPERATION_HEADS if name not in missing]
    else:
        heads = [name for name in _OPERATION_HEADS if (gitdir / name).is_file()]
    return next((name for name in (*heads, *_OPERATION_DIRS) if name in heads or (gitdir / name).is_dir()), None)


def _head_including(g: git.Git, source: str) -> Optional[str]:
    """HEAD が `source` を含めば HEAD の SHA、含まなければ None（`source` は完全な SHA）。"""
    after, *parents = g.run("rev-parse", "HEAD", "HEAD^@").split()
    return after if source in (after, *parents) or g.is_ancestor(source, after) else None


def _branch_merge_options(g: git.Git) -> tuple[list[str], list[str]]:
    """今のブランチの `mergeOptions` をこの起動だけ空にする `-c` の引数と、残す署名の検証の引数。設定が無ければどちらも空。

    `--no-commit`・`--edit`・`-X` などは引数で打ち消せないものがあるので丸ごと空にし、安全のための署名の検証だけを渡し直す。
    """
    found = g.attempt("config", "-z", "--get-regexp", r"^branch\..*\.mergeoptions$")
    if found.returncode == 1:
        return [], []
    if found.returncode != 0:
        raise SyncRefused(f"ブランチの mergeOptions の設定を読めない（git の終了コード {found.returncode}）")
    values = dict(entry.partition("\n")[::2] for entry in found.stdout.split("\0") if entry)
    branch = g.run("rev-parse", "--symbolic-full-name", "HEAD").strip().removeprefix(git.HEADS)
    key = f"branch.{branch}.mergeoptions"
    if key not in values:
        return [], []
    try:
        words = shlex.split(values[key])
    except ValueError:
        raise SyncRefused(f"設定 {key} の引用符が閉じていない。直してから再び実行する") from None
    # git は引数の名前の短縮を受ける。`--verify` と `--no-verify` は hook の引数なので、その先まで書いたものだけを読む
    kept = [full for word in words for full in _SIGNATURE_OPTIONS if full.startswith(word) and "verify-" in word]
    return ["-c", f"{key}="], kept[-1:]


def _foreseen_conflicts(g: git.Git, source: str) -> tuple[str, ...]:
    """`source` をマージすると衝突するファイル。求められなければ空（衝突を解き終えたとは言えないので、マージを取り消す側へ進む）。"""
    try:
        return git_merge.merged_tree(g, "HEAD", source)[1]
    except git.GitError:  # 求められなければコミットせずに取り消す
        return ()


def _undo_merge(g: git.Git, before: str, source: str, merging: bool) -> bool:
    """失敗したマージが書いた変更を戻し、打つ前の作業場所になったか。git の出力は hook の出力を含みうるので、例外にせず捨てる。

    fast-forward は作業場所を書き換えた後に HEAD を進めるので、HEAD の更新を拒まれると `MERGE_HEAD` の無いまま変更が残る。
    `merge --abort` も git ref を更新するので、同じ hook に拒まれる。どちらも、git ref を動かさず利用者の変更を上書きしない
    `read-tree -m -u` で、書き込んだツリーから `before` へ戻し、マージの途中の状態は `merge --quit` で消す。
    """
    if not merging and not dirty_tracked(g):
        return True
    written = g.attempt("write-tree").stdout.strip() if merging else source
    if not written or g.attempt("read-tree", "-m", "-u", written, before).returncode != 0:
        return False
    return not merging or g.attempt("merge", "--quit").returncode == 0


def merge_in(g: git.Git, commit: str, subject: str) -> Merged:
    """作業場所の HEAD に `commit` を含める（含み済みなら何もしない。fast-forward できればマージのコミットを作らない）。

    事前条件は、追跡ファイルに未コミットの変更が無く、途中の操作が無いこと（満たさなければ `SyncRefused`）。マージした結果で
    上書きされる未追跡のファイルがあるか、衝突の無い失敗なら、何も変えずに `SyncRefused`。衝突したら `MERGE_HEAD` を残して衝突した
    ファイルを返す。衝突を git がすべて解いてステージした（`rerere.autoupdate`）ときは、コミットして続ける。
    失敗の文には、hook と外部のマージドライバーの出力を載せず、失敗の種類と終了コードを書く。
    """
    refuse_dirty(g)
    if (pending := in_progress(g)) is not None:
        raise SyncRefused(f"解き終えていない操作（{pending}）がある。解いてから再び実行する")
    # 未追跡のファイルの一覧は起動した場所の下だけになるので、最上位で起動する
    g = dataclasses.replace(g, cwd=git.repo_roots(g.workdir()).top)
    before, source = g.commits_of("HEAD", commit)
    if g.is_ancestor(source, before):
        return Merged(before, before, source, ())
    try:
        clashing, foreseen = merge_preview(g, source)
    except git.GitError as exc:
        why = _refusal_reason(str(exc), "外部のマージドライバーの失敗か、git が 2.38 より古い")
        raise SyncRefused(f"{source} をマージした結果を前もって求められない（{why}。git の終了コード {exc.returncode}）") from None
    if clashing:
        raise SyncRefused(
            f"未追跡のファイルがマージした結果の書き込むパスと重なり、上書きされる。移してから再び実行する: {', '.join(clashing)}"
        )
    cleared, kept = _branch_merge_options(g)
    # `-m` があるので git はエディターを開かない
    done = g.attempt(*cleared, "merge", *_MERGE_OPTIONS, *kept, "-m", subject, source)
    merging = False
    if done.returncode != 0:
        if conflicts := conflicted_files(g):
            return Merged(before, before, source, conflicts)
        merging = g.commit_or_none(git.MERGE_HEAD) is not None
        # 衝突したのに統合できていないファイルが無ければ、`rerere.autoupdate` が解き終えている。衝突しないマージなら hook などの失敗である
        if merging and (foreseen if foreseen is not None else _foreseen_conflicts(g, source)):
            done = g.attempt("commit", "-q", "-m", subject)
    if done.returncode == 0 and (after := _head_including(g, source)) is not None:
        return Merged(before, after, source, ())
    raise _merge_refused(g, before, source, merging, done)


def _merge_refused(g: git.Git, before: str, source: str, merging: bool, done: git.Completed) -> SyncRefused:
    """衝突の無い失敗の後始末をし、失敗の種類と終了コードを書いた `SyncRefused` を返す。"""
    if merging:
        why = "マージのコミットを作れない。hook の拒否か、作者・署名の設定の誤り"
    else:
        why = _refusal_reason(done.stderr, "理由を判別できない。マージ元の署名の検証・作業場所への書き込み・ほかの git の実行を確かめる")
    left = "" if _undo_merge(g, before, source, merging) else "。途中の変更を戻せず作業場所に残っている。git status で確かめて戻す"
    return SyncRefused(f"{source} をマージできない（衝突のファイルは無い。{why}。git の終了コード {done.returncode}）{left}")


def save_ref(g: git.Git, name: str, commit: str) -> None:
    """無い名前の git ref を `commit` に作る（既にあれば上書きせず `SyncRefused`）。シンボリック参照はたどらない。"""
    # git 2.43 の `update-ref --no-deref` は、指す先の無いシンボリック参照を「無い」とみなして上書きするので、先に確かめる
    done = g.attempt("symbolic-ref", "--quiet", name)
    if done.returncode == 1:
        done = g.attempt(git_index.UPDATE_REF, "--no-deref", name, commit, "")
        if done.returncode == 0:
            return
    # hook（reference-transaction）の出力は秘密を含みうるので載せない
    raise SyncRefused(f"git ref {name} を作れない（同じ名前があるか、書き込めない。git の終了コード {done.returncode}）")


def refs_under(g: git.Git, prefix: str) -> list[tuple[str, str]]:
    """`prefix` の下の git ref の (名前, SHA)。"""
    rows = g.run("for-each-ref", "--format=%(refname) %(objectname)", prefix).splitlines()
    return [(name, sha) for name, _, sha in (row.partition(" ") for row in rows)]


def delete_ref(g: git.Git, name: str, sha: str) -> bool:
    """指す先が `sha` のままなら git ref を消して真。変わっていた・消せなければ偽。シンボリック参照はたどらず、指す先のブランチを消さない。

    git は空文字と全ゼロの `sha` を「比べない」と読むので、完全な SHA でなければ git を起動せずに偽を返す。
    """
    if not git.FULL_SHA.fullmatch(sha) or not sha.strip("0"):
        return False
    return g.attempt(git_index.UPDATE_REF, "--no-deref", "-d", name, sha).returncode == 0
