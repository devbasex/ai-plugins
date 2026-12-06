"""`land`（`ndf release-steps merge`）が本番の PR の版数を比べるための、版数の保存先の候補（`version_rows`）と版数の読み方
（`read_version`）。プラグインの保存先は、マーケットプレイスの登録からプラグインの定義の位置を求める（`manifest_paths`）。

`land` が 1000 行の上限を超えないよう分けた。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Optional

from ndf.core import json_pointer
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import plugins
from ndf.domains.release import version_store as store_mod
from ndf.domains.release.plugins import CLAUDE_MANIFEST, MARKETPLACE, PLUGINS_DIR


def manifest_paths(strategy: Strategy, show: Callable[[str], Optional[str]]) -> list[str]:
    """版数の保存先が `plugin` のとき、版数を持つプラグインの定義の候補。

    保存先は `plugins.load` と同じく、`show` で読んだマーケットプレイスの登録の `source` から求める（`./tools/kit` などの
    配置も読む）。登録を読めない・名前の行が無いときは、10 系の `land_read.manifest_paths` と同じ `plugins/<名前>` と根の候補。"""
    name = strategy.release_plugin
    manifest = CLAUDE_MANIFEST.as_posix()
    if not name:
        return [manifest]
    text = show(MARKETPLACE.as_posix())
    try:
        data = json.loads(text) if text is not None else None
        found = plugins.by_name(plugins.entries(data)) if isinstance(data, dict) else {}
    except (ValueError, plugins.PluginsError):
        found = {}
    if name in found:
        # 根に置いたプラグイン（source が `./`）は dir が空で、定義は根の `manifest` そのもの
        return ["/".join(filter(None, [found[name].dir, manifest]))]
    return [f"{PLUGINS_DIR}/{name}/{manifest}", manifest]


# JSON の位置で版数を持つ保存先の種類（ほかの種類は版数の衝突を確かめない）
JSON_STORES = (store_mod.PluginStore.kind, store_mod.JsonStore.kind)


def version_rows(strategy: Strategy, show: Callable[[str], Optional[str]]) -> list[tuple[str, str]]:
    """版数を引く候補（ファイルのパスと JSON Pointer）。JSON の位置を持たない保存先（`pubspec`・`tag`・`none`）なら空
    （#3615 の決定 11。保存先のアダプターへ移すのは #3572）。`plugin` の保存先の解決は `show` でマーケットプレイスの登録を読むため、
    `land` 1 回につき本番の HEAD で 1 度だけ求めて使い回す。"""
    store = strategy.version_store
    if store["kind"] not in JSON_STORES:
        return []
    if store["kind"] == "plugin":
        return [(p, "/version") for p in manifest_paths(strategy, show)]
    return [(store["path"], store["pointer"])]


def read_version(rows: list[tuple[str, str]], show: Callable[[str], Optional[str]]) -> Optional[str]:
    """候補 `rows`（`version_rows`）のうち `show` で読める最初のファイルの版数（10 系の `land_read.store_version` と同じ）。
    候補が無い（保存先が `none`）・読めないときは None。"""
    for path, pointer in rows:
        text = show(path)
        if text is None:
            continue
        try:
            doc = json.loads(text)
        except ValueError:  # noqa: NDF401 ファイル: JSON として読めない版数のファイルは版数を比べられない（None。版上げとして確かめる）
            return None
        _, value = json_pointer.resolve(doc, pointer)
        return value if isinstance(value, str) and value else None
    return None
