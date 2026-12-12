"""インデックスを読み、利用者のインデックスに触れずにコミットを作る（`ndf.adapters.git` の行数の上限のため分けた）。

Issue の記録の移行（`issues_migrate`・`issues_refs`）と承認した文書の反映（`units_sync`）は、一時のインデックス
（`git_isolated.scratch_index`）で木を作り、`commit-tree` でコミットにして、HEAD が変わっていないときだけ進める。

`hold_branch` は、ブランチと index を押さえたまま worktree を進める（マージ先の確かめ `ci_base_check` が使う。#5231）。
確かめた後の書き換えは、確かめたブランチに HEAD が今もあり、そのブランチが確かめた SHA のままのときだけ行う。確かめと書き換えを
別の Git の起動にすると、その間の `git switch`（同じ SHA の別ブランチへ・ファイルの違うブランチへ）や `git reset` を防げない。
押さえる順は次のとおり。

1. `index.lock` を排他的に作る。index を書く Git の操作（`git switch`・`git checkout`・`git commit`・`git reset --hard` など）は、
   index を更新する前にこのファイルを作ろうとして失敗する
2. `git update-ref --stdin` のトランザクションを `prepare` まで進め、HEAD と、HEAD が指すブランチの参照のロックを持つ。
   `git switch -c` が同じ SHA で worktree を書かずに HEAD だけを付け替える経路も、HEAD のロックで失敗する。ブランチが
   `git reset --soft` などで確かめた SHA から動いていれば、`prepare` が失敗する
3. ロックを持った後に、HEAD が確かめたブランチを指すかを読み直す（HEAD のロックの後は付け替わらない）

`update-ref --stdin` の 1 つのトランザクションに `symref-verify HEAD` とブランチの `update` は入れられない（Git 2.53 は HEAD への
二重の更新として拒む）ので、HEAD を通してブランチを更新し、HEAD の指す先は 3 で読む。

worktree と index の反映は、HEAD を確かめた SHA に置いた一時の Git 管理領域（共通の設定・オブジェクト・参照は元から読む）で
`git merge --ff-only --no-overwrite-ignore` を打ち、index は押さえた `index.lock` へ書く。無視対象のファイルを上書きするなら Git
自身がこの 1 回の操作で断る（`git read-tree -m -u` は Git 2.53 で `--exclude-per-directory` を付けなくても無視対象を上書きする）。
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import os
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Optional

from ndf.adapters import git_layout
from ndf.adapters.git import HEADS, Git, GitError, mask_urls, nul_paths, run_git
from ndf.adapters.git_isolated import git_with_env, own_head, scratch_index

# 一時の Git 管理領域で打つ Git にフックを走らせない（フックは利用者の Git 管理領域を前提に書かれている）
_NO_HOOKS = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.hooksPath", "GIT_CONFIG_VALUE_0": os.devnull}
# `update-ref --stdin` が `<命令>: ok` を返す命令
_ANSWERED = ("start", "prepare", "commit")


def index_entries(git: Git, *pathspecs: str) -> list[tuple[str, str, str, str]]:
    """インデックスの `pathspecs` に当たるエントリの（モード・blob・ステージ・パス）を `git ls-files -s -z` の順に返す。git の起動は 1 回。

    パスは `os.fsdecode` で読む。`pathspecs` は git へそのまま渡す（空ならインデックスの全体）。"""
    out = []
    for rec in git.run_bytes("ls-files", "-s", "-z", "--", *pathspecs).split(b"\0"):
        if b"\t" in rec:
            meta, path = rec.split(b"\t", 1)
            mode, sha, stage = meta.decode().split(" ")
            out.append((mode, sha, stage, os.fsdecode(path)))
    return out


def unmerged_entries(git: Git) -> dict[tuple[str, str], tuple[str, str]]:
    """インデックスの衝突の項目。（パス, ステージの番号。2 はマージされる側、3 はマージする側）→（モード, オブジェクト）。"""
    found: dict[tuple[str, str], tuple[str, str]] = {}
    for line in nul_paths(git.run("ls-files", "-u", "-z")):
        meta, _, name = line.partition("\t")
        if name:
            mode, oid, stage = meta.split()
            found[name, stage] = (mode, oid)
    return found


def scratch_tree(git: Git, base: str, info: bytes, *options: str) -> str:
    """一時のインデックスに `base` のツリーを読み、`info`（`update-index <options> --index-info` の入力）を当てた木の id。

    `info` が空なら `update-index` を打たない。利用者のインデックスと作業場所には触れない。"""
    with tempfile.TemporaryDirectory() as td:
        scratch = scratch_index(git, Path(td) / "index")
        scratch.run_bytes("read-tree", base)
        if info:
            scratch.run_bytes("update-index", *options, "--index-info", stdin=info)
        return scratch.run_bytes("write-tree").decode().strip()


def commit_tree(git: Git, tree: str, *parents: str, message: str) -> str:
    """木 `tree` と親 `parents` のコミットを作り、その id を返す。ブランチは進めない。"""
    return git.run_bytes("commit-tree", *(w for p in parents for w in ("-p", p)), "-m", message, tree).decode().strip()


def move_head(git: Git, new: str, old: str, message: str, *, deref: bool = True) -> None:
    """HEAD が `old` のときだけ `new` へ進める（比べるのは `update-ref`）。`deref` が偽なら、指すブランチでなく HEAD 自体を書き換える。

    進められなければ（HEAD が `old` から動いたときも）`GitError`。"""
    moved = git.attempt("update-ref", *(() if deref else ("--no-deref",)), "-m", message, "HEAD", new, old)
    if moved.returncode != 0:
        raise GitError(mask_urls(f"HEAD を {old} から {new} へ進められない: {moved.stderr.strip()}"))


class Unmoved(GitError):
    """押さえられなかったか、確かめたときから動いていた。参照・index・worktree は変わっていない。"""


def _launching_with_env(git: Git) -> Git:
    """`git` の環境変数を、`run_bytes` の起動だけでなく `attempt` の起動（`run`・`merge_ff` など）にも足す `Git`。"""
    return dataclasses.replace(git, runner=functools.partial(run_git, env=git.env))


class Hold:
    """`hold_branch` の中で使う。`index` は押さえた `index.lock` を index として読み書きする `Git`。"""

    def __init__(self, top: Path, layout: git_layout.GitLayout, lock: Path, scratch: Path, old: str) -> None:
        self.gitdir, self.old, self.moved_to = layout.gitdir, old, ""
        locked = scratch_index(Git(top), lock)
        self.index = _launching_with_env(locked)
        # 一時の Git 管理領域を渡すと、Git は起動したディレクトリ（`top`）を worktree の根として読む
        self.tree = _launching_with_env(git_with_env(own_head(locked, scratch, layout.common), _NO_HOOKS))
        self._written: list[Path] = []

    def advance(self, commit: str) -> bool:
        """index と worktree を `commit`（確かめた SHA の子孫）へ進める。無視対象・追跡していないファイル・未コミットの変更を
        上書きするなら Git が断り、何も変えずに偽を返す。ブランチは変えない（`hold_branch` を抜けるときに進む）。"""
        if self.tree.merge_ff(commit, "--no-overwrite-ignore").returncode != 0:
            return False
        self.moved_to = commit
        return True

    def put_conflicts(self, stages: Sequence[bytes], id_length: int) -> None:
        """押さえた index で、`stages`（`merge-tree -z` の衝突の行 `<モード> <SHA> <ステージ>\\t<パス>`）のパスのステージ 0 を外し、
        ステージ 1〜3 を置く（`git merge` が衝突で残す index と同じ形）。"""
        paths = dict.fromkeys(entry.partition(b"\t")[2] for entry in stages)
        zero = b"0" * id_length
        info = b"".join(b"0 " + zero + b"\t" + path + b"\0" for path in paths) + b"".join(entry + b"\0" for entry in stages)
        self.index.run_bytes("update-index", "-z", "--index-info", stdin=info)

    def put(self, name: str, text: str) -> None:
        """Git 管理領域に `name`（`MERGE_HEAD` など）を書く。`hold_branch` が失敗で抜けたら消す。"""
        path = self.gitdir / name
        self._written.append(path)
        path.write_text(text, encoding="utf-8")

    def undo(self) -> None:
        """`advance` と `put` を戻す（押さえたまま。`hold_branch` が失敗で抜けるときに呼ぶ）。"""
        for path in self._written:
            path.unlink(missing_ok=True)
        if self.moved_to:
            # 押さえた index には衝突のステージがあるかもしれないので、`--reset` で確かめた SHA へ戻す（index に無いファイルには触れない）
            self.tree.attempt("read-tree", "--reset", "-u", self.old)


class _Refs:
    """`git update-ref --stdin` の 1 つのトランザクション。`prepare` の後はロックを持ったまま `commit` を待つ。"""

    def __init__(self, cwd: Path, message: str) -> None:
        env = {k: v for k, v in os.environ.items() if k != "GIT_CONFIG"}
        pipe = subprocess.PIPE
        try:
            self.proc = subprocess.Popen(
                ["git", "update-ref", "--stdin", "-m", message], cwd=cwd, env=env, stdin=pipe, stdout=pipe, stderr=pipe, text=True
            )
        except OSError as exc:
            raise Unmoved(f"git update-ref を起動できない: {exc}") from None

    def say(self, *lines: str) -> bool:
        """`lines` を送り、トランザクションの命令（`start`・`prepare`・`commit`）のどれにも `<命令>: ok` が返れば真。

        `update`・`verify` は応答を返さない（失敗すれば git が終わり、続く命令の応答が来ない）。git が途中で終われば偽。"""
        stdin, stdout = self.proc.stdin, self.proc.stdout
        assert stdin is not None and stdout is not None
        try:
            stdin.write("".join(f"{line}\n" for line in lines))
            stdin.flush()
        except OSError:  # noqa: NDF401 外部コマンド: 書けないのは git が先に終わったとき。偽で返し、呼び手が押さえられなかったと扱う
            return False
        return all(stdout.readline().strip() == f"{line}: ok" for line in lines if line in _ANSWERED)

    def close(self) -> None:
        """標準入力を閉じて終わりを待つ（`commit` していなければ git が取り消し、ロックを外す）。"""
        self.proc.communicate()


def _take_index(index: Path) -> Path:
    """`index.lock` を排他的に作り、今の index の中身を写す。ほかの Git が持っていれば `Unmoved`。"""
    lock = index.with_name(index.name + ".lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
    except FileExistsError:
        raise Unmoved(f"{lock} がある。ほかの Git の操作が index を使っている") from None
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(index.read_bytes())
    except OSError as exc:
        lock.unlink(missing_ok=True)
        raise Unmoved(f"index を写せない: {exc}") from None
    return lock


def _drop_lock(lock: Path, published: list[bool]) -> None:
    """置き換えなかった `index.lock` を消す。置き換えた後の同じ名前のファイルは、ほかの Git が作り直したものなので消さない。"""
    if not published:
        lock.unlink(missing_ok=True)


def _scratch_gitdir(root: Path, old: str) -> Path:
    """HEAD を `old` に置く（ブランチを持たない）一時の Git 管理領域。"""
    (root / "HEAD").write_text(f"{old}\n", encoding="utf-8")
    return root


@contextlib.contextmanager
def hold_branch(g: Git, branch: str, old: str, new: Optional[str], ready: Callable[[Git], bool], message: str) -> Iterator[Hold]:
    """HEAD が `branch` を指し、`branch` が `old` のときだけ、index とブランチを押さえて `Hold` を渡す。

    `new` があれば、抜けるときにブランチを `old` から `new` へ進める（無ければ動いていないことだけを確かめる）。`ready` は
    押さえた後の index（`Hold.index`）で worktree の状態を確かめ、偽なら何も変えずに `Unmoved`。中で例外が出たら、
    `advance`・`put` を戻し、ブランチを動かさずに例外を通す。正常に抜けたら index を `index.lock` から置き換える。
    """
    top = g.toplevel()
    layout = git_layout.layout_of(top)
    if layout is None:
        raise Unmoved(f"{top} の Git 管理領域を求められない")
    index = layout.gitdir / "index"
    with contextlib.ExitStack() as stack:
        lock, published = _take_index(index), []
        stack.callback(_drop_lock, lock, published)
        refs = _Refs(top, message)
        stack.callback(refs.close)
        if not refs.say("start", f"update HEAD {new} {old}" if new else f"verify HEAD {old}", "prepare"):
            raise Unmoved(f"{branch} が確かめた {old} から動いたか、HEAD かブランチを押さえられない")
        scratch = _scratch_gitdir(Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="ndf-hold-"))), old)
        hold = Hold(top, layout, lock, scratch, old)
        # HEAD のロックを持った後なので、ここで読んだ HEAD の指す先は抜けるまで変わらない
        if g.attempt("symbolic-ref", "-q", "HEAD").stdout.strip() != f"{HEADS}{branch}" or not ready(hold.index):
            raise Unmoved(f"HEAD が {branch} を指していないか、worktree が確かめたときと違う")
        try:
            yield hold
            if not refs.say("commit"):
                raise Unmoved(f"{branch} を {new} へ進められない")
        except BaseException:
            hold.undo()
            raise
        os.replace(lock, index)
        published.append(True)
