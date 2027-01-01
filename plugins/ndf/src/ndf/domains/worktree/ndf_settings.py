"""worktree の運用の設定（`.ndf/worktree.json` と個人設定 `.ndf/worktree.local.json`）を読む。

設定はメインディレクトリから読む（どの worktree から打っても同じ設定になる）。共有設定の位置は、保存先の表の行
（`ndf-files` の `worktree` の列 `main_keys`）から `core.places` が返し、個人設定の位置は設定の部品が決める。

- 共有設定が無ければ `None`（worktree の運用を使わないリポジトリ）。読めない・バージョンが違えば `NdfSettingsError`
- 個人設定は、設定の部品（`core.settings`）がキーごとの定義（置けるスコープ・重ね方）で重ねる。個人設定に置けるのは
  `follow_branch`・`localenv`・`testenv`（`expose`・`shared_store` を除く）だけで、置けないキーの値は `local_ignored` に載せる。
  個人設定が読めない・形が違えば、ほかの設定と同じく既定へ倒さずに `NdfSettingsError` で止まる

スプリントの起点と PR のマージ先は、worktree の設定ではなくブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）
から読む（`strategy`。`Strategy.sprint_start_ref`）。スプリントの開始時にはセクションの全体を
状態の保存先へスナップショットを書き（`write_start_snapshot`）、スプリントの中の部品はスナップショットを読む（`read_snapshot`）。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import settings_renames
from ndf.core import branch_strategy as bs
from ndf.core import places, settings
from ndf.domains.worktree import atomic, guard_decide

# 読める設定のバージョン（使えるかの規則は hook と共有する `guard_decide.worktree_usable`）
VERSION = guard_decide.WORKTREE_VERSION
# 設定の部品のキーの名前の接頭辞（`worktree.testenv` など）
KEY_PREFIX = "worktree."
# セクションの名前（依存の用意・ローカルの動作検証・テスト環境）
DEPS = "deps"
LOCALENV = "localenv"
TESTENV = "testenv"
MAX_RUNNING = "max_running"
SHARED_STORE = "shared_store"
# スプリントの開始時のスナップショットを置く状態のファイルの名前（状態の保存先の下）
SNAPSHOT_FILE = "branch-strategy.json"


class NdfSettingsError(Exception):
    """共有設定が読めない（JSON でない・オブジェクトでない・バージョンが違う・値の形が違う）。"""


def shared_file(main_dir: Path) -> Path:
    """共有設定を読む位置。求められなければ `NdfSettingsError`。"""
    try:
        return places.settings_path("worktree", main_dir)
    except places.PlaceError as exc:
        raise NdfSettingsError(str(exc)) from None


@dataclass(frozen=True)
class NdfSettings:
    """重ねた後の設定。`raw` は共有設定に個人設定の許した項目を重ねた値。"""

    raw: dict[str, Any]
    local_ignored: tuple[str, ...] = ()

    def section(self, name: str) -> Optional[dict[str, Any]]:
        """セクション（`deps`・`localenv`・`testenv` など）の値。無い・オブジェクトでなければ `None`。"""
        value = self.raw.get(name)
        return value if isinstance(value, dict) else None

    @property
    def max_running(self) -> Optional[int]:
        """動かしておく割り当ての無い環境の数の上限（`testenv.max_running`）。無ければ `None`、形が違えば `NdfSettingsError`。"""
        section = self.section(TESTENV)
        value = section.get(MAX_RUNNING) if section is not None else None
        if value is not None and (type(value) is not int or value < 1):
            raise NdfSettingsError(f"{TESTENV}.{MAX_RUNNING} は 1 以上の整数で書く: {value!r}")
        return value

    @property
    def follow_branch(self) -> bool:
        return self.raw.get("follow_branch") is True


def read_object(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NdfSettingsError(f"{path} を読めない: {exc}") from exc
    if not isinstance(data, dict):
        raise NdfSettingsError(f"{path} が JSON のオブジェクトでない")
    return data


def _with_local(main_dir: Path, data: dict[str, Any]) -> NdfSettings:
    """共有設定 `data` に、個人設定に置けるキーの値を設定の部品の重ね方で重ねる。

    個人設定に置けるキーは最上位の項目だけなので、そのキーの解いた値で共有設定の項目を置き換える。`deep` のキーの解いた値は
    別のキー（`testenv.expose` など）を除いているので、共有設定のその値を戻す。個人設定に置けないキーに書いた値は、名前を
    `local_ignored` に載せる。"""
    opened = settings.opened_from(main_dir, os.environ)
    raw = dict(data)
    ignored: list[str] = []
    try:
        for key, found in settings.definitions().items():
            if not key.startswith(KEY_PREFIX):
                continue
            if settings.LOCAL not in found.rules.scopes:
                # 形は使う側が確かめる（`deps` の手順・ディスクの空きの下限など）。ここでは個人設定に値があるかだけを見る
                ignored += [".".join(found.pointer) for w in opened.written(found) if w.scope == settings.LOCAL]
                continue
            got = opened.resolve(key)
            if settings.LOCAL not in (got.scope, *got.merged):
                continue
            top = found.pointer[0]
            shared = data.get(top)
            kept = {k: shared[k] for k in found.apart if k in shared} if isinstance(shared, dict) else {}
            raw[top] = {**got.value, **kept} if isinstance(got.value, dict) else got.value
    except settings.SettingsError as exc:
        raise NdfSettingsError(str(exc)) from None
    return NdfSettings(raw, tuple(ignored))


def load(main_dir: Path) -> Optional[NdfSettings]:
    """メインディレクトリの設定。共有設定が無ければ `None`。バージョンが違えば既定へ倒さずに `NdfSettingsError`。"""
    shared = shared_file(main_dir)
    if not shared.exists():
        return None
    data = read_object(shared)
    if not guard_decide.worktree_usable(data):
        raise NdfSettingsError(f"{shared} の version が {VERSION} でない: {data.get('version')!r}")
    return _with_local(main_dir, data)


def strategy(main_dir: Path) -> bs.Strategy:
    """ブランチ戦略の設定（メインディレクトリの `.ndf/project.json` の `branch_strategy`）。

    セクションが無い・スキーマに落ちる・旧い 4 か所にキーが残るときは `NdfSettingsError`（既定ブランチへ倒さない）。
    """
    try:
        return bs.load(main_dir)
    except bs.StrategyError as exc:
        raise NdfSettingsError(exc.reason) from None


def sprint_start(main_dir: Path) -> str:
    """スプリントの起点（ブランチの名前）（`Strategy.sprint_start_ref`）。"""
    return strategy(main_dir).sprint_start_ref()


def snapshot_file(state_dir: Path) -> Path:
    return Path(state_dir) / SNAPSHOT_FILE


def _checked_snapshot(path: Path) -> dict[str, Any]:
    """形を確かめたスナップショット。前のバージョンが書いた、消した項目の残るスナップショットも、その項目を除いて読む（#8026）。"""
    snap = read_object(path)
    section = settings_renames.without_dropped("project", {bs.SECTION: snap.get("section")})[bs.SECTION]
    failed = bs.validate(section)
    if not isinstance(section, dict) or failed:
        where = "、".join(f"{f['rule']} `{f['pointer'] or '/'}`" for f in failed)
        detail = f"（{where}）" if where else ""
        raise NdfSettingsError(f"{path} はスプリントの開始時のスナップショットの形でない{detail}。スプリントを始め直す")
    return {**snap, "section": section}


