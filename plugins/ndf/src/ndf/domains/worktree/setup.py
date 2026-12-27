"""worktree の運用をリポジトリへ導入する: 設定を作る（`init`）・設定の状態を読む（`check`）。

worktree の運用の仕組みは、リポジトリに設定（`.ndf/worktree.json`）があるときだけ動く。`init` はその設定を作る。

- `init`: 最小の設定（`{"version": 1}`）を書く。既にある設定は上書きしない（`force` を除く）。読めない設定があれば
  書かずに止める（直すか消すかは利用者が決める）。設定と保存先が symlink なら、たどらずに断る（外のファイルを書き換えない）
- 個人設定（`.ndf/worktree.local.json`）を追跡から外す行を `.git/info/exclude` に用意する（設定を作ったときも既にあったときも。
  行が無ければ足し、書き加えた内容を消さない）。足せなければ警告にする
- 書くときは同じディレクトリの一時ファイルへ書いてから付け替える（書いている途中で落ちても半端な設定を残さない）
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ndf.core import places
from ndf.domains.worktree import atomic, ndf_settings

# 設定の状態
PRESENT = "present"
ABSENT = "absent"
UNREADABLE = "not_readable"


class SetupError(Exception):
    """書けない（symlink・読めない設定・書き込みの失敗）。"""


@dataclass(frozen=True)
class State:
    state: str
    detail: str = ""
    decl: Optional[ndf_settings.NdfSettings] = None


def state(main_dir: Path) -> State:
    try:
        decl = ndf_settings.load(main_dir)
    except ndf_settings.NdfSettingsError as exc:
        return State(UNREADABLE, str(exc))
    return State(ABSENT) if decl is None else State(PRESENT, decl=decl)


@dataclass(frozen=True)
class Initialized:
    path: Path
    written: bool
    warnings: tuple[str, ...] = ()


def ignore_local(cwd: Path) -> tuple[str, ...]:
    """個人設定の無視の行を用意する。足せなければ警告の文を返す（呼び手は止めない）。"""
    try:
        places.prepare_file("worktree-local", cwd)
    except places.PlaceError as exc:
        return (f"個人設定を git から外せない（使うなら手で登録する）: {exc}",)
    return ()


def init(main_dir: Path, force: bool = False) -> Initialized:
    """設定を作る。既にあれば書かずに `written=False`。"""
    shared = ndf_settings.shared_file(main_dir)
    if not force:
        got = state(main_dir)
        if got.state == PRESENT:
            return Initialized(shared, False, ignore_local(main_dir))
        if got.state == UNREADABLE:
            raise SetupError(f"{got.detail}。中身を直すか、要らなければ消してから init を打ち直す")
    for p in (shared.parent, shared):
        if p.is_symlink():
            raise SetupError(f"{p} が symlink（たどらずに終わる）")
    shared.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_text(shared, json.dumps({"version": ndf_settings.VERSION}, indent=2) + "\n")
    ndf_settings.load(main_dir)
    return Initialized(shared, True, ignore_local(main_dir))
