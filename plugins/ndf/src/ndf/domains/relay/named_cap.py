"""同時に動かす名前つきのラッパーとレーンの数の上限（#3989 の決定 4・#6247）。

上限の値は判定のたびに設定のキー `relay.max_named`（所有PC に置ける）から読み、どこにも書いていなければ上限の設定
`relay.max-named` の値を使う。値を持ち越さないので、動いている耐久ワークフローとリレーハブも次の判定から新しい値を使う。
消した環境変数 `NDF_RELAY_MAX_NAMED` が残っていても使わない（`ndf settings get` が `removed` として返す）。

前のバージョンが状態の保存先に覚えた値（`<状態の保存先>/relay/hub/cap.json`。前の `ndf relay cap` が書いた）と、廃止したコンテナの
スコープに書いた値（#6435）は、`adopt_old_cap` が所有PC（コンテナの中では所有PC のコピー）へ移して消す。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple, Optional

from ndf import contracts, place_paths
from ndf.contracts import limits
from ndf.core import settings
from ndf.domains.settings import write

KEY = "relay.max_named"
# 設定に書いていないときの上限の、上限の設定の名前とキー
POLICY = ("relay.max-named", "count")
# 前のバージョンのマシンの設定のファイル
OLD_FILE = "cap.json"
# リレーハブが本数の上限で断った結果の items の項目の値（耐久ワークフローの起動の手がこれを待ちとして読む。#3989 の決定 7）
REFUSAL = "max-named"
# リレーハブが、登録簿に行が無いか席が空の続きの起動（`--seated`）を断った結果の items の項目の値。頼む側は起動の許可を通して
# `--seated` を外して打ち直す（#4575 の決定 6）
NO_SEAT = "no-seat"


class NamedCapError(contracts.ContractError):
    """上限の設定が読めないか、書く値が 1 以上の整数でない。"""


class Cap(NamedTuple):
    """上限の値と、値を決めたスコープ（`pc`・`default`）。"""

    value: int
    source: str


def old_path(state_dir: Path) -> Path:
    """前のバージョンのマシンの設定のパス（リレーハブの保存先の中）。"""
    return state_dir / place_paths.rel("relay-hub") / OLD_FILE


def read(environ: Mapping[str, str]) -> Cap:
    """今効いている上限と、決めたスコープ。設定のファイルが読めなければ `NamedCapError`。"""
    try:
        got = settings.Settings(None, None, environ).resolve(KEY)
    except settings.SettingsError as exc:
        raise NamedCapError(f"上限の設定を読めない: {exc}") from exc
    return Cap(int(limits.value(*POLICY)) if got.scope == settings.DEFAULT else int(got.value), got.scope)


def write_cap(environ: Mapping[str, str], value: Optional[int]) -> None:
    """所有PC（コンテナの中では所有PC のコピー）に上限を書く。`None` なら消す（ほかのスコープか上限の設定に戻る）。書けなければ `NamedCapError`。"""
    try:
        write.remember(environ, KEY, write.UNSET if value is None else value)
    except (write.Refused, settings.SettingsError) as exc:
        raise NamedCapError(str(exc)) from exc


def adopt_old_cap(environ: Mapping[str, str], state_dir: Path) -> None:
    """前のバージョンのマシンの設定とコンテナのスコープの値があれば、所有PC へ移して消す。移す先に値があれば移す先を残す。

    前のバージョンは 1 以上の整数だけを書いたので、読めない・形の違うファイルは壊れたものとして移さずに消す。設定のファイルが読めなければ
    `NamedCapError` で止め、前のバージョンのファイルを残す。"""
    try:
        write.adopt_retired(environ, KEY)
    except (write.Refused, settings.SettingsError) as exc:
        raise NamedCapError(f"コンテナのスコープの上限を所有PC へ移せない: {exc}") from exc
    path = old_path(state_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:  # noqa: NDF401 ファイル: 前のバージョンの値が無ければ移すものが無い
        return
    except (OSError, ValueError):
        data = None  # 壊れた前のバージョンの値は移さない（設定の値で動く）
    value = data.get("max_named") if isinstance(data, dict) else None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        try:
            write.adopt(settings.Settings(None, None, environ), KEY, settings.PC, value)
        except (write.Refused, settings.SettingsError) as exc:
            raise NamedCapError(f"前のバージョンの上限 {path} を設定へ移せない: {exc}") from exc
    path.unlink(missing_ok=True)