def read_snapshot(path: Path) -> bs.Strategy:
    """スナップショット（`write_start_snapshot` が書いたファイル）のセクションを、スキーマで検査して型にする。"""
    return bs.Strategy(_checked_snapshot(path)["section"])


def write_start_snapshot(main_dir: Path, state_dir: Path) -> dict[str, Any]:
    """スプリントの開始時にセクションの全体を `<state_dir>/branch-strategy.json` へスナップショットとして書く（#3672 の決定 9）。

    スナップショットが既にあれば書き換えない（2 回目以降の呼び出しは開始時の値を保つ）。戻り値はスナップショットのパス・書いたか・ハッシュ
    （`digest`）と、スナップショットと今のセクションの違うキーの位置（`changed`。I13）。セクションが読めなければ `NdfSettingsError`
    （スプリントを始めない）、書けなければ `OSError`。
    """
    now = strategy(main_dir)
    path = snapshot_file(state_dir)
    written = not path.exists()
    if written:
        snap = bs.snapshot(now, f"{bs.PROJECT} の {bs.SECTION}")
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic.write_text(path, json.dumps(snap, ensure_ascii=False, indent=2) + "\n")
    else:
        snap = _checked_snapshot(path)
    return {"path": str(path), "written": written, "digest": snap.get("digest"), "changed": bs.snapshot_diff(snap, now)}
