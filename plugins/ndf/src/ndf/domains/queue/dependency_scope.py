"""依存の巡回で `ndf supervisor` が探す所と、探さない所を分ける（#7778。設計は `issues/7705/design.md` の決定 1・2）。

探すのは、担当が `ndf supervisor` の種類と、担当の外部サービスが動いた記録の無いディレクトリ、止まったかを決めるために 1 回だけ探す種類
（`dependency_owner.OVERDUE`）のファイルである。外部サービスの設定で人が外したファイルと依存は、サービスが動いていなくても対象にしない。
依存 1 件ごとの除外のうち、Renovate の設定のものは CLI が読むので、ここでは Dependabot の `ignore` だけを読む。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from fnmatch import fnmatchcase
from itertools import zip_longest
from typing import Any, NamedTuple, Optional

from packaging.specifiers import InvalidSpecifier, SpecifierSet

from ndf.domains.project.items import seq
from ndf.domains.queue.dependency_kinds import File, dependency_files, dependency_kind, owned_kind
from ndf.domains.queue.dependency_look import Found, Scope
from ndf.domains.queue.dependency_owner import OVERDUE, OWNER, SUPERVISOR, UNCOVERED
from ndf.domains.queue.dependency_services import Plan, Repository, dependabot_updates, same_folder
from ndf.domains.queue.dependency_version import read_numbered, to_ordered

Owners = Mapping[str, Mapping[str, Any]]
# 上げ方の指定（`version-update:semver-major` など）。当たった組の順が、変わったバージョンの桁に当たる
_LEVEL = re.compile(r"semver-(?:(major)|(minor)|(patch))$")


class Rule(NamedTuple):
    """Dependabot の `ignore` 1 件。`versions` と `depths`（変わったバージョンの桁。0 が先頭）が空なら、すべてのバージョンに当たる。"""

    kind: str
    folders: tuple[str, ...]
    name: str
    versions: tuple[str, ...]
    depths: tuple[int, ...]


def is_ours(owners: Owners, kind: str, files: Sequence[str]) -> bool:
    """担当を決める種類が `kind` で、`files` に書いた依存を、`ndf supervisor` が受け持つか。担当の表に無い種類は、扱うサービスが無いので受け持つ。"""
    if kind not in owners:
        return True
    row = owners[kind]
    return row[OWNER] == SUPERVISOR or any(f.directory in row[UNCOVERED] for f in dependency_files(files))


def dropped_files(files: Sequence[File], plans: Sequence[Plan]) -> set[str]:
    """人が外部サービスの設定で外したファイル。ほかのサービスが受け持つ種類は、サービスの分担と読んで数えない。"""
    taken = {f.path for f in files if any(f.kind in p.takes and f.path not in p.dropped for p in plans)}
    return {f.path for f in files if any(f.path in p.dropped for p in plans)} - taken


def search_scope(files: Sequence[File], owners: Owners, plans: Sequence[Plan], subs: Sequence[str]) -> Scope:
    """探す範囲。`subs` はサブリポジトリ。"""
    dropped = dropped_files(files, plans)
    left = frozenset(f.path for f in files if f.path in dropped or not (is_ours(owners, f.kind, [f.path]) or owners[f.kind][OVERDUE]))
    return Scope(
        tuple(subs), left, frozenset(k for k, row in owners.items() if not (is_ours(owners, k, []) or row[OVERDUE] or row[UNCOVERED]))
    )


def ignore_rules(repo: Repository) -> list[Rule]:
    """Dependabot の設定で、人が外した依存。設定を読めなければ空（担当の判定が、読めないことを理由に残す）。"""
    return [
        Rule(
            dependency_kind(str(row["package-ecosystem"])),
            tuple(str(d) for d in (row["directories"] if "directories" in row else [row["directory"]])),
            str(rule["dependency-name"]).lower(),
            tuple(str(v) for v in seq(rule.get("versions"))),
            tuple(found.lastindex - 1 for t in seq(rule.get("update-types")) if (found := _LEVEL.search(str(t))) and found.lastindex),
        )
        for row in dependabot_updates(repo)
        for rule in seq(row.get("ignore"))
        if "dependency-name" in rule
    ]


def is_ignored(rules: Sequence[Rule], found: Found) -> bool:
    """人が `ignore` で外した更新か。"""
    kind, folders = owned_kind(found.kind, found.files), {f.directory for f in dependency_files(found.files)} or {"/"}
    return any(
        rule.kind == kind
        and fnmatchcase(found.name.lower(), rule.name)
        and any(same_folder(written, folder) for written in rule.folders for folder in folders)
        and _matches_update(rule, found.current, str(found.new))
        for rule in rules
    )


def _matches_update(rule: Rule, current: str, new: str) -> bool:
    """`ignore` の条件が、`current` から `new` への更新に当たるか。読めない条件は、人の判断を覆さないよう当たるとする。"""
    if not rule.versions and not rule.depths:
        return True
    return any(_is_listed(text, new) for text in rule.versions) or (
        bool(rule.depths) and _changed_depth(current, new) in (*rule.depths, None)
    )


def _changed_depth(current: str, new: str) -> Optional[int]:
    """初めに変わったバージョンの桁（0 が先頭で、2 より後は 2）。読めなければ None。"""
    old, later = read_numbered(current), read_numbered(new)
    if old is None or later is None:
        return None
    pairs = zip_longest(old.numbers, later.numbers, fillvalue=0)
    return min(next((i for i, (a, b) in enumerate(pairs) if a != b), 2), 2)


def _is_listed(text: str, new: str) -> bool:
    parts = [part.strip() for part in re.sub(r"\.x\b", ".*", text).split(",")]
    version = to_ordered(new)
    try:
        wanted = SpecifierSet(",".join(part if part[:1] in "<>=!~" else f"=={part}" for part in parts))
    except InvalidSpecifier:  # noqa: NDF401 利用者の入力: 読めない範囲は、当たるとみなす
        return True
    return version is None or wanted.contains(version, prereleases=True)
