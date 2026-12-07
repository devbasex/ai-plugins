"""版上げを組む一時の作業場所（git worktree）と、その上のリリースブランチ（`assemble` が使う）。

一時の作業場所は成功でも失敗でも、作業場所を無視するファイルごと消し、今回作ったリリースブランチを消す（`workspace`）。
打った作業場所（利用者の作業場所）は読みも書きもしない。
"""

from __future__ import annotations

import functools
import shutil
import sys
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ndf.adapters import git as git_mod
from ndf.adapters import git_layout


class AssembleError(Exception):
    """組み立ての前提が無い（ブランチが既にある・名前のユニットが上げる対象に無い・引数が足りない）。"""


# 版上げを組む一時の作業場所の名前の頭
WORK_PREFIX = "ndf-release-assemble-"


@dataclass
class Work:
    """版上げを組む一時の作業場所。`made` は今回作った手元のリリースブランチ（作っていなければ None）。

    `guard` は承認前の PR を入れた作業場所（`hookless`）の空のフックのディレクトリ、`shield` は `git` に上書きで渡している設定
    （`_guard_settings`）。ブランチを作った後に駆動のキーを読み直すのに使う（`create_branch`）。"""

    path: Path
    git: git_mod.Git
    made: Optional[str] = None
    added: bool = False
    guard: Optional[Path] = None
    shield: tuple[tuple[str, str], ...] = ()


# 承認前の PR の worktree の属性（`filter`・`merge`）が選びうる外部の駆動の設定のキー（`git config --get-regexp` の正規表現）
_DRIVERS = r"^(filter\..+\.(clean|smudge|process)|merge\..+\.driver)$"


def _guard_settings(repo_git: git_mod.Git, empty: Path) -> list[tuple[str, str]]:
    """承認前の PR を入れた作業場所の Git の操作に上書きで渡す設定（キーと値）。どれも作業場所の中のファイルを起動させない。

    - `core.hooksPath` を空のディレクトリにし、Git フックを起動しない（PR 5177 の r7-5・#5187）
    - `core.fsmonitor` を偽にし、外部の監視の起動をやめる（`status`・`add`・`apply` などが起動する。r8-1）
    - 共有の設定にある外部の駆動（`filter.<名前>.clean`・`smudge`・`process` と `merge.<名前>.driver`）をすべて空にする（r8-2）。
      空の駆動は起動されず、フィルターは変換せずにそのまま通す。必須のフィルター（`filter.<名前>.required`）は上書きしないので、
      変換を再現できない取り出し・追加は Git が `smudge filter <名前> failed` で止める。マージの駆動が必要なパスは衝突として止まる

    名前に `=` を含むキーは `-c` で上書きできないので `AssembleError`。設定を読めなくても `AssembleError`。"""
    found = repo_git.attempt("config", "--name-only", "-z", "--get-regexp", _DRIVERS)
    if found.returncode not in (0, 1):  # 1 は該当するキーが無い
        raise AssembleError(f"外部の駆動の設定を読めない: {git_mod.mask_urls(found.stderr.strip())}")
    keys = [k for k in found.stdout.split("\0") if k] if found.returncode == 0 else []
    odd = [k for k in keys if "=" in k]
    if odd:
        raise AssembleError(f"名前に = を含む外部の駆動は無効にできないので組まない: {', '.join(odd)}")
    return [("core.hooksPath", str(empty)), ("core.fsmonitor", "false"), *((k, "") for k in keys)]


@dataclass(frozen=True)
class _Shielded(git_mod.Git):
    """`options`（`-c <キー>=<値>` の並び）を、`attempt`・`run`・`run_bytes` のすべての起動の頭に付ける `Git`。`run_bytes` で打つ
    `apply --3way` も外部の監視とマージの駆動を起動しうるので、同じ上書きを当てる（PR 5177 の r8-1・r8-2）。"""

    options: tuple[str, ...] = ()

    def attempt(self, *args: str) -> git_mod.Completed:
        return super().attempt(*self.options, *args)

    def run_bytes(self, *args: str, stdin: Optional[bytes] = None, codes: Sequence[int] = (0,)) -> bytes:
        try:
            return super().run_bytes(*self.options, *args, stdin=stdin, codes=codes)
        except git_mod.GitError as exc:  # 文言には上書きを出さない（`run` の失敗と同じ形にする）
            raise git_mod.GitError(str(exc).replace(f"{' '.join(self.options)} ", "", 1)) from None


def _shielded(git: git_mod.Git, settings: list[tuple[str, str]]) -> git_mod.Git:
    """`git` と同じ作業場所で、`settings` を上書きした `Git`（`_Shielded`）。"""
    options = tuple(a for key, value in settings for a in ("-c", f"{key}={value}"))
    return _Shielded(git.cwd, git.runner, git.env, git.deadline, options)


