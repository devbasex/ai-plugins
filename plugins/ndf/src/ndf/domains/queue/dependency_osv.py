"""公開のレジストリから取得していると分かる依存のバージョンの脆弱性を、OSV（`api.osv.dev`）に問い合わせる（#7716。決定 3・5）。

送るのは、レジストリの種類・依存の名前・バージョンの 3 つだけである。取得元に独自のレジストリが 1 つでもあるか、取得元が分からない依存は送らない
（git とパスの依存は、公開のレジストリの種類を持たない）。
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from typing import Any, NamedTuple, Optional
from urllib.parse import urlsplit

from packaging.utils import canonicalize_name

from ndf.adapters import http
from ndf.contracts import limits
from ndf.domains.queue.dependency_version import to_ordered

LIMIT = "queue.dependency-osv"
URL = "https://api.osv.dev/v1"
# 判断の資料を読んだ所としての名前。認証なしでだれでも読める公開の一覧なので、記録は公開と数える
SOURCE = "OSV"
# Renovate の `datasource` → OSV の種類と、公開のレジストリのホスト
_PUBLIC = {"npm": ("npm", "registry.npmjs.org"), "pypi": ("PyPI", "pypi.org")}


class Package(NamedTuple):
    """問い合わせる依存 1 件。"""

    ecosystem: str
    name: str
    version: str


class Vulnerability(NamedTuple):
    """脆弱性 1 件。`fixed` は、今のバージョンより新しい、直ったバージョンのうち最も古いもの（分からなければ None）。"""

    id: str
    summary: str
    fixed: Optional[str]


def public_package(row: Mapping[str, Any], version: str) -> Optional[Package]:
    """依存の行が公開のレジストリから取得していると分かれば、バージョン `version` の問い合わせる形。分からなければ None。"""
    known = _PUBLIC.get(row.get("datasource"))  # type: ignore[arg-type]
    if known is None or not row.get("registryUrl"):
        return None
    ecosystem, host = known
    places = [row["registryUrl"], *(row.get("registryUrls") or ()), *(row.get("fileRegistryUrls") or ())]  # noqa: NDF501 外部コマンド: Renovate は無い項目を省く
    return Package(ecosystem, row["packageName"], version) if all(urlsplit(url).hostname == host for url in places) else None


def find_vulnerabilities(packages: Collection[Package]) -> dict[Package, tuple[Vulnerability, ...]]:
    """脆弱性のある依存 → その脆弱性。問い合わせに失敗したら `http.PostError`。"""
    asked = sorted(set(packages))
    size = int(limits.value(LIMIT, "count"))
    hit = [package for start in range(0, len(asked), size) for package in _with_hits(asked[start : start + size])]
    # まとめての問い合わせは ID だけを返すので、当たった依存だけ中身を読む
    return {package: _details(package) for package in hit}


def _ask_osv(path: str, body: dict[str, Any]) -> dict[str, Any]:
    return http.post_json(f"{URL}/{path}", body, {}, limits.seconds(LIMIT))


def _query(package: Package) -> dict[str, Any]:
    return {"package": {"name": package.name, "ecosystem": package.ecosystem}, "version": package.version}


def _with_hits(packages: Sequence[Package]) -> list[Package]:
    results = _ask_osv("querybatch", {"queries": [_query(package) for package in packages]}).get("results")
    if not isinstance(results, list) or len(results) != len(packages):
        raise http.PostError("OSV の応答の件数が、問い合わせた件数と違う", retryable=False)
    return [package for package, row in zip(packages, results, strict=True) if row.get("vulns")]


def _details(package: Package) -> tuple[Vulnerability, ...]:
    """1 つの依存の脆弱性。同じ脆弱性の別の名前の行は、先のものだけを残す。"""
    found: list[Vulnerability] = []
    known: set[str] = set()
    for row in _ask_osv("query", _query(package)).get("vulns") or ():  # noqa: NDF501 ネットワーク: OSV は空の一覧を省く
        names = {row["id"], *(row.get("aliases") or ())}  # noqa: NDF501 ネットワーク: OSV は空の一覧を省く
        if known.isdisjoint(names):
            text = str(row.get("summary") or row.get("details") or "")  # noqa: NDF501 ネットワーク: 説明の無い行がある
            found.append(Vulnerability(row["id"], text, _oldest_fix(row, package)))
        known |= names
    return tuple(found)


def _oldest_fix(row: Mapping[str, Any], package: Package) -> Optional[str]:
    now = to_ordered(package.version)
    newer = [(key, text) for text in _fixes(row, package) if (key := to_ordered(text)) and now and key > now]
    return min(newer)[1] if newer else None


def _fixes(row: Mapping[str, Any], package: Package) -> Iterator[str]:
    """脆弱性の行に書かれた、その依存の直ったバージョン。コミットの範囲は読まない。"""
    for affected in row.get("affected") or ():  # noqa: NDF501 ネットワーク: OSV は空の一覧を省く
        named = affected.get("package") or {}  # noqa: NDF501 ネットワーク: パッケージの無い行がある
        same = canonicalize_name(str(named.get("name"))) == canonicalize_name(package.name)
        if not same or named.get("ecosystem") != package.ecosystem:
            continue
        for span in affected.get("ranges") or ():  # noqa: NDF501 ネットワーク: OSV は空の一覧を省く
            if span["type"] != "GIT":
                yield from (event["fixed"] for event in span["events"] if "fixed" in event)


def fixed_version(vulnerabilities: Sequence[Vulnerability]) -> Optional[str]:
    """すべての脆弱性が直るバージョン。直ったバージョンの分からないものは除いて選ぶ。1 つも分からなければ None。"""
    keyed = [(key, row.fixed) for row in vulnerabilities if row.fixed and (key := to_ordered(row.fixed))]
    return max(keyed)[1] if keyed else None
