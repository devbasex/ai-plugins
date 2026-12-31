"""依存の巡回で `ndf supervisor` が探す所と、探さない所を分ける（#7778。設計は `issues/7705/design.md` の決定 1・2）。

探すのは、担当が `ndf supervisor` の種類と、担当の外部サービスが動いた記録の無いディレクトリ、止まったかを決めるために 1 回だけ探す種類
（`dependency_owner.OVERDUE`）のファイルである。外部サービスの設定で人が外したファイルと依存は、サービスが動いていなくても対象にしない。
依存 1 件ごとの除外のうち、Renovate の設定のものは CLI が読むので、ここでは Dependabot の `ignore` と `allow` だけを読む。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from fnmatch import fnmatchcase
from itertools import zip_longest
from typing import Any, NamedTuple, Optional

from packaging.specifiers import InvalidSpecifier, SpecifierSet

from ndf.adapters.git import Git
from ndf.domains.project.items import seq
from ndf.domains.queue.dependency_kinds import DOCKER, PYTHON, SUBMODULE, File, dependency_files, dependency_kind, owned_kind
from ndf.domains.queue.dependency_look import Found, Scope
from ndf.domains.queue.dependency_owner import OVERDUE, OWNER, SUPERVISOR, UNCOVERED
from ndf.domains.queue.dependency_services import Plan, Repository, dependabot_updates, same_folder
from ndf.domains.queue.dependency_version import read_numbered, to_ordered

Owners = Mapping[str, Mapping[str, Any]]
# 上げ方の指定（`version-update:semver-major` など）。当たった組の順が、変わったバージョンの桁に当たる
_LEVEL = re.compile(r"semver-(?:(major)|(minor)|(patch))$")


class Rule(NamedTuple):
    """Dependabot の `ignore` か `allow` の規則 1 件。`versions` と `depths`（変わったバージョンの桁。0 が先頭）が空なら、すべてのバージョンに当たる。"""

    kind: str
    folders: tuple[str, ...]
    name: str
    versions: tuple[str, ...]
    depths: tuple[int, ...]


class Allowed(NamedTuple):
    """Dependabot の `updates` 1 行の対象。`rules` は `allow` の規則（`Rule` と `dependency-type`）で、空なら対象を絞っていない。"""

    kind: str
    folders: tuple[str, ...]
    rules: tuple[tuple[Rule, Optional[str]], ...]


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
    return [_written_rule(row, rule) for row in dependabot_updates(repo) for rule in seq(row.get("ignore")) if "dependency-name" in rule]


def allow_rules(repo: Repository) -> list[Allowed]:
    """Dependabot の設定の行ごとの、人が絞った対象。設定を読めなければ空。"""
    return [
        Allowed(
            dependency_kind(str(row["package-ecosystem"])),
            _folders_of(row),
            tuple((_written_rule(row, rule), rule.get("dependency-type")) for rule in seq(row.get("allow"))),
        )
        for row in dependabot_updates(repo)
    ]


def _folders_of(row: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(str(d) for d in (row["directories"] if "directories" in row else [row["directory"]]))


def _written_rule(row: Mapping[str, Any], rule: Mapping[str, Any]) -> Rule:
    """`updates` の行 `row` の規則 1 件。名前を書いていなければ、すべての依存に当たる。"""
    return Rule(
        dependency_kind(str(row["package-ecosystem"])),
        _folders_of(row),
        str(rule["dependency-name"]).lower() if "dependency-name" in rule else "*",
        tuple(str(v) for v in seq(rule.get("versions"))),
        tuple(found.lastindex - 1 for t in seq(rule.get("update-types")) if (found := _LEVEL.search(str(t))) and found.lastindex),
    )


def is_left_out(ignored: Sequence[Rule], allowed: Sequence[Allowed], found: Found) -> bool:
    """人が `ignore` で外したか、`allow` に書かずに対象の外とした更新か。"""
    kind, folders = owned_kind(found.kind, found.files), {f.directory for f in dependency_files(found.files)} or {"/"}
    is_ignored = any(
        _is_written_for(rule, kind, folder) and _is_named_in(rule, found) and _matches_update(rule, found.current, str(found.new))
        for rule in ignored
        for folder in folders
    )
    here = [[row for row in allowed if _is_written_for(row, kind, folder)] for folder in folders]
    return is_ignored or any(rows and not any(_is_allowed(row, found) for row in rows) for rows in here)


def _is_written_for(row: Rule | Allowed, kind: str, folder: str) -> bool:
    """設定の `row` が、ディレクトリ `folder` に書いた種類 `kind` の依存に当たるか。"""
    return row.kind == kind and any(same_folder(written, folder) for written in row.folders)


def _is_allowed(row: Allowed, found: Found) -> bool:
    """依存の更新 `found` が、設定の行 `row` の対象か。"""
    return not row.rules or any(
        _is_named_in(rule, found) and _is_allowed_use(use, found) and _is_allowed_level(rule, found) for rule, use in row.rules
    )


def _is_allowed_use(use: Optional[str], found: Found) -> bool:
    """`allow` の `dependency-type` に当たるか。見つけるのはファイルに書いた依存なので、`indirect` には当たらない。"""
    return use in (None, "direct", "all", "development" if found.is_development else "production")


def _is_allowed_level(rule: Rule, found: Found) -> bool:
    """`allow` の `update-types` に当たるか。脆弱性の直しには効かない。上がる桁を読めなければ、対象を広げないよう当たらないとする。"""
    return not rule.depths or bool(found.vulnerabilities) or _changed_depth(found.current, str(found.new)) in rule.depths


def _is_named_in(rule: Rule, found: Found) -> bool:
    """規則に書いた名前に当たるか。Dependabot は、イメージはレジストリを除いた名前、サブモジュールはパスで書き、Python の名前の `-`・`_`・`.` を分けない。"""
    name = found.name.lower()
    if rule.kind == PYTHON:
        return fnmatchcase(re.sub(r"[-_.]+", "-", name), re.sub(r"[-_.]+", "-", rule.name))
    others = {DOCKER: [name.partition("/")[2]], SUBMODULE: [path.lower() for path in found.files]}
    return any(fnmatchcase(one, rule.name) for one in [name, *(others[rule.kind] if rule.kind in others else [])])


def names_repository(git: Git, commit: str, files: Collection[str], name: str) -> bool:
    """`commit` のファイル `files` のどれかに、リポジトリ `name`（`owner/repo`）の名前の部分があるか。"""
    word = name.rpartition("/")[2]
    paths = [f":(top,literal){path}" for path in files]
    return bool(paths and git.run_bytes("grep", "-l", "-I", "-i", "-F", "-w", "-e", word, commit, "--", *paths, codes=(0, 1)))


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