@contextmanager
def workspace(repo_git: git_mod.Git, commit: str, hookless: bool = False) -> Iterator[Work]:
    """`commit` を detached HEAD で取り出した、今回の組み立て専用の作業場所（PR 4854 の r4-2・r4-5）。

    抜けるときは成功でも失敗でも、作業場所を無視するファイルごと消し、今回作ったリリースブランチを消す（送った後は手元に
    必要ない）。利用者の作業場所は読みも書きもしないので、組み立ての間に利用者が作ったファイルは消えず、版上げの手順が
    書いたキャッシュや生成物は次の実行に残らない。片付けは今回のものだけに限り、外せなかったものは消さずに標準エラーへ
    パスと理由を出す（`_clean_up`）。元の例外は隠さない。

    `worktree add` はサブモジュールを展開しない。`commit` が `.gitmodules` を持つときだけ、打った作業場所で初期化済みの
    サブモジュール（共有の設定に URL があるもの）を、`commit` が固定したコミットで取り出す（`--init` を付けないので、初期化して
    いないサブモジュールは取り出さない）。版上げの手順がサブモジュールのツールを使う利用先でも、打った作業場所と同じ
    ツールで動く（PR 4854 の r5-7）。

    `hookless` が真なら、取り出し（`worktree add`）とサブモジュールの展開、`work.git` の操作のすべてで、Git フック・外部の監視
    （`core.fsmonitor`）・外部のフィルターとマージの駆動を起動しない（`_guard_settings`）。承認前の PR を入れる作業場所で、
    その PR が足したり置き換えたりしたファイルを動かさないためである（PR 5177 の r7-5・r8-1・r8-2・#5187）。"""
    parent = Path(tempfile.mkdtemp(prefix=WORK_PREFIX))
    path = parent / "work"
    work = Work(path, git_mod.Git(path))
    adder = repo_git
    try:
        if hookless:
            empty = parent / "no-hooks"
            empty.mkdir()
            settings = _guard_settings(repo_git, empty)
            adder = _shielded(repo_git, settings)
        added = adder.attempt("worktree", "add", "--quiet", "--detach", *(("--no-checkout",) if hookless else ()), "--", str(path), commit)
        if added.returncode != 0:
            raise AssembleError(f"組み立ての一時の作業場所を作れない: {git_mod.mask_urls(added.stderr.strip())}")
        work.added = True
        work.git = _isolated_git(path)
        if hookless:
            # 条件付きの設定（`includeIf.gitdir` など）は、一時の作業場所の中で読んだときだけ現れる駆動を持ちうる。取り出す前に
            # 作業場所の中でも駆動のキーを読み、打った作業場所で読んだものと合わせて空にしてから取り出す（PR 5197）
            work.guard = empty
            _reguard(work, settings)
            filled = work.git.attempt("reset", "--hard", "--quiet")
            if filled.returncode != 0:
                raise AssembleError(f"組み立ての一時の作業場所へ取り出せない: {git_mod.mask_urls(filled.stderr.strip())}")
        if (path / ".gitmodules").is_file():
            subs = work.git.attempt("submodule", "update", "--quiet", "--recursive")
            if subs.returncode != 0:
                raise AssembleError(f"組み立ての一時の作業場所にサブモジュールを取り出せない: {git_mod.mask_urls(subs.stderr.strip())}")
        yield work
    finally:
        for line in _clean_up(repo_git, work, parent):
            print(line, file=sys.stderr)


def _isolated_git(path: Path) -> git_mod.Git:
    """作業場所 `path` だけを読み書きする `Git`。呼び手の `GIT_DIR`・`GIT_WORK_TREE`・`GIT_INDEX_FILE`・`GIT_COMMON_DIR`・
    `GIT_OBJECT_DIRECTORY` を引き継ぐと、作業場所を `cwd` にしても Git は別のリポジトリと worktree を選ぶ（`reset --hard` が
    呼び手の作業場所を書き換えうる。PR 5197 の r6-1）ので、`worktree add` が書いた `.git` の指す先へ固定する。"""
    found = git_layout.layout_of(path)
    if found is None:
        raise AssembleError(f"組み立ての一時の作業場所の Git 管理領域を読めない: {path}")
    env = {
        "GIT_DIR": str(found.gitdir),
        "GIT_WORK_TREE": str(path),
        "GIT_INDEX_FILE": str(found.gitdir / "index"),
        "GIT_COMMON_DIR": str(found.common),
        "GIT_OBJECT_DIRECTORY": str(found.common / "objects"),
    }
    return git_mod.Git(path, functools.partial(git_mod.run_git, env=env), env)


