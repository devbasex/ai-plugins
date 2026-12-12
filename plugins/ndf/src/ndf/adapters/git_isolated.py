"""利用者とリポジトリの設定・属性を読まない git の作業場所を作る（`ndf.adapters.git` の行数の上限のため分けた）。"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path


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
        **_repository_env(root, root / "objects"),
        "GIT_WORK_TREE": str(root / "tree"),
        "GIT_INDEX_FILE": str(root / "index"),
        **_unconfigured_env(),
    }


def _repository_env(git_dir: Path, objects: Path) -> dict[str, str]:
    return {"GIT_DIR": str(git_dir), "GIT_COMMON_DIR": str(git_dir), "GIT_OBJECT_DIRECTORY": str(objects)}


def _unconfigured_env(config: Sequence[tuple[str, str]] = ()) -> dict[str, str]:
    """利用者とシステムの設定を読まず、呼び手の環境から差し込まれた設定も打ち消し、`config` の（キー, 値）だけを渡す環境変数。"""
    env = {
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_COUNT": str(len(config)),
        "GIT_CONFIG_PARAMETERS": "",
        "GIT_ATTR_NOSYSTEM": "1",
        # 警告と誤りの行を決まった文で読む
        "LC_ALL": "C",
    }
    for i, (key, value) in enumerate(config):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = key, value
    return env


def bare_env(git_dir: Path, config: Sequence[tuple[str, str]] = ()) -> dict[str, str]:
    """bare リポジトリ `git_dir` を、利用者の設定を読まずに使う環境変数。通信と認証の設定は `config` で渡す。"""
    return {**_unconfigured_env(config), **_repository_env(git_dir, git_dir / "objects")}


def linked_env(git_dir: Path, name: str, tree: Path) -> dict[str, str]:
    """`bare_env` のリポジトリに足した作業場所 `tree`（管理のディレクトリ名は `name`）で git を動かす環境変数。"""
    admin = git_dir / "worktrees" / name
    return {
        **bare_env(git_dir),
        "GIT_DIR": str(admin),
        "GIT_WORK_TREE": str(tree),
        "GIT_INDEX_FILE": str(admin / "index"),
    }


def object_store_env(objects: Path, alternates: Path) -> dict[str, str]:
    """オブジェクトを `objects` へ書き、`alternates` のオブジェクトは読むだけにする git の環境変数。"""
    return {"GIT_OBJECT_DIRECTORY": str(objects), "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(alternates)}
