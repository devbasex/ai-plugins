"""計画が同時に流す `ndf run` の数の上限: 設定のキー `queue.concurrency`（所有PC）に持ち、回っている計画を止めずに変える
（#5997・#6247）。前のバージョンが状態の保存先に覚えた値（`queue/concurrency.json`）と、廃止したコンテナのスコープに書いた値（#6435）は
`adopt_old_limit` が所有PC へ移して消す。

キューから新しく始めるのをやめる、流している数とマージを待つ数の合計は、設定のキー `queue.merge_full`（所有PC）で決める。書かなければ
同時に流す上限の 2 倍で、書けば上限が下がっても変わらない（#6820）。"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from ndf.core import settings
from ndf.core.json_files import read_json
from ndf.domains.settings import write

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

KEY = "queue.concurrency"
# 前のバージョンが状態の保存先に覚えた上限のファイル
OLD_FILE = "concurrency.json"
# 計画の、この周で使う上限の項目（前のバージョンのファイルの項目も同じ名前）
LIMIT = "concurrency"
# 新しく始めるのをやめる合計の設定のキーと、計画の、この周で使う値の項目（設定に書いていなければ None）
MERGE_FULL_KEY, MERGE_LIMIT = "queue.merge_full", "merge_limit"


def saved_limit(env: Mapping[str, str]) -> Optional[int]:
    """設定に書いた上限。どこにも書いていなければ None。設定のファイルが読めなければ `settings.SettingsError`。"""
    got = settings.Settings(None, None, env).resolve(KEY)
    return None if got.scope == settings.DEFAULT else int(got.value)


def saved_merge_limit(env: Mapping[str, str]) -> Optional[int]:
    """設定に書いた、新しく始めるのをやめる合計。どこにも書いていなければ None。"""
    found = settings.Settings(None, None, env).resolve(MERGE_FULL_KEY).value
    return None if found is None else int(found)


def merge_limit(state: Mapping[str, Any], limit: int) -> int:
    """この周で、新しく始めるのをやめる合計。設定に無ければ、同時に流す上限 `limit` の 2 倍（#6641・#6820）。"""
    found = state.get(MERGE_LIMIT)  # 前の形の計画の途中の周には項目が無い
    return 2 * limit if found is None else int(found)


def set_limit(env: Mapping[str, str], limit: int) -> None:
    """所有PC に上限を書く（コンテナの中では所有PC のコピー）。回っている計画は次の読み直しで使う。"""
    write.remember(env, KEY, limit)


def adopt_old_limit(folder: Path, env: Mapping[str, str]) -> None:
    """前のバージョンが覚えた上限とコンテナのスコープの上限があれば、所有PC へ移して消す。移す先に値があれば移す先を残す。"""
    write.adopt_retired(env, KEY)
    found = read_json(folder / OLD_FILE)
    if found is not None and LIMIT in found:
        write.adopt(settings.Settings(None, None, env), KEY, settings.PC, found[LIMIT])
    (folder / OLD_FILE).unlink(missing_ok=True)


def effective_limit(state: Mapping[str, Any], world: World) -> int:
    """この周で使う上限。前の形の計画の途中の周には項目が無いので、起動したときの数を使う。"""
    found = state.get(LIMIT)
    return world.concurrency if found is None else int(found)
