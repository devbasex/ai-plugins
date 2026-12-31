"""`.ndf/` のファイルだけを変えたコミットを、リモートの既定のブランチへ強制せずに入れる（#7756・#7944）。

段階の自動設定（`ndf.domains.project.phase_setup`）と「NDF の設定を行うか」の回答の記録（`ndf.domains.settings.setup_record`）が使う。
利用者のインデックスと書きかけは使わない。保護で断られたことは呼び手へ返し、保護は外さない。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.adapters import git_index
from ndf.adapters.git import HEADS, Git, GitError, mask_urls
from ndf.adapters.git_isolated import git_with_env
from ndf.core import settings, upgrades
from ndf.domains.settings import write

# 先へ進んだブランチへの push と、保護（従来の保護・ruleset）で断られた push の応答
_MOVED = re.compile(r"\[rejected\]|cannot lock ref")
_PROTECTED = re.compile(r"GH006|GH013|protected branch|repository rule", re.IGNORECASE)
# 先に進まれて断られたときのやり直しを含む、push の回数
_PUSHES = 2


class Made(NamedTuple):
    """作ったコミットと、入れる先のブランチの名前と、書いた中身。"""

    commit: str
    name: str
    data: Mapping[str, Any]


class Delivered(NamedTuple):
    """入れたコミット。`protected` が真なら、ブランチの保護で断られて入っていない。"""

    made: Made
    protected: bool


def put_on_default(make: Callable[[], Made], send: Callable[[Made], Optional[str]]) -> Delivered:
    """`make` が作ったコミットを `send` で push する。先に進まれていたら、作り直してもう 1 回だけ行う。"""
    for _ in range(_PUSHES):
        made = make()
        said = send(made)
        if said is None or _PROTECTED.search(said):
            return Delivered(made, said is not None)
        if not _MOVED.search(said):
            raise GitError(f"push を断られた: {mask_urls(said)}")
    raise GitError("既定のブランチが先に進み続けている")


def push_commit(git: Git, remote: str, commit: str, name: str) -> Optional[str]:
    """強制せずに push する。断られたら、その応答。応答の文を照らすので、`git` は `LC_ALL=C` で動くものを渡す。"""
    done = git.attempt("push", "--porcelain", "--", remote, f"{commit}:{HEADS}{name}")
    return None if done.returncode == 0 else f"{done.stdout}\n{done.stderr}".strip()


def check_pull_pushed(said: Optional[str]) -> None:
    """PR のブランチの `push_commit` の結果 `said` が、断られた応答なら `GitError`。"""
    if said is not None:
        raise GitError(f"PR のブランチの push を断られた: {mask_urls(said)}")


def commit_settings(git: Git, base: Optional[str], path: str, data: Mapping[str, Any], message: str) -> str:
    """`base` の上に、設定のファイル `path` だけを `data` に替えたコミットを作る。"""
    return git_index.commit_file(git_with_env(git, _author(git)), base, path, write.settings_text(data), message)


def _author(git: Git) -> dict[str, str]:
    """git の利用者の名前が決まっていなければ、コミットを作る名前を NDF にする環境変数。"""
    if git.attempt("var", "GIT_AUTHOR_IDENT").returncode == 0:
        return {}
    name = identity.FIXED_WORDS["workflow_namespace"]
    return {
        f"GIT_{role}_{part}": value for role in ("AUTHOR", "COMMITTER") for part, value in (("NAME", name), ("EMAIL", f"{name}@localhost"))
    }


def branch_here(git: Git) -> Optional[str]:
    """手元の今のブランチの名前（コミットが 0 個でも返す）。ブランチの上になければ None。"""
    done = git.attempt("symbolic-ref", "-q", "--short", "HEAD")
    return done.stdout.strip() if done.returncode == 0 else None


def forward_here(git: Git, commit: str) -> bool:
    """手元の今のブランチを `commit` へ早送りする。書きかけと重なるか履歴が分かれていてできなければ、手元を変えずに偽を返す。"""
    return git.merge_ff(commit, "--no-autostash").returncode == 0


def committed_repo(git: Git, commit: str) -> upgrades.Repo:
    """コミット `commit` の `.ndf/` の読み口。"""

    def read(name: str) -> Optional[dict[str, Any]]:
        (raw,) = git.blobs(f"{commit}:{settings.SETTINGS_DIR}/{name}")
        return None if raw is None else upgrades.parsed_settings(name, raw.decode("utf-8"))

    return upgrades.Repo(read, lambda _patterns: False)
