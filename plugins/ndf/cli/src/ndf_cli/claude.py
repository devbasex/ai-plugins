"""Claude Code の導入を候補にしてよいかの判定（#5214）。

導入の記録・管理の 3 つの源（サーバー管理設定のキャッシュ・MDM の plist・管理の設定のファイル）・利用者の設定・
マーケットプレイスの取得元の方針を、Claude Code と同じ規則で読む。読んだ設定は判定にだけ使い、値を出力にも記録にも載せない。
"""

from __future__ import annotations

import fnmatch
import functools
import os
import plistlib
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import places, report
from . import sources as reader  # 引数の名前 sources（管理の源の並び）と分ける


def _plugins_flags(source: Mapping[str, Any]) -> Mapping[str, Any]:
    flags = source.get("enabledPlugins")
    return flags if isinstance(flags, dict) else {}


# 源の扱いを決めるキー。これだけを持つ源は方針の項目を持たない
_SOURCE_KEYS = ("managedSourcesBehavior", "wslInheritsWindowsSettings")


def _has_policy(source: Mapping[str, Any]) -> bool:
    """方針の項目を持つか。Claude Code と同じく、値が `null` の項目は数えない。"""
    return any(k not in _SOURCE_KEYS and v is not None for k, v in source.items())


def _policy_top(sources: Sequence[Mapping[str, Any]]) -> int | None:
    """方針の項目を 1 つでも持つ最も上の源の位置（Claude Code が既定の first-wins で選ぶ源）。無ければ None。"""
    return next((i for i, source in enumerate(sources) if _has_policy(source)), None)


