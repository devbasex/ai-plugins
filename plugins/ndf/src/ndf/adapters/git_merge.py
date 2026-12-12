"""2 つのコミットをメモリの上でマージしたツリー（`ndf.adapters.git` の行数の上限のため分けた）。

`merged_tree` は呼んだ作業場所の git の設定を読む。`merge_check` は設定を持たない一時の bare リポジトリ（`scratch_repo`）で打ち、
手元の設定（独自のマージドライバ・`merge.renames` など）で結果が変わらない（#5231）。
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from ndf.adapters.git import NO_PROMPT, Git
from ndf.adapters.git_isolated import OBJECT_DIRECTORY
from ndf.adapters.git_parse import FULL_SHA, GitError, decode_output, mask_urls

# `merge-tree` の出力の形を決める引数（`_read_merge_tree` が読む形）
_MERGE_TREE = ("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z")
# git が知らないオプションに返す終了コード（`--attr-source` は git 2.41 で入った）
_UNKNOWN_OPTION = 129


class AttrSourceUnsupported(GitError):
    """git が `--attr-source` を知らない（2.41 より前）。"""


class Scratch(NamedTuple):
    """設定を持たない一時の bare リポジトリ。`root` で、`env` だけを渡して git を起動する。"""

    root: Path
    env: Mapping[str, str]
    launch: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run

    def run(self, *args: str, codes: Sequence[int] = (0,)) -> tuple[int, bytes]:
        """git を 1 回起動して終了コードと標準出力を返す。起動できないか、終了コードが `codes` に無ければ `GitError`。

        `Git.run_bytes` は親の環境の上に値を足すので使わない。
        """
        try:
            done = self.launch(["git", *args], cwd=self.root, env=dict(self.env), capture_output=True, check=False)
        except OSError as exc:
            raise GitError(f"git を起動できない: {exc}") from None
        if done.returncode not in codes:
            said = mask_urls(done.stderr.decode("utf-8", "replace").strip())
            raise GitError(f"git {' '.join(args)} が終了コード {done.returncode}: {said}")
        return done.returncode, done.stdout


class MergeCheck(NamedTuple):
    """`merge_check` の結果。`conflicted` が真の `tree` は衝突を含むので、マージのコミットに使わない。"""

    conflicted: bool
    tree: str
    files: tuple[str, ...]


def scratch_env(home: Path, repo: Path, objects: Path) -> dict[str, str]:
    """一時の bare リポジトリの git に渡す環境の全部。親の環境は `PATH` のほか引き継がない（`GIT_CONFIG_COUNT` などの設定を外す）。

    `GIT_CONFIG_NOSYSTEM` はシステムの属性ファイルを止めないので、`GIT_ATTR_NOSYSTEM` も立てる（`merge=union` などで判定が変わる）。
    """
    return {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_DIR": str(repo),
        OBJECT_DIRECTORY: str(objects),
    }


@contextlib.contextmanager
def scratch_repo(objects: Path, id_length: int = 40) -> Iterator[Scratch]:
    """一時のディレクトリに既定の設定の bare リポジトリを作って渡し、抜けたら消す。

    `objects` は元のリポジトリのオブジェクトの保存先で、新しいオブジェクトもそこへ書く（後で `commit-tree` が読めるように）。
    `id_length` はコミットの id の桁数（64 は SHA-256 のリポジトリ）。
    """
    try:
        tmp = tempfile.TemporaryDirectory(prefix="ndf-merge-")
    except OSError as exc:
        raise GitError(f"一時のディレクトリを作れない: {exc}") from None
    with tmp as name:
        root = Path(name)
        scratch = Scratch(root, scratch_env(root, root / "repo.git", objects))
        # `--template=` で既定のテンプレートをコピーしない（`info/attributes` が入るとユニットの `.gitattributes` より優先される）
        scratch.run("init", "--bare", "--quiet", "--template=", f"--object-format={'sha256' if id_length == 64 else 'sha1'}")
        yield scratch


def _read_merge_tree(raw: bytes, ours: str, theirs: str) -> tuple[str, tuple[str, ...]]:
    """`merge-tree -z` の出力を、ツリーの ID と衝突したファイルへ分ける。ツリーの ID が出ていなければ `GitError`。"""
    tree, *conflicted = decode_output(raw).split("\0")
    if not FULL_SHA.match(tree):
        raise GitError(f"{ours} と {theirs} をマージしたツリーが出ない")
    return tree, tuple(dict.fromkeys(p for p in conflicted if p))


def merge_check(scratch: Scratch, unit: str, base: str) -> MergeCheck:
    """`scratch` で `unit` へ `base` をマージして（どちらも取得済みの SHA）、衝突の有無・ツリー・衝突したファイルを返す。

    引数の順と属性の読み元は、ユニットの作業場所で `git merge <base>` を打つときに合わせる。衝突の有無は終了コードだけで
    決める（衝突したファイルの欄が空でも git は 1 を返すことがある）。git が `--attr-source` を知らなければ
    `AttrSourceUnsupported`、その他の失敗は `GitError`。
    """
    code, raw = scratch.run(f"--attr-source={unit}", *_MERGE_TREE, unit, base, codes=(0, 1, _UNKNOWN_OPTION))
    if code == _UNKNOWN_OPTION:
        version = decode_output(scratch.run("version")[1]).strip()
        raise AttrSourceUnsupported(f"git が --attr-source を知らない（2.41 以降が必要）。{version}")
    tree, files = _read_merge_tree(raw, unit, base)
    return MergeCheck(code == 1, tree, files)


class Expansion(NamedTuple):
    """`merge_to_expand` の結果。`tree` は衝突のマーカーを含みうるツリー、`stages` は衝突の行（`<モード> <SHA> <ステージ>\\t<パス>`）。"""

    conflicted: bool
    tree: str
    stages: tuple[bytes, ...]


def merge_to_expand(g: Git, ours: str, theirs: str) -> Expansion:
    """作業場所の設定（独自のドライバを含む）で `ours` へ `theirs` をマージした結果を、作業場所へ展開するために返す。作業場所は変えない。

    衝突の有無は終了コードで決める（フォルダの改名などでは、衝突でも `stages` が空のことがある）。"""
    env = {k: v for k, v in os.environ.items() if k != "GIT_CONFIG"}
    env.update(NO_PROMPT)
    if g.env:
        env.update(g.env)
    here = Scratch(g.workdir(), env)
    code, raw = here.run("merge-tree", "--write-tree", "--no-messages", "-z", ours, theirs, codes=(0, 1))
    tree, *stages = raw.split(b"\0")
    return Expansion(code == 1, tree.decode("ascii"), tuple(entry for entry in stages if entry))


def merged_tree(g: Git, ours: str, theirs: str) -> tuple[str, tuple[str, ...]]:
    """`ours` と `theirs` をメモリの上でマージしたツリーと、衝突したファイル。作業場所と index は変えない。終了コード 1 は衝突の
    ほか解決できない参照でも返るので、ツリーの ID が出たかで見分ける。`git merge-tree --write-tree` は git 2.38 以降が必要である。
    `crossreview` の行ユニットの帰属が使う。"""
    why = "git merge-tree --write-tree でマージ先のマージを差し引けない（git は 2.38 以降が必要）"
    try:
        return _read_merge_tree(g.run_bytes(*_MERGE_TREE, ours, theirs, codes=(0, 1)), ours, theirs)
    except GitError as exc:
        raise GitError(f"{why}。{g.run('version').strip()}: {exc}") from None
