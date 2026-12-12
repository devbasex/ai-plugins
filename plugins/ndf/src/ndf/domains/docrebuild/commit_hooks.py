"""プロジェクトの `pre-commit` と `commit-msg` のフックを、検査を通った tree だけを見せる一時の作業ツリーで動かす（#5392 の決定 1 の手順 3）。

利用者の作業場所で動かすと、フックの中の `git status` などが、検査していない変更を clean フィルタ（Git LFS など）へ渡し、中身が別の
ストアへ写る。そのため、tree を一時のディレクトリへ取り出して、フックにはそこを作業ツリーとして見せる。

フックのファイルは直接起動する。`git hook run` は git 2.36 からで、それより古い git ではコマンドの失敗とフックの拒否を見分けられない。
"""

from __future__ import annotations

import contextlib
import errno
import os
import subprocess
from dataclasses import replace
from pathlib import Path

from ndf.adapters import git
from ndf.adapters.git_isolated import index_env
from ndf.domains.docrebuild import drive

_LEFT = "コミットも push もしていない。直しは作業場所に残してある"


def run_commit_hooks(g: git.Git, git_dir: Path, hooks: Path, scratch: Path, tree: str, message: str) -> str:
    """`tree` と `message` をフックに通し、`commit-msg` の後のメッセージを返す。`g` は作業場所の根の git、`scratch` は絶対パス。

    フックのファイルが無ければ何も起動しない。拒まれるか、インデックスを書き換えられたら `Precondition`（書き換えた後の中身は公開前の検査を
    通っていない）。フックの出力は、文書の中身や絶対パスを含みうるので読まない。"""
    note = scratch / "message"
    present = [(name, args) for name, args in (("pre-commit", ()), ("commit-msg", (str(note),))) if os.access(hooks / name, os.X_OK)]
    if not present:
        return message
    note.write_text(message, encoding="utf-8")
    shown = _shown_tree(g, git_dir, scratch, tree)
    for name, args in present:
        if not _accepts(shown, hooks / name, args):
            raise drive.Precondition(
                f"プロジェクトの {name} フックが、直した文書のコミットを拒んだか、起動できなかった。{_LEFT}。"
                "文書を `git add` して `git commit` を打つと、フックの出力を読める"
            )
        if shown.run_bytes("write-tree").decode("ascii").strip() != tree:
            raise drive.Precondition(f"プロジェクトの {name} フックが、公開前の検査を通った中身を書き換えた。{_LEFT}")
    try:
        return note.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise drive.Precondition(f"プロジェクトの commit-msg フックの後のメッセージを UTF-8 として読めない。{_LEFT}") from None


def _shown_tree(g: git.Git, git_dir: Path, scratch: Path, tree: str) -> git.Git:
    """`tree` を `scratch` の下へ取り出し、そこを作業ツリーにする git を返す。インデックスも `tree` と同じ中身の一時のものにする。

    `.git` のファイルも置く。環境変数を外して git を起動するフックが、親のディレクトリをたどって利用者の作業場所を見つけないためである。"""
    work = scratch / "hook-tree"
    work.mkdir()
    (work / ".git").write_text(f"gitdir: {git_dir}\n", encoding="utf-8")
    env = {**(g.env or {}), "GIT_DIR": str(git_dir), "GIT_WORK_TREE": str(work), **index_env(scratch / "hook-index"), "GIT_EDITOR": ":"}
    shown = replace(g, cwd=work, env=env)
    shown.run_bytes("read-tree", "--reset", "-u", "--no-recurse-submodules", tree)
    _link_ignored(g, work)
    return shown


def _link_ignored(g: git.Git, work: Path) -> None:
    """作業場所で Git の管理から外したもの（`node_modules`・仮想環境など）へのリンクを `work` に置く。無いとフックの使うコマンドが動かない。

    ディレクトリは、末尾が `/` の無視の指定にも当たるように本物を作り、その直下の項目をリンクにする。"""
    top = g.workdir()
    for raw in g.run_bytes("ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory").split(b"\0"):
        name = os.fsdecode(raw)
        if not name:
            continue
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 読めない項目と、tree に同じ名前がある項目は置かない
            found = list((top / name).iterdir()) if name.endswith("/") else [top / name]
            parent = work / name if name.endswith("/") else (work / name).parent
            parent.mkdir(parents=True, exist_ok=True)
            for item in found:
                (parent / item.name).symlink_to(item)


def _accepts(shown: git.Git, hook: Path, args: tuple[str, ...]) -> bool:
    """フックを起動し、終了コードが 0 なら真。"""
    env = {**{k: v for k, v in os.environ.items() if k != "GIT_CONFIG"}, **git.NO_PROMPT, **(shown.env or {})}
    for command in ([str(hook)], ["/bin/sh", str(hook)]):
        try:
            done = subprocess.run(
                [*command, *args], cwd=shown.cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
            )
        except OSError as exc:  # noqa: NDF401 外部コマンド: 1 行目に `#!` の無いフックは、git と同じくシェルで動かす
            if exc.errno == errno.ENOEXEC:
                continue
            return False
        return done.returncode == 0
    return False
