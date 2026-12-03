"""タグ・リリースブランチの名前を、設定の書式から作り、名前から読み戻す（純粋な関数。#3615 の決定 4）。

書式は設定 `.ndf/project.json` の `branch_strategy.release` の 2 つのキーで受ける。置き換えの語は `{plugin}`（バージョンの単位の名前）・
`{version}`（バージョン）である。

| キー | 既定 | 例 |
| --- | --- | --- |
| `tag` | 無し（必須のキー。`null` はタグを作らない） | `v{version}`・`{plugin}@{version}` |
| `branch` | `DEFAULT_BRANCH` | `rel-{version}` |

名前を読み戻すときは、置き換えの語の外を正規表現の文字としてエスケープし、全体一致で読む。書式に合わない名前は読まない（I3）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Optional

import semver

from ndf.core import branch_strategy
from ndf.domains.release import version_decide

# リリースブランチの名前の既定（値はブランチ戦略の設定の読み口が持つ。並列開発の耐久ワークフローも同じ値を読む）
DEFAULT_BRANCH = branch_strategy.RELEASE_BRANCH_DEFAULT
# 置き換えの語
VERSION, PLUGIN = branch_strategy.VERSION_SLOT, branch_strategy.PLUGIN_SLOT
# まとめの PR（上げる単位の無いまとめたリリースの承認の対象。#5119）のブランチ名。番号は小さい順に `-` でつなぐ（設定では変えない）
BUNDLE_BRANCH = "release/bundle-{numbers}"
_BUNDLE = re.compile(r"release/bundle-(?P<numbers>[1-9][0-9]*(?:-[1-9][0-9]*)*)")
# 置き換えの語 → 読み戻す形（`{plugin}` は単位の名前をエスケープして入れるのでここに持たない）
_VERSION_FORM = r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
_PLACEHOLDER = re.compile(r"\{(?:version|plugin)\}")


class FormatMismatch(version_decide.VersionError):
    """名前が書式に合わない（リリースブランチでない、など）。"""


def _fill(fmt: str, unit: str, version: str) -> str:
    return fmt.replace(PLUGIN, unit).replace(VERSION, version)


def _plugin_form(unit: Optional[str], again: bool) -> str:
    """`{plugin}` を置き換える形（`unit` が None なら名前付きの組 `plugin`。2 度目は同じ名前への参照）。"""
    if unit is not None:
        return re.escape(unit)
    return "(?P=plugin)" if again else r"(?P<plugin>.+?)"


def _pattern(fmt: str, unit: Optional[str]) -> re.Pattern[str]:
    """書式の置き換えの語の外をエスケープし、語を形に置き換えた全体一致の式（名前付きの組 `version` を持つ。`unit` が None なら
    どの単位の名前にも当たり、名前付きの組 `plugin` を持つ）。"""
    parts: list[str] = []
    named = False
    unit_named = False
    at = 0
    for m in _PLACEHOLDER.finditer(fmt):
        parts.append(re.escape(fmt[at : m.start()]))
        word = m.group(0)
        if word == VERSION:
            parts.append("(?P=version)" if named else f"(?P<version>{_VERSION_FORM})")
            named = True
        else:
            parts.append(_plugin_form(unit, unit_named))
            unit_named = True
        at = m.end()
    parts.append(re.escape(fmt[at:]))
    return re.compile("".join(parts))


def _read(fmt: str, unit: str, name: str) -> Optional[str]:
    m = _pattern(fmt, unit).fullmatch(name)
    if m is None or "version" not in m.groupdict() or not semver.Version.is_valid(m.group("version")):
        return None
    return m.group("version")


@dataclass(frozen=True)
class NameFormats:
    """名前の書式。`tag` が None ならタグを作らない。"""

    tag: Optional[str]
    branch: str = DEFAULT_BRANCH

    def tag_of(self, unit: str, version: str) -> Optional[str]:
        """単位と基底のバージョンのタグの名前（タグを作らない書式なら None）。"""
        if self.tag is None:
            return None
        return _fill(self.tag, unit, version_decide.base_of(version))

    def require_unit_names(self, units: Iterable[str]) -> None:
        """バージョンの単位が 2 つ以上なら、タグの書式が単位を見分けられる（`{plugin}` を含む）ことを求める。
        見分けられない書式では、別の単位のタグを自分の前のリリースとして読むので `FormatMismatch`。"""
        names = sorted(set(units))
        if len(names) < 2 or self.tag is None or PLUGIN in self.tag:
            return
        raise FormatMismatch(
            f"バージョンの単位が {len(names)} 個（{', '.join(names)}）あるのに、タグの書式 {self.tag} が {PLUGIN} を含まない"
        )

    def version_of_tag(self, unit: str, name: str) -> Optional[str]:
        """タグの名前がその単位の書式に全体一致すればバージョン。合わなければ None。"""
        return None if self.tag is None else _read(self.tag, unit, name)

    def unit_of_tag(self, name: str) -> Optional[tuple[str, str]]:
        """タグの名前を書式で読んだ (単位, バージョン)。単位を知らないタグ（消したプラグインのタグ）も読む。書式が単位を持たなければ
        単位は空文字。合わない・タグを作らない書式なら None。"""
        m = None if self.tag is None else _pattern(self.tag, None).fullmatch(name)
        if m is None or "version" not in m.groupdict() or not semver.Version.is_valid(m.group("version")):
            return None
        groups = m.groupdict()
        return (groups["plugin"] if "plugin" in groups else ""), groups["version"]

    def branch_of(self, version: str) -> str:
        """リリースブランチの名前。"""
        return _fill(self.branch, "", str(version_decide.parse(version)))

    def branch_version(self, name: str) -> Optional[str]:
        """名前がリリースブランチの書式に合えばそのバージョン。合わなければ None。"""
        return _read(self.branch, "", name)

    def version_of_branch(self, name: str) -> str:
        """リリースブランチの名前のバージョン。書式に合わなければ `FormatMismatch`。"""
        got = self.branch_version(name)
        if got is None:
            raise FormatMismatch(f"リリースブランチ（{self.branch}）でない: {name!r}")
        return got

    def is_release_branch(self, name: str) -> bool:
        """名前がリリースブランチの書式に合うか。"""
        return self.branch_version(name) is not None

    def is_assembled_branch(self, name: str) -> bool:
        """名前が組み立てが作るブランチ（リリースブランチの書式か、まとめの PR の書式）に合うか。"""
        return self.is_release_branch(name) or bundle_numbers(name) is not None


def formats_of(release: Mapping[str, Any]) -> NameFormats:
    """設定の `release` のセクションの書式（`branch` が無ければ既定）。"""
    return NameFormats(release["tag"], release["branch"] if "branch" in release else DEFAULT_BRANCH)


def bundle_branch(numbers: Iterable[int]) -> str:
    """まとめの PR のブランチ名（番号を小さい順に `-` でつなぐ）。番号が空なら `ValueError`。"""
    found = sorted(set(numbers))
    if not found:
        raise ValueError("まとめの PR のブランチ名には 1 つ以上の PR の番号が要る")
    return BUNDLE_BRANCH.format(numbers="-".join(str(n) for n in found))


def bundle_numbers(name: str) -> Optional[tuple[int, ...]]:
    """ブランチ名がまとめの PR の書式なら番号の並び、違えば None。"""
    m = _BUNDLE.fullmatch(name)
    return tuple(int(n) for n in m.group("numbers").split("-")) if m is not None else None


def highest_tag(formats: NameFormats, unit: str, tags: Iterable[str]) -> Optional[tuple[str, str]]:
    """その単位の書式に合い、接尾辞の無い最も大きいバージョンの (タグ, バージョン)。無ければ None。"""
    found = []
    for name in tags:
        got = formats.version_of_tag(unit, name)
        if got is not None and not version_decide.is_dev(got):
            found.append((version_decide.parse(got), name))
    if not found:
        return None
    top, name = max(found)
    return name, str(top)