def _reguard(work: Work, settings: Sequence[tuple[str, str]] = ()) -> None:
    """承認前の PR を入れた作業場所（`work.guard` がある）で、今の HEAD で読める駆動のキーを読み、これまでの上書き（`work.shield`）と
    `settings` に足して `work.git` へ当て直す。

    条件付きの設定は、作業場所の中で読んだときだけ（`includeIf.gitdir`）や、ブランチを作った後だけ（`includeIf.onbranch`）現れる
    駆動を持ちうる。読む時点を取り出しの前とブランチを作った後に置き、どちらの時点の駆動も起動させない（PR 5197 の r6-3）。"""
    if work.guard is None:
        return
    inner = _guard_settings(work.git, work.guard)
    work.shield = tuple(dict.fromkeys([*work.shield, *settings, *inner]))
    work.git = _shielded(work.git, list(work.shield))


def _clean_up(repo_git: git_mod.Git, work: Work, parent: Path) -> list[str]:
    """一時の作業場所と今回作ったリリースブランチを片付け、片付けられずに残したものとその理由を返す（空なら残りは無い）。

    - 作業場所は `worktree remove` でそのパスだけを外す。外せなければディレクトリも登録も残す。`worktree prune` は打たない
      （パスを選べず、利用者のほかの作業場所の登録まで消しうる。PR 4854 の t4731591592）
    - ブランチは作業場所を外した後に消す。外す前に読んだ今回の値と比べ（`update-ref -d <参照> <値>`）、値が動いた・別の
      作業場所が取り出した・作業場所を外せなかったときは残す（PR 4854 の t4731591300・t4731591599）"""
    ref = f"refs/heads/{work.made}" if work.made is not None else None
    oid = _branch_value(repo_git, ref) if ref is not None else None
    if work.added:
        removed = repo_git.attempt("worktree", "remove", "--force", "--", str(work.path))
        if removed.returncode != 0:
            why = git_mod.mask_urls(removed.stderr.strip())
            left = [f"組み立ての一時の作業場所 {work.path} を外せないので残した（{why}）。`git worktree remove --force {work.path}` で外す"]
            return left + ([f"{work.made} はその作業場所が取り出しているので残した"] if ref is not None else [])
    shutil.rmtree(parent, ignore_errors=True)
    if ref is None:
        return []
    if oid is None:
        return [f"{work.made} の値を読めないので残した"]
    try:
        used = any(w.branch == work.made for w in repo_git.worktrees())
    except git_mod.GitError:  # 使用中か確かめられなければ消さずに残す
        used = True
    if used:
        return [f"{work.made} を別の作業場所が取り出している（か確かめられない）ので残した"]
    deleted = repo_git.attempt("update-ref", "-d", ref, oid)
    if deleted.returncode != 0:
        return [f"{work.made} が今回の値 {oid} から動いたので残した（{git_mod.mask_urls(deleted.stderr.strip())}）"]
    return []


def _branch_value(repo_git: git_mod.Git, ref: str) -> Optional[str]:
    """参照 `ref` の今の値（読めなければ None）。"""
    try:
        return repo_git.commit_or_none(ref)
    except git_mod.GitError:  # noqa: NDF401 外部コマンド: 値を読めなければ消さずに残す
        return None


def create_branch(work: Work, branch: str) -> None:
    """作業場所でリリースブランチ `branch` を作って切り替え、作れたら `work.made` に記す。作れなければ `AssembleError`。

    `post-checkout` の hook は切り替えが済んだ後に動き、その終了コードが `switch` の終了コードになる。そこで失敗のときは
    HEAD がそのブランチを指すかを確かめ、指していれば今回作ったものとして片付けへ回す（PR 4854 の r4-4）。同名のブランチが
    既にあれば `switch` は切り替えずに失敗し、作業場所は detached HEAD のままなので、既存のブランチは消さない。"""
    created = work.git.attempt("switch", "--quiet", "--create", branch)
    if created.returncode == 0:
        work.made = branch
        _reguard(work)  # `includeIf.onbranch` の駆動は、ブランチを作った後の `add`・`apply` で初めて読まれる（PR 5197 の r6-3）
        return
    named = work.git.attempt("symbolic-ref", "--quiet", "--short", "HEAD")
    if named.returncode == 0 and named.stdout.strip() == branch:
        work.made = branch
    raise AssembleError(
        f"手元に {branch} を作れない（同名のブランチが残っていれば消し、post-checkout の hook が落ちたなら直してから実行し直す）: "
        f"{git_mod.mask_urls(created.stderr.strip())}"
    )
