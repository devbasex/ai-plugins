"""共用のストア（DB とキャッシュを全部の worktree で 1 組だけ動かす compose プロジェクト）の設定の検査（#5456）。

- 設定は `.ndf/worktree.json` の `testenv.shared_store`。無ければ共用のモードを使わず、どの振る舞いも変えない
- 誤りは項目ごとにすべて集め、1 つの `StoreError` に並べる（1 回の実行で全部を直せるように）
- `project` は compose のプロジェクト名に使える形で、worktree の環境名の頭（`<リポジトリ>-wt-`）で始まらない（I6）。
  始まると、worktree のプロジェクトの破棄・回収が共用のストアを巻き込みうる
- 定義のファイルはメインディレクトリからの相対パスで、外・symlink・無いファイルを指せば止める
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

from ndf.domains.worktree import container, deps, testenv_decide

# `testenv` セクションの中の項目の名前
KEY = "shared_store"
# 消すコマンドへ、接頭辞と共用のストアのプロジェクト名を渡す環境変数
PREFIX_ENV = "NDF_STORE_PREFIX"
PROJECT_ENV = "NDF_STORE_PROJECT"
# 止まっているときの案内に出す、共用のストアを起動するコマンド
STORE_UP = "ndf worktree testenv store-up"
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_WHERE = f"testenv.{KEY}"


class StoreError(Exception):
    """共用のストアの設定の誤り・起動や確認や消す処理の失敗。"""


@dataclass(frozen=True)
class Store:
    """検査を通った共用のストアの設定。`network` は `testenv.shared_network` の値（無ければ空文字）。"""

    project: str
    compose_files: tuple[str, ...]
    services: tuple[str, ...]
    prefix_env: str
    drop_command: str
    network: str


def _strings(value: Any) -> Optional[tuple[str, ...]]:
    """1 件以上の空でない文字列の配列なら tuple。違えば `None`。"""
    if not isinstance(value, list) or not value or not all(isinstance(x, str) and x for x in value):
        return None
    return tuple(value)


def _project_errors(value: Any, repo_name: str) -> list[str]:
    if not isinstance(value, str) or not value or container.compose_project(value) != value:
        return [f"{_WHERE}.project が compose のプロジェクト名の形（小文字英数・-・_ で、英数で始まる）でない: {value!r}"]
    head = f"{testenv_decide.slug(repo_name)}-wt-"
    if value.startswith(head):
        return [f"{_WHERE}.project が worktree の環境名の頭 {head} で始まる（worktree の破棄が共用のストアを巻き込む）: {value!r}"]
    return []


def parse(section: Mapping[str, Any], repo_name: str) -> Optional[Store]:
    """`testenv` セクションの `shared_store` を読む。無ければ `None`、形が違えば誤りをすべて並べた `StoreError`。"""
    if KEY not in section:
        return None
    raw = section[KEY]
    if not isinstance(raw, dict):
        raise StoreError(f"{_WHERE} が object でない")
    errors = _project_errors(raw.get("project"), repo_name)
    files = _strings(raw.get("compose_files"))
    if files is None or not all(deps.safe_relative(f) for f in files):
        errors.append(
            f"{_WHERE}.compose_files がメインディレクトリの中を指す相対パスの配列（1 件以上）でない: {raw.get('compose_files')!r}"
        )
    services = _strings(raw.get("services"))
    if services is None:
        errors.append(f"{_WHERE}.services が空でない文字列の配列（1 件以上）でない: {raw.get('services')!r}")
    prefix_env = raw.get("prefix_env")
    if not isinstance(prefix_env, str) or not _ENV_NAME.match(prefix_env):
        errors.append(f"{_WHERE}.prefix_env が環境変数の名前の形（[A-Za-z_][A-Za-z0-9_]*）でない: {prefix_env!r}")
    drop_command = raw.get("drop_command")
    if not isinstance(drop_command, str) or not drop_command:
        # コマンドの文字列は資格情報を含みうるので、値を載せない
        errors.append(f"{_WHERE}.drop_command が空でない文字列でない")
    # 誤りが無ければ後ろの 4 つは必ず成り立つ（型の絞り込みのために並べる）
    if errors or files is None or services is None or not isinstance(prefix_env, str) or not isinstance(drop_command, str):
        raise StoreError("共用のストアの設定が誤っている: " + "; ".join(errors))
    network = section.get("shared_network")
    return Store(str(raw["project"]), files, services, prefix_env, drop_command, network if isinstance(network, str) else "")


def _file_args(store: Store, main_dir: Path) -> list[str]:
    """`compose_files` を `-f <実体の絶対パス>` の並びにする。外・symlink・無いファイルを指せば `StoreError`。"""
    root = os.path.realpath(main_dir)
    out: list[str] = []
    for rel in store.compose_files:
        full = main_dir / rel
        if not deps.safe_relative(rel):
            raise StoreError(f"{_WHERE}.compose_files がメインディレクトリの外を指す: {rel}")
        if full.is_symlink():
            raise StoreError(f"{_WHERE}.compose_files が symlink を指す: {rel}")
        real = os.path.realpath(full)
        if not real.startswith(root + os.sep):
            raise StoreError(f"{_WHERE}.compose_files の実体がメインディレクトリの外にある: {rel}")
        if not full.is_file():
            raise StoreError(f"{_WHERE}.compose_files のファイルが無い: {rel}")
        out += ["-f", real]
    return out
