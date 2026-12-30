"""テストのスロットの上限の値（#2711 のコントラクト「設定 `.ndf/resources.json`」・決定 5）。

値は設定のキー `resources.test_slots.*`（#6716）で、スコープの重ね方と既定は設定の部品（`ndf.core.settings`）が決める。
リポジトリの値はメインディレクトリの `.ndf/resources.json` から読み、そこに無ければ、呼ばれた位置から根へ向かって最初に
見つかるもの（`ndf.testing.declared.find_setting`）を読む。作業場所にだけあるファイルと、git の外の `.ndf/` も効かせるためである。
"""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from ndf import slot_pool, values
from ndf.contracts import limits as policies
from ndf.core import settings
from ndf.testing import weight
from ndf.testing.capacity import test_weight_mib
from ndf.testing.declared import composer_scripts, find_setting, load_lint_suites

RESOURCES_FILE = "resources.json"
SECTION = "test_slots"
# 設定のキーの、項目の名前の前の部分
KEY_PREFIX = f"resources.{SECTION}."
# 静的解析のスロットのセクション。無ければ静的解析は待たせない（#6714）
LINT_SECTION = "lint_slots"
# 並列の指定の無い範囲のテストもスロットに入れるかのキー（真偽値。既定は入れない。#6374）
SCOPED_KEY = "scoped"
# 待ちの上限の項目と、書いていないときの方針（contracts/limits/）
WAIT_KEY = "wait_limit_seconds"
WAIT_POLICY = "test-slots.wait"


class SlotConfigError(Exception):
    """設定の値が誤っている。`items` に直す箇所を持つ。"""

    def __init__(self, message: str, items: list[str]):
        super().__init__(message)
        self.items = items


@dataclass(frozen=True)
class Limits:
    max_runs: int
    memory_floor_mib: int
    wait_limit_seconds: int

    @property
    def capacity_mib(self) -> int:
        """重い起動のスロットの容量。テスト `max_runs` 本の重みの合計で、LLM の CLI もこの中で数える（#3368）。"""
        return self.max_runs * test_weight_mib()


@dataclass(frozen=True)
class LintSlots:
    """設定の `lint_slots`: 同時に流す静的解析の本数と、待たせる suite の名前（None なら静的解析の suite すべて）。"""

    max_runs: int = 1
    suites: tuple[str, ...] | None = None


# 設定のキー（Limits のフィールドの名前と同じ）
_LIMIT_KEYS = tuple(f.name for f in dataclasses.fields(Limits))


def load_limits(cwd: Path) -> Limits:
    """設定と既定から上限を決める。誤った値は既定へ落とさず `SlotConfigError` を送る。"""
    found = _resolved(cwd, _LIMIT_KEYS)
    chosen = {name: one.value for name, one in found.items()}
    if found[WAIT_KEY].scope == settings.DEFAULT:
        chosen[WAIT_KEY] = int(policies.seconds(WAIT_POLICY))
    return Limits(**chosen)


def load_scoped(cwd: Path) -> bool:
    """設定の `test_slots.scoped`（範囲のテストもスロットに入れるか）。無ければ偽。真偽値でなければ `SlotConfigError`。"""
    return _resolved(cwd, (SCOPED_KEY,))[SCOPED_KEY].value


def _resolved(cwd: Path, names: Iterable[str]) -> dict[str, settings.Resolved]:
    """`test_slots` の項目 `names` の、今効いている値と決めたスコープ。誤った値は、直す箇所をすべて並べた `SlotConfigError` にする。"""
    opened = _settings_from(cwd)
    found: dict[str, settings.Resolved] = {}
    errors: list[str] = []
    for name in names:
        try:
            found[name] = opened.resolve(KEY_PREFIX + name)
        except settings.SettingsError as exc:
            errors.append(str(exc))
    if errors:
        errors = list(dict.fromkeys(errors))  # 読めないファイルは、どの項目でも同じ文になる
        raise SlotConfigError(f"スロットの設定が誤っている: {'; '.join(errors)}", errors)
    return found


def _settings_from(cwd: Path) -> settings.Settings:
    """`cwd` から見た設定。メインディレクトリに `.ndf/resources.json` が無ければ、根へ向かって見つかった `.ndf/` を使う。"""
    opened = settings.opened_from(cwd, os.environ)
    if opened.main is not None and (opened.main / settings.SETTINGS_DIR / RESOURCES_FILE).is_file():
        return opened
    path = find_setting(cwd, RESOURCES_FILE)
    return opened if path is None else settings.Settings(path.parent.parent, path.parent.parent, os.environ)


def load_lint_slots(cwd: Path) -> LintSlots | None:
    """設定の `lint_slots`。無ければ None（静的解析を待たせない）。誤った値は `SlotConfigError`。"""
    path = find_setting(cwd, RESOURCES_FILE)
    section = None if path is None else _section(path, LINT_SECTION)
    if path is None or section is None:
        return None
    errors: list[str] = []
    runs = section.get("max_runs")
    if runs is not None and (not values.is_int(runs) or runs < 1):
        errors.append(f"{path}: {LINT_SECTION}.max_runs は 1 以上の整数にする（今の値: {runs!r}）")
    names = section.get("suites")
    if names is not None and not (isinstance(names, list) and all(isinstance(n, str) for n in names)):
        errors.append(f"{path}: {LINT_SECTION}.suites は suite の名前の並びにする（今の値: {names!r}）")
    if errors:
        raise SlotConfigError(f"設定の値が誤っている: {path}", errors)
    return LintSlots(1 if runs is None else runs, None if names is None else tuple(names))


def lint_kind(command: str | Sequence[str], cwd: Path) -> str | None:
    """設定（`lint_slots`）が待たせる静的解析なら `slot_pool.LINT_KIND`、ほかは None。誤った設定は `SlotConfigError`。"""
    lint = load_lint_slots(cwd)
    if lint is None:
        return None
    suites = [s for s in load_lint_suites(cwd) if lint.suites is None or s.get("name") in lint.suites]
    return slot_pool.LINT_KIND if weight.is_lint(command, suites, scripts=composer_scripts(cwd)) else None


def _section(path: Path, name: str) -> dict | None:
    """設定のセクション `name`。セクションが無ければ None。読めない・形が違えば `SlotConfigError`。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SlotConfigError(f"設定を読めない: {path}", [f"{path}: JSON として読めない（{exc}）"]) from exc
    if isinstance(data, dict) and name not in data:
        return None
    section = data[name] if isinstance(data, dict) else None
    if not isinstance(section, dict):
        raise SlotConfigError(f"設定の形が違う: {path}", [f"{path}: {name} はオブジェクトにする"])
    return section
