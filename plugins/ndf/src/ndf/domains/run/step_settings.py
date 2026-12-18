"""`ndf run` が設定から読む値（#6247。設計は docs/ndf/detail/settings.md）。

直す回数の上限（`run.repairs`・`run.conflicts`）は起動のときに、工程の時間の上限・モデル・考える深さ（`run.steps.<工程>.*`）は
工程を始めるたびに、工程の定義へ重ねる。どこにも書いていない値は重ねないので、工程の定義の値のまま（モデルと考える深さは
渡さず `claude` の既定）で動く。設定のファイルが読めない・形が違えば `settings.SettingsError` で止まる（既定へ倒すと、絞った上限が外れる）。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ndf.core import settings
from ndf.domains.run import start_conditions

# 起動のときに重ねるキー（`run.<工程の定義の最上位の項目>`。設定のスキーマの `run` の直下で、工程ごとの `steps` を除く）
RUN = "run."
# 工程を始めるたびに重ねる、工程の定義の項目（モデルと考える深さは工程の定義に無く、書いたときだけ足す）
STEP_FIELDS = ("seconds", "model", "effort")
# 確認を済みとする時点のキー（#6454）と、検証環境で確かめたら済みとする値
SETTLED_KEY = "verify.settled_at"
STAGING = "staging"
# build の AI へ渡す、確認を済みとする時点ごとの決まり（リリースして確かめる今の動きは何も足さない）
SETTLE_RULES = {
    "release": "",
    STAGING: (
        "このリポジトリは、確認を本番のリリースの前に検証環境で済ませる（設定の verify.settled_at が staging）。"
        "後から確かめる条件は、マージの後に検証環境で確かめる行（check:）で書き、"
        "リリースの後にもう一度確かめる行（リリースしたバージョンで確かめる行・リリースを待つ after:・リリース後の確認の Issue）は書かない。"
    ),
}


def opened(main: Path) -> settings.Settings:
    """メインディレクトリ `main` から見た設定。"""
    return settings.Settings(main, main, os.environ)


def _written_value(found: settings.Settings, key: str) -> tuple[bool, Any]:
    """キーがどこかに書いてあるか（既定でないか）と、解いた値。この NDF が知らないキーは書いていないとする。"""
    if key not in settings.definitions():
        return False, None
    got = found.resolve(key)
    return got.scope != settings.DEFAULT, got.value


def with_counts(workflow: Mapping[str, Any], found: settings.Settings) -> dict[str, Any]:
    """工程の定義 `workflow` に、設定に書いた直す回数の上限を重ねた写し。"""
    out = dict(workflow)
    for key in settings.definitions():
        name = key.removeprefix(RUN)
        if key.startswith(RUN) and "." not in name:
            present, value = _written_value(found, key)
            if present:
                out[name] = value
    return out


def environment_names(found: settings.Settings) -> list[str]:
    """確かめに使える環境の名前（`verify.environments`。#6386）。build の AI が `check:` の行に書く。"""
    return sorted(found.resolve(start_conditions.ENVIRONMENTS_KEY).value)


def settled_on_staging(found: settings.Settings) -> bool:
    """確認を検証環境で確かめたら済みとするリポジトリか（`verify.settled_at` が `staging`。#6454）。"""
    return found.resolve(SETTLED_KEY).value == STAGING


def settle_rule(found: settings.Settings) -> str:
    """build の AI へ渡す、確認を済みとする時点の決まり（`SETTLE_RULES`）。"""
    return SETTLE_RULES[found.resolve(SETTLED_KEY).value]


def with_step(name: str, step: Mapping[str, Any], found: settings.Settings) -> dict[str, Any]:
    """工程 `name` の定義 `step` に、設定に書いた時間の上限・モデル・考える深さを重ねた写し。"""
    out = dict(step)
    for field in STEP_FIELDS:
        present, value = _written_value(found, f"{RUN}steps.{name}.{field}")
        if present:
            out[field] = value
    return out
