"""対応の項目: NDF のバージョンが上がったとき、リポジトリの設定（`.ndf/`）で対応することの定義と、済んだかの判定（#6855。
設計は docs/ndf/detail/settings.md の「新しいバージョンへの対応」）。

項目の定義は `contracts/upgrades/items/<ID>.json` に 1 件ずつあり、リポジトリごとの記録は `.ndf/upgrades.json` にある。ここは読むだけで、
書くのは `ndf settings upgrades`（`ndf.domains.settings.upgrades`）である。設定をどこから読むか（作業場所のファイルかコミット）は、呼び手が
`Repo` で渡す。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple, Optional

from ndf import place_paths
from ndf.core import settings

# 項目の定義と、対応が不要なキーの一覧の保存先（コントラクトの保存先の下）
ITEMS, NONE = "upgrades/items", "upgrades/none"
# リポジトリの記録のファイルの名前（`.ndf/` の下）と、書く形のバージョン。1（設定の決定を持つ前の形。#7718）も読み、次に記録するときに 2 で書く
RECORD = place_paths.name_in_place("upgrades")
VERSION = 2
# 記録に書く判定
DONE, DECLINED, NOT_APPLICABLE = "done", "declined", "not_applicable"
SETTLED = (DONE, DECLINED, NOT_APPLICABLE)
# まだ決めていない項目の判定: 残る項目と、`ndf supervisor` のほかの仕組みが Issue を作る項目
OPEN, ELSEWHERE = "open", "elsewhere"


class UpgradeError(Exception):
    """記録か設定を JSON として読めない・形が違う。"""


class Record(NamedTuple):
    """リポジトリの記録（`.ndf/upgrades.json`）の中身: 項目の ID → 判定、設定のキー → 決定（#7718）、「NDF の設定を行うか」への回答（聞いていなければ None）。"""

    items: Mapping[str, Any] = MappingProxyType({})
    decisions: Mapping[str, Any] = MappingProxyType({})
    setup: Optional[Mapping[str, Any]] = None

    def written(self) -> dict[str, Any]:
        """ファイルに書く中身。いつも今の形（`VERSION`）で書く。"""
        rows = {name: value for name, value in self._asdict().items() if value is not None}
        return {"version": VERSION, **{name: dict(value) for name, value in rows.items()}}


class Repo(NamedTuple):
    """設定の読み口。`read` は `.ndf/` のファイルの名前から中身（無ければ None）を、`has` はパターンのどれかに当たるファイルがあるかを返す。

    `old_keys` は、改名表（`ndf.contracts.settings_renames`）の旧いキーが残っているかを返す。hook は改名表の読み手（jsonschema に依存する）を
    読めないので渡さない。渡さなければ、旧いキーを見る項目を判定から外す（旧いキーは、設定を読むコマンドが止まって知らせる）。"""

    read: Callable[[str], Optional[dict[str, Any]]]
    has: Callable[[Sequence[str]], bool]
    old_keys: Optional[Callable[[], bool]] = None

    def project(self) -> dict[str, Any]:
        """段階とブランチ戦略を持つ設定（`.ndf/project.json`）の中身。ファイルが無ければ空。"""
        found = self.read(settings.definition("project.phase").file)
        return {} if found is None else found


@dataclass(frozen=True)
class Item:
    """対応の項目 1 件。`keys` は受け持つ設定のキー → 定義のダイジェスト（検査だけが使う）。`set_any` のどれかを書いてあれば済み。
    `set_any` が無い項目は、旧いキーが残っていなければ済み。`record_only` の項目は、済んだかを設定から決められないので、記録があるまで残る。`files` があれば、当たるファイルのあるリポジトリだけに当てはまる。"""

    id: str
    since: str
    gain: str
    steps: str
    approval: bool
    keys: Mapping[str, str]
    initial: bool = False
    files: tuple[str, ...] = ()
    set_any: tuple[str, ...] = ()
    elsewhere: Optional[str] = None
    record_only: bool = False


class Found(NamedTuple):
    """項目 1 件の判定。`recorded` は記録の行（記録が無ければ None）。"""

    item: Item
    state: str
    recorded: Optional[Mapping[str, Any]]


