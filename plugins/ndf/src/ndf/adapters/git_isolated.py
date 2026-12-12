"""利用者とリポジトリの設定・属性・インデックスを読まない git の作業場所を作る（`ndf.adapters.git` の行数の上限のため分けた）。"""

from __future__ import annotations

import dataclasses
import os
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import TypeVar

# `ndf.adapters.git.Git`（そのモジュールがこのモジュールを読むので、型を読まずに受けて同じ型で返す）
G = TypeVar("G")
# git がオブジェクトを読み書きする保存先を指す環境変数
OBJECT_DIRECTORY = "GIT_OBJECT_DIRECTORY"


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
        OBJECT_DIRECTORY: str(root / "objects"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_COUNT": "0",
        "GIT_CONFIG_PARAMETERS": "",
        "GIT_ATTR_NOSYSTEM": "1",
        # 警告と誤りの行を決まった文で読む
        "LC_ALL": "C",
    }


def detached_env(root: Path, git_dir: Path, common: Path, top: Path, head: str) -> dict[str, str]:
    """利用者のインデックスと作業場所 `top` を使い、HEAD だけを `root` に別に持って git を動かす環境変数を返す。

    `root` の HEAD はコミット `head` を直接指し、元の HEAD とブランチには触れない。設定は元のリポジトリのものを読み、worktree ごとの
    設定と、取り出すパスの絞り込み（sparse checkout）は `git_dir` から写す。ref を reftable で持つリポジトリでは HEAD をファイルで
    決められないので、空の保存先だけを作る（`head` は呼ぶ側が `update-ref` で書く）。
    """
    (root / "info").mkdir()
    for name in ("config.worktree", "info/sparse-checkout"):
        if (git_dir / name).is_file():
            shutil.copyfile(git_dir / name, root / name)
    (root / "HEAD").write_text(f"{head}\n", encoding="utf-8")
    if (git_dir / "reftable").is_dir():
        (root / "reftable").mkdir()
        (root / "HEAD").write_text("ref: refs/heads/.invalid\n", encoding="utf-8")
    return {
        "GIT_DIR": str(root),
        "GIT_COMMON_DIR": str(common),
        "GIT_WORK_TREE": str(top),
        "GIT_INDEX_FILE": str(git_dir / "index"),
    }


def git_with_env(git: G, env: Mapping[str, str]) -> G:
    """`git` の環境変数に `env` を重ねた `Git`（環境変数を渡せるのは `run_bytes` などの起動だけ）。"""
    held = git.env
    return dataclasses.replace(git, env=dict(env) if held is None else {**held, **env})


def scratch_index(git: G, index: Path) -> G:
    """利用者のインデックスの代わりに `index` を読み書きする `Git`。"""
    return git_with_env(git, {"GIT_INDEX_FILE": str(index)})
