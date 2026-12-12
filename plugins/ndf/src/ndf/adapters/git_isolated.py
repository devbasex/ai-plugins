"""利用者とリポジトリの設定・属性を読まない git の作業場所と、HEAD を旧値つきで進める操作（`ndf.adapters.git` の行数の上限のため分けた）。"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def isolated_env(root: Path, objects: Path, id_length: int, base: Mapping[str, str]) -> dict[str, str]:
    """利用者とリポジトリの設定・属性を読まない git ディレクトリを `root` に作り、そこで git を動かす環境変数を返す。

    `objects` のオブジェクトは alternates で読むだけで、再マージが作るオブジェクトは `root` の下に書く。マージドライバーの
    定義が無いので外部のコマンドは起動せず、同じコミットは手元の設定によらず同じ結果になる。部分クローンの取得先の設定も無い。
    `base` は先頭に重ねる環境変数（取得を止める値など）。
    """
    for name in ("objects/info", "refs", "tree"):
        (root / name).mkdir(parents=True)
    (root / "HEAD").write_text("ref: refs/heads/none\n", encoding="utf-8")
    sha256 = "[extensions]\n\tobjectformat = sha256\n" if id_length == 64 else ""
    config = f"[core]\n\trepositoryformatversion = {1 if sha256 else 0}\n\tbare = false\n{sha256}"
    (root / "config").write_text(config, encoding="utf-8")
    (root / "objects" / "info" / "alternates").write_bytes(os.fsencode(objects) + b"\n")
    return {
        **base,
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_DIR": str(root),
        "GIT_COMMON_DIR": str(root),
        "GIT_WORK_TREE": str(root / "tree"),
        "GIT_INDEX_FILE": str(root / "index"),
        "GIT_OBJECT_DIRECTORY": str(root / "objects"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_COUNT": "0",
        "GIT_CONFIG_PARAMETERS": "",
        "GIT_ATTR_NOSYSTEM": "1",
        # 警告と誤りの行を決まった文で読む
        "LC_ALL": "C",
    }


def object_store_env(objects: Path, alternates: Path) -> dict[str, str]:
    """オブジェクトを `objects` へ書き、`alternates` のオブジェクトは読むだけにする git の環境変数。"""
    return {"GIT_OBJECT_DIRECTORY": str(objects), "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(alternates)}


def index_env(index: Path) -> dict[str, str]:
    """インデックスに `index` を使う git の環境変数。"""
    return {"GIT_INDEX_FILE": str(index)}


def worktree_env(git_dir: Path, work: Path) -> dict[str, str]:
    """リポジトリ `git_dir` を、`work` を worktree にして使う git の環境変数。"""
    return {"GIT_DIR": str(git_dir), "GIT_WORK_TREE": str(work)}


def move_head(g: Any, new: str, old: str | None, *options: str, git_dir: Path | None = None) -> Any:
    """`ndf.adapters.git.Git` の `g` の HEAD を `new` へ進め、結果（`git.Completed`）はそのまま返す。ブランチの上ならブランチが進む。

    `old` があれば、今の値が `old` のときだけ進める。`git_dir` があれば、そのリポジトリの HEAD を進める。"""
    where = [] if git_dir is None else ["--git-dir", str(git_dir)]
    return g.attempt(*where, "update-ref", *options, "HEAD", new, *([] if old is None else [old]))