def _overlay(loaded: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """優先の高いものが前の並びを 1 つの源に重ねる。項目は前の値を残し、enabledPlugins はキーごとに重ねる。"""
    merged: dict[str, Any] = {}
    flags: dict[str, Any] = {}
    for source in loaded:
        merged = {**source, **merged}
        flags = {**_plugins_flags(source), **flags}
    if any("enabledPlugins" in source for source in loaded):
        merged["enabledPlugins"] = flags
    return merged


def _combine(base: Any, later: Any, name: str = "") -> Any:
    """管理の設定のファイルどうしを、Claude Code と同じ規則で重ねる（`later` が後に読むファイル）。

    単一の値は後のファイルで置き換え、一覧はつなげて重複を除き、表は項目ごとに同じ規則で重ねる。
    `extraKnownMarketplaces` は、同じ名前のマーケットプレイスだけを後のファイルの記述で丸ごと置き換える。
    """
    if isinstance(base, dict) and isinstance(later, dict):
        if name == "extraKnownMarketplaces":
            return {**base, **later}
        return {**base, **{k: _combine(base[k], v, k) if k in base else v for k, v in later.items()}}
    if isinstance(base, list) and isinstance(later, list):
        return [*base, *(item for item in later if item not in base)]
    return later


# 管理の設定のファイルを重ねるときに、値まで重ねる項目（起動の判定が源の値を読むもの）
_COMPOSED = ("enabledPlugins", "managedSourcesBehavior", "policyHelper", "strictKnownMarketplaces", "extraKnownMarketplaces")


def _compose(files: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """1 つの源のファイル（読む順）を重ねる。`_COMPOSED` 以外は方針の有無の判定にだけ使うので、後のファイルの値が `null` かだけを残す。"""
    composed: dict[str, Any] = {}
    for data in files:
        for key, value in data.items():
            if key not in _COMPOSED:
                composed[key] = True if value is not None else None
            else:
                composed[key] = _combine(composed[key], value, key) if key in composed else value
    return composed


@dataclass(frozen=True)
class Managed:
    """Claude Code の管理の源。`sources` は判定の順に重ねた 3 つの源、`raw` は読んだファイルの 1 つずつ（取得元の方針を確かめるのに使う）。"""

    sources: list[Mapping[str, Any]]
    raw: list[Mapping[str, Any]]
    remote: bool = False  # サーバー管理設定のキャッシュがあるか


# 正式名と別名。同じファイルに両方あれば、Claude Code と同じく正式名の値を使う
_ALIASES = (("strictKnownMarketplaces", "allowedMarketplaces"), ("extraKnownMarketplaces", "additionalMarketplaces"))


def _canonical(data: dict[str, Any]) -> dict[str, Any]:
    """別名のキーを正式名へ寄せる（同じファイルに両方あれば正式名を残す）。"""
    resolved = dict(data)
    for name, alias in _ALIASES:
        if alias in resolved:
            value = resolved.pop(alias)
            resolved.setdefault(name, value)
    return resolved


def _read_all(paths: Sequence[Path], parse: Callable[[bytes], Any]) -> list[dict[str, Any]] | None:
    """あるファイルを優先の順に読む。無いファイルは飛ばし、あるのに読めない・`enabledPlugins` が表でないものがあれば None。"""
    loaded: list[dict[str, Any]] = []
    for path in paths:
        data = reader.load(path, parse)
        if data is reader.ABSENT:
            continue
        if not isinstance(data, dict) or ("enabledPlugins" in data and not isinstance(data["enabledPlugins"], dict)):
            return None
        loaded.append(_canonical(data))
    return loaded


def managed_sources(remote: Path, mdm: Sequence[Path], managed: Sequence[Path]) -> Managed | None:
    """Claude Code の管理の 3 つの源（サーバー管理設定のキャッシュ・MDM の plist・管理の設定のファイル）を上から順に返す。

    無い源は空の辞書。ファイルがあるのに読めない・形が違う源が 1 つでもあれば None。
    キャッシュ `remote` の形は実物で確かめられていないので、あれば `claude_blocker` が起動を止める（読めないときは None）。
    `Managed.raw` は別名のキーを正式名へ寄せたもの。
    """
    remote_loaded = _read_all([remote], reader.parse_json)
    mdm_loaded = _read_all(mdm, plistlib.loads)
    file_loaded = _read_all(managed, reader.parse_json)  # 読む順（後のファイルが前のファイルに重なる）
    if remote_loaded is None or mdm_loaded is None or file_loaded is None:
        return None
    layered = [_overlay(remote_loaded), _overlay(mdm_loaded), _compose(file_loaded)]
    return Managed(layered, [*remote_loaded, *mdm_loaded, *file_loaded], remote=bool(remote_loaded))


def _merges(sources: Sequence[Mapping[str, Any]]) -> bool:
    """`managedSourcesBehavior` が `merge` か。この項目か方針の項目を持つ最も上の源からだけ読む（Claude Code と同じ）。"""
    behavior = next((s for s in sources if "managedSourcesBehavior" in s or _has_policy(s)), None)
    return behavior is not None and behavior.get("managedSourcesBehavior") == "merge"


def _effective(sources: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Claude Code が方針に使う源（上から順）。`first-wins` は方針の項目を持つ最も上の源だけ、`merge` は方針の項目を持つすべての源。"""
    top = _policy_top(sources)
    if top is None:
        return []
    return [s for s in sources[top:] if _has_policy(s)] if _merges(sources) else [sources[top]]


# Claude Code の判定の結果
ENABLED = "enabled"
DISABLED = "disabled"
MERGE = "merge"  # merge の組み合わせ方だけで外した。利用者の設定に項目が無い
MERGE_ADMIN = "merge-admin"  # merge の組み合わせ方だけで外した。利用者の設定が false


def claude_decision(key: str, settings: Sequence[Mapping[str, Any]], sources: Sequence[Mapping[str, Any]]) -> str:
    """Claude Code で `enabledPlugins` の `key` が有効と確かめられるか（`ENABLED`）と、外した理由。項目が無ければ `DISABLED`。

    `settings` は管理以外の設定（ローカルのプロジェクト → プロジェクト → ユーザー）を 1 回ずつ読んだ辞書の並び。
    `managedSourcesBehavior` が `merge` で、方針の項目を持つ最も上の源に `key` が無く、それより下の管理の源だけが
    `true` にしているときは、利用者の設定の値で `ENABLED`・`MERGE`・`MERGE_ADMIN` に分ける（候補が 0 件のときの案内に使う）。
    """
    if any(_plugins_flags(source).get(key) is False for source in sources):
        return DISABLED
    top = _policy_top(sources)
    if top is not None and key in _plugins_flags(sources[top]):
        return ENABLED if _plugins_flags(sources[top])[key] is True else DISABLED
    user = next((_plugins_flags(source)[key] for source in settings if key in _plugins_flags(source)), None)
    if user is True:
        return ENABLED
    lower = sources[top + 1 :] if top is not None else []
    if _merges(sources) and any(_plugins_flags(s).get(key) is True for s in lower):
        return MERGE_ADMIN if user is False else MERGE
    return DISABLED


_ALLOW_KEY = "strictKnownMarketplaces"
_BLOCK_KEY = "blockedMarketplaces"
_DECLARE_KEY = "extraKnownMarketplaces"


def claude_blocker(managed: Managed) -> str | None:
    """Claude Code のどの導入も候補にしない理由（ランチャーが確かめられない方針）。無ければ None。

    サーバー管理設定のキャッシュの形は実物で確かめていないので、キャッシュがあれば、読んだ値を判定に使わずに止める。
    `forceRemoteSettingsRefresh` は、どの管理の源にあっても効く。`policyHelper` は、`managedSourcesBehavior` によらず、
    Claude Code が選ぶ源（方針の項目を持つ最も上の源）にあるときだけ効く。
    """
    if managed.remote:
        return "形を確かめていないサーバー管理設定のキャッシュ"
    if any(source.get("forceRemoteSettingsRefresh") not in (None, False) for source in managed.raw):
        return "管理設定の forceRemoteSettingsRefresh"
    top = _policy_top(managed.sources)
    if top is not None and managed.sources[top].get("policyHelper") is not None:
        return "管理設定の policyHelper"
    return None


def _host_path(source: Mapping[str, Any]) -> tuple[str, str] | None:
    """マーケットプレイスの取得元を（ホスト、パス）にそろえる。ローカルはホストを空にする。読めない形は None。"""
    kind = source.get("source")
    if kind == "github" and isinstance(source.get("repo"), str):
        return "github.com", source["repo"].strip("/").lower()
    if kind in ("git", "url") and isinstance(source.get("url"), str):
        url = source["url"]
        scp = re.fullmatch(r"[^@/]+@([^:/]+):(.+)", url)
        host, path = (scp.group(1), scp.group(2)) if scp else (urlparse(url).hostname, urlparse(url).path)
        path = path.strip("/").lower()
        return (host or "").lower(), path.removesuffix(".git")
    if kind in ("directory", "file") and isinstance(source.get("path"), str):
        return "", source["path"]
    return None


def _source_matches(entry: Any, source: Mapping[str, Any], wide: bool) -> bool | None:
    """方針の一覧の 1 項目が取得元に当たるか。判定できない項目は None。

    `strictKnownMarketplaces`（`wide` が偽）は、完全に同じ項目と `hostPattern`・`pathPattern` だけを当たりとする。
    `blockedMarketplaces`（`wide` が真）は、`.git` の有無・ref・`github` と URL の違いを無視し、`github` の所有者の `*` も当てる。
    """
    if not isinstance(entry, dict):
        return None
    if _without_headers(entry) == _without_headers(source):  # 取得のときのヘッダーは取得元の同一性に数えない
        return True
    kind = entry.get("source")
    if kind == "skills-dir":
        return False
    own = _host_path(source)
    pattern_of = {"hostPattern": 0, "pathPattern": 1}
    if kind in pattern_of:
        pattern = entry.get(kind)
        if not isinstance(pattern, str) or own is None:
            return None
        local = own[0] == ""
        if (kind == "hostPattern") == local:  # ホストの型はリモート、パスの型はローカルの取得元だけに当てる
            return False
        try:
            return re.search(pattern, own[pattern_of[kind]]) is not None
        except re.error:
            return None
    if not wide:
        return False
    other = _host_path(entry)
    if other is None or own is None:
        return None
    return own[0] == other[0] and fnmatch.fnmatchcase(own[1], other[1].lower() if other[0] else other[1])


def _without_headers(source: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in source.items() if k != "headers"}


def _uses_marketplace_policy(managed: Managed) -> bool:
    return any(k in source for source in managed.raw for k in (_ALLOW_KEY, _BLOCK_KEY, _DECLARE_KEY))


def _declaration(name: str, managed: Managed) -> Any:
    """Claude Code が方針に使う源のうち、`extraKnownMarketplaces` で `name` を指定する最も上のものの値。無ければ `ABSENT`。"""
    for source in _effective(managed.sources):
        declared = source.get(_DECLARE_KEY)
        if isinstance(declared, dict) and name in declared:
            return declared[name]
    return reader.ABSENT


def marketplace_verdict(name: str, known: Mapping[str, Any] | None, managed: Managed) -> str | None:
    """マーケットプレイス `name` が管理者の取得元の方針で許可されると確かめられなければ、その理由。許可なら None。

    `known` は Claude Code の `known_marketplaces.json`（読めなければ None）。管理設定が `name` の取得元を指定していれば、
    登録された取得元がそれと同じことも求める（同じ名前のマーケットプレイスは管理者の取得元に置き換わる）。
    """
    if not _uses_marketplace_policy(managed):
        return None
    entry = known.get(name) if known else None
    source = entry.get("source") if isinstance(entry, dict) else None
    if not isinstance(source, dict):
        return "取得元の記録が無い"
    declared = _declaration(name, managed)
    if declared is not reader.ABSENT and (not isinstance(declared, dict) or declared.get("source") != source):
        return "管理設定が指定した取得元と違う"
    # 禁止は、どの管理の源にあっても当てる（起動しない側に倒す）
    for policy in managed.raw:
        blocked = policy.get(_BLOCK_KEY, [])  # noqa: NDF502 ファイル: 項目の無い源は何も禁止しない
        if not isinstance(blocked, list):
            return "取得元の方針を読めない"
        if any(_source_matches(e, source, wide=True) is not False for e in blocked):
            return _BLOCK_KEY
    # 許可は、Claude Code と同じく、方針に使う源のうち項目を持つ最も上の源の一覧だけで決める
    allowed = next((s[_ALLOW_KEY] for s in _effective(managed.sources) if _ALLOW_KEY in s), reader.ABSENT)
    if allowed is reader.ABSENT:
        return None
    if not isinstance(allowed, list):
        return "取得元の方針を読めない"
    return None if any(_source_matches(e, source, wide=False) for e in allowed) else _ALLOW_KEY


def _declared(name: str, managed: Managed) -> bool:
    """管理設定が `name` のマーケットプレイスの取得元を指定しているか（そのときは管理者が配った導入だけを候補にする）。"""
    return _declaration(name, managed) is not reader.ABSENT


class _Lazy(Sequence[Mapping[str, Any]]):
    """設定のファイルの並びを、判定に要るときに優先の順で 1 回ずつ読む（無い・読めないファイルは空の辞書）。"""

    def __init__(self, paths: Sequence[Path]) -> None:
        self._paths = list(paths)
        self._read: dict[int, Mapping[str, Any]] = {}

    def __len__(self) -> int:
        return len(self._paths)

    def __getitem__(self, index: Any) -> Any:
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        index = range(len(self))[index]
        if index not in self._read:
            self._read[index] = reader.json_dict(self._paths[index]) or {}
        return self._read[index]


def _claude_installs(environ: Mapping[str, str], cwd: Path) -> dict[str, list[tuple[Any, Path]]]:
    """導入の記録の `ndf@` のキーごとに、スコープが `cwd` に当てはまる導入の（スコープ、パス）。"""
    record = reader.json_dict(places.claude_dir(environ) / "plugins" / "installed_plugins.json")
    plugins = record.get("plugins") if record else None
    if not isinstance(plugins, dict):
        return {}
    found: dict[str, list[tuple[Any, Path]]] = {}
    for key, entries in plugins.items():
        if not (isinstance(key, str) and key.startswith(f"{places.PLUGIN_NAME}@") and isinstance(entries, list)):
            continue
        for item in entries:
            if not isinstance(item, dict) or not isinstance(item.get("installPath"), str):
                continue
            project_path = item.get("projectPath")
            # ユーザーと管理のスコープの導入は projectPath を持たず、すべてのプロジェクトに当てはまる
            applies = item.get("scope") in ("user", "managed") or (
                isinstance(project_path, str) and Path(project_path) in (cwd, *cwd.parents)
            )
            if applies:
                found.setdefault(key, []).append((item.get("scope"), Path(item["installPath"])))
    return found


def _managed_files(managed: Path) -> list[Path] | None:
    """管理の設定のファイルを Claude Code が読む順に並べる（`managed-settings.json` → 追加のディレクトリの `*.json` を名前の順）。

    列挙できなければ None。
    """
    try:
        names = os.listdir(managed / "managed-settings.d")
    except (FileNotFoundError, NotADirectoryError):
        names = []  # 追加の設定が無い
    except OSError:
        return None  # あるのに読めない（権限が無いなど）。追加の設定が無いとは区別する
    extras = sorted(n for n in names if n.endswith(".json") and not n.startswith("."))
    return [managed / "managed-settings.json", *(managed / "managed-settings.d" / n for n in extras)]


def _merge_note(key: str, decision: str, user_settings: Path) -> str:
    head = f"ndf: 導入済みの NDF（{key}）は、管理設定の managedSourcesBehavior が merge で、優先の低い管理設定だけが有効にしている。"
    if decision == MERGE_ADMIN:
        return (
            head + "利用者の設定に false があり、端末の ndf はこの組み合わせでは起動しない。"
            "利用者の設定は変えず、管理者に最も優先される管理設定で有効にするよう頼む"
        )
    return (
        head + "端末の ndf は、最も優先される管理設定か利用者の設定で有効と確かめられたものだけを起動する。"
        f'{user_settings} の enabledPlugins に "{key}": true を足すか、管理者に最も優先される管理設定で有効にするよう頼む'
    )


def _claude_key(
    key: str, entries: list[tuple[Any, Path]], managed: Managed, known: Mapping[str, Any] | None
) -> tuple[list[Path], str | None]:
    """1 つのキーの導入のうち取得元の方針で候補にしてよいパスと、外したときの理由（許可なら None）。"""
    name = key.partition("@")[2]
    paths = [path for _, path in entries]
    verdict = marketplace_verdict(name, known, managed)
    if verdict is not None:
        return paths, f"マーケットプレイスの取得元の方針（{verdict}）"
    if _declared(name, managed):  # 管理者が取得元を指定したマーケットプレイスは、管理者が配った導入だけ
        managed_paths = [path for scope, path in entries if scope == "managed"]
        return (
            (managed_paths, None)
            if managed_paths
            else (paths, "管理者が取得元を指定したマーケットプレイスで、管理者の配った導入が無いこと")
        )
    return paths, None


def claude_survey(environ: Mapping[str, str], cwd: Path, managed_dir: Path | None, mdm: Sequence[Path] | None) -> report.Survey:
    """Claude Code の候補と案内。管理の源・設定・取得元の記録は、要るときに 1 回だけ読み、案内も同じ結果から作る。"""
    installs = _claude_installs(environ, cwd)
    if not installs:  # 当てはまる NDF の導入が無ければ、設定をどれも読まない
        return report.Survey()
    config = places.claude_dir(environ)
    files = _managed_files(places.default_managed() if managed_dir is None else managed_dir)
    mdm = places.managed_preferences("com.anthropic.claudecode.plist") if mdm is None else mdm
    managed = None if files is None else managed_sources(config / "remote-settings.json", mdm, files)
    blocker = report.UNREADABLE if managed is None else claude_blocker(managed)
    if managed is None or blocker is not None:
        every = [path for entries in installs.values() for _, path in entries]
        return report.Survey([], [(lambda: every, report.blocked_note("Claude Code", str(blocker)))])
    # Claude Code は作業ディレクトリの .claude の設定を読む（Git のルートではない）
    settings = _Lazy([cwd / ".claude" / "settings.local.json", cwd / ".claude" / "settings.json", config / "settings.json"])
    known = reader.json_dict(config / "plugins" / "known_marketplaces.json") if _uses_marketplace_policy(managed) else None
    found = report.Survey()
    for key, entries in installs.items():
        paths, reason = _claude_key(key, entries, managed, known)
        if reason is not None:
            found.notes.append((functools.partial(list, paths), report.blocked_note(key, reason)))
            continue
        decision = claude_decision(key, settings, managed.sources)
        if decision == ENABLED:
            found.roots.extend(paths)
        elif decision in (MERGE, MERGE_ADMIN):
            found.notes.append((functools.partial(list, paths), _merge_note(key, decision, config / "settings.json")))
    return found