def read_folder(rel: str) -> dict[str, dict[str, Any]]:
    """コントラクトの `rel` のディレクトリの、ファイルの名前（拡張子を除く）→ 中身。"""
    folder = place_paths.CONTRACTS_DIR / rel
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))}


def _item_from(name: str, raw: Mapping[str, Any]) -> Item:
    return Item(id=name, **{k: tuple(v) if isinstance(v, list) else v for k, v in raw.items()})


@cache
def all_items() -> tuple[Item, ...]:
    """項目の全部。初めの組が先で、続きは入ったバージョンの順。"""
    found = [_item_from(name, raw) for name, raw in read_folder(ITEMS).items()]
    return tuple(sorted(found, key=lambda i: (not i.initial, [int(n) for n in i.since.split(".")], i.id)))


def folder_repo(top: Path) -> Repo:
    """作業場所 `top` のファイルを読む読み口。"""

    def read(name: str) -> Optional[dict[str, Any]]:
        path = top / settings.SETTINGS_DIR / name
        return parsed_settings(name, path.read_text(encoding="utf-8")) if path.is_file() else None

    return Repo(read, lambda patterns: any(next(top.glob(p), None) is not None for p in patterns))


def parsed_settings(name: str, text: str) -> dict[str, Any]:
    """`.ndf/` のファイル `name` の中身 `text` のオブジェクト。形が違えば `UpgradeError`。"""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise UpgradeError(f"{settings.SETTINGS_DIR}/{name} が JSON の形でない（{exc}）") from exc
    if not isinstance(data, dict):
        raise UpgradeError(f"{settings.SETTINGS_DIR}/{name} の最上位がオブジェクトでない")
    return data


def whole_record(repo: Repo) -> Record:
    """記録の全体。記録が無ければ空の記録。バージョン 1 は、設定の決定が無いとして読む。"""
    data = repo.read(RECORD)
    if data is None:
        return Record()
    given = {name: data[name] for name in Record._fields if name in data}
    # バージョンごとの、必ずある区分（1 は items だけ、2 は decisions も）
    needed = {1: Record._fields[:1], VERSION: Record._fields[:2]}.get(data.get("version"))
    if needed is None or not given.keys() >= set(needed) or not all(isinstance(rows, dict) for rows in given.values()):
        raise UpgradeError(f"{settings.SETTINGS_DIR}/{RECORD} の形が違う（読める version は 1・{VERSION}）")
    return Record(**given)


def decided_rows(repo: Repo) -> Mapping[str, Any]:
    """対応の記録の行（項目の ID → 判定）。記録が無ければ空。知らない ID の行も返す（前のバージョンへ戻したときに失わない）。"""
    return whole_record(repo).items


def _is_set(repo: Repo, key: str) -> bool:
    found = settings.definition(key)
    data = repo.read(found.file)
    return data is not None and settings.value_at(data, found.pointer)[0]


def is_done(item: Item, repo: Repo) -> bool:
    """今の設定で、項目の対応が済んでいるか。"""
    if item.record_only:
        return False
    return any(_is_set(repo, key) for key in item.set_any) if item.set_any else repo.old_keys is not None and not repo.old_keys()


def _state_now(item: Item, repo: Repo) -> str:
    if item.files and not repo.has(item.files):
        return NOT_APPLICABLE
    if is_done(item, repo):
        return DONE
    return OPEN if item.elsewhere is None else ELSEWHERE


def survey_items(repo: Repo) -> list[Found]:
    """項目ごとの判定。記録があればその判定を使い、無ければ今の設定から決める。"""
    rows = decided_rows(repo)
    shown = [i for i in all_items() if i.set_any or i.record_only or repo.old_keys is not None]
    return [Found(i, rows[i.id]["state"], rows[i.id]) if i.id in rows else Found(i, _state_now(i, repo), None) for i in shown]


def open_items(repo: Repo) -> list[Item]:
    """残る項目（記録が無く、当てはまり、まだ済んでいないもの）。"""
    return [f.item for f in survey_items(repo) if f.state == OPEN]


def has_ndf_settings(repo: Repo) -> bool:
    """リポジトリの設定のファイルが 1 つでもあるか。NDF を使っていないリポジトリに案内を出さないために見る。"""
    return any(repo.read(name) is not None for name in {found.file for found in settings.definitions().values()})
