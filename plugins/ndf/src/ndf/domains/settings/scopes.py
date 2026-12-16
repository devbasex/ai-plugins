"""`ndf settings schema`・`list`・`get`: キーの定義と、今効いている値・決めたスコープ・使わなかった値を返す（#6247）。

値を解くのは `ndf.core.settings` で、ここは場所（作業場所とメインディレクトリ）を求めて結果 JSON にする。何も書かない。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

from ndf import cli, identity
from ndf.adapters import git
from ndf.contracts import result
from ndf.core import places
from ndf.core import settings as core

TOOL = cli.tool_of("ndf.domains.settings.cli")
# 入出力の形のバージョン。項目を足すだけなら上げず、消すか意味を変えるときに上げる
IO_FORMAT = 1
# スキーマからそのまま返す、値の形の決まり
SHAPE = ("type", "enum", "minimum", "exclusiveMinimum", "maximum", "exclusiveMaximum", "pattern", "description")


def _stamp() -> dict[str, Any]:
    return {"format": IO_FORMAT, "ndf_version": identity.version_of(identity.ROOT)}


def _opened(root: Path) -> core.Settings:
    """`root` から見た設定。git のリポジトリの外なら、リポジトリと個人設定の無い設定。"""
    here = root.resolve()
    if not here.is_dir():
        raise core.SettingsError(f"ディレクトリが無い: {root}")
    if not any((base / ".git").exists() for base in (here, *here.parents)):
        return core.Settings(None, None, os.environ)
    try:
        return core.Settings(git.repo_roots(here).top, places.main_dir(here), os.environ)
    except (git.GitError, places.PlaceError) as exc:
        raise core.SettingsError(f"{root} のリポジトリの場所を求められない: {exc}") from exc


def _definition_item(found: core.Definition) -> dict[str, Any]:
    rules = found.rules
    optional = {"writer": rules.writer, "unit": rules.unit, "description_en": rules.description_en, "since": rules.since, "env": rules.env}
    return {
        "kind": "setting-definition",
        "key": found.key,
        **{name: found.schema[name] for name in SHAPE if name in found.schema},
        "default": core.default_of(found),
        "scopes": list(rules.scopes),
        "merge": rules.merge,
        "applies": rules.applies,
        "class": rules.class_,
        "settable": found.settable,
        "pending": rules.pending,
        **{name: value for name, value in optional.items() if value is not None},
    }


def _unused_item(one: core.Unused) -> dict[str, Any]:
    path = {} if one.written.path is None else {"path": one.written.path}
    return {"scope": one.written.scope, "value": one.written.value, **path, "reason": one.reason}


def _value_item(got: core.Resolved) -> dict[str, Any]:
    item: dict[str, Any] = {"kind": "setting", "key": got.definition.key, "value": got.value, "scope": got.scope}
    if got.path is not None:
        item["path"] = got.path
    if got.merged:
        item["merged"] = list(got.merged)
    rules = got.definition.rules
    return {**item, "applies": rules.applies, "pending": rules.pending, "unused": [_unused_item(u) for u in got.unused]}


def _unknown_item(one: core.Unused) -> dict[str, Any]:
    """知らないキー。値は、この NDF が形も中身も知らないので返さない。"""
    return {"kind": "unknown-setting", "key": one.written.value, "scope": one.written.scope, "path": one.written.path, "reason": one.reason}


def _written_items(opened: core.Settings, scope: str) -> list[dict[str, Any]]:
    """スコープ `scope` に書いてある値だけ。既定のスコープは、既定の値を持つキーの全部。"""
    out = []
    for found in core.definitions().values():
        rows = opened.written(found) if scope != core.DEFAULT else [core.Written(scope, core.default_of(found), None)]
        for one in rows:
            if one.scope == scope and one.value is not None:
                path = {} if one.path is None else {"path": one.path}
                out.append(
                    {"kind": "setting", "key": found.key, "value": one.value, "scope": scope, **path, "pending": found.rules.pending}
                )
    return out


def schema() -> dict[str, Any]:
    items = [_definition_item(found) for found in core.definitions().values()]
    return result.result(TOOL, result.OK, f"設定のキーは {len(items)} 個", items, _stamp())


def value_list(root: Path, scope: Optional[str]) -> dict[str, Any]:
    """効いている値の一覧。`scope` があれば、そのスコープに書いてある値の一覧。"""
    try:
        opened = _opened(root)
        if scope is None:
            items = [_value_item(opened.resolve(key)) for key in core.definitions()]
        else:
            items = _written_items(opened, scope)
        unknown = [_unknown_item(u) for u in opened.unknown() if scope in (None, u.written.scope)]
        metrics = {**_stamp(), "revisions": opened.revisions, "copied": opened.copied()}
    except core.SettingsError as exc:
        return result.stopped(TOOL, "invalid", str(exc))
    note = f"。知らないキーが {len(unknown)} 個ある" if unknown else ""
    return result.result(TOOL, result.OK, f"設定の値は {len(items)} 個{note}", [*items, *unknown], metrics)


def got(root: Path, key: str) -> dict[str, Any]:
    """1 つのキーの値と出どころ。"""
    try:
        opened = _opened(root)
        found = opened.resolve(key)
    except core.SettingsError as exc:
        return result.stopped(TOOL, "invalid", str(exc))
    unread = found.definition.rules.pending and found.scope != core.LAUNCH
    note = "。この値を使う側は、まだこの設定を読まない" if unread else ""
    summary = f"{key} は {found.scope} の値が効く{note}"
    return result.result(TOOL, result.OK, summary, [_value_item(found)], {**_stamp(), "revisions": opened.revisions})
