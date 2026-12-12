"""範囲のテスト: 設定の suite の `scope_command` の `{paths}` へファイルを入れて、範囲だけを打つコマンドを組む。

- 設定（`.ndf/project.json` の `test.suites[]`）のうち、`scope_command` に `{paths}` を持つ suite が範囲を打てる
- ファイルは suite の `paths`（ファイルかディレクトリの並び。省けば作業場所の全体）の中のものだけを当てる
- CI の落ちたテストの id（pytest の node id の `<ファイル>::<名前>` など）は、ファイルの部分へ戻して当てる

静的解析の suite（`kind: lint`）は範囲に絞らず `command` をそのまま打つ。選ぶのは `lint_suites`（#5007）。

コマンドを打たない（組むだけ）。打つのは呼び出し元（`ndf route test`・cross-refactoring の検証など）である。
"""

from __future__ import annotations

import fnmatch
import shlex
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from ndf.testing import related, weight

PATHS_SLOT = "{paths}"
SCOPE_KEY = "scope_command"
# push の前に打たず CI に任せる静的解析の suite の名前の並び（`test` のセクションのキー。#5007 の決定 9）
LINT_CI_ONLY_KEY = "lint_ci_only_suites"
# テストの id のうち、ファイルと名前を分ける区切り（pytest の node id）
NODE_SEPARATOR = "::"


@dataclass(frozen=True)
class Suite:
    """範囲を打てる設定の suite 1 件: 名前・`scope_command`・`paths`（省けば `.`）・テストか（`kind` が `lint` でない）・
    `runner` の集めるファイル名の形（表 `test-files` の列 `runners`。表に行が無ければ空で、名前で絞らない）。"""

    name: str
    template: str
    paths: tuple[str, ...]
    test: bool
    collects: tuple[str, ...] = ()

    def takes(self, path: str) -> bool:
        """`path` が `paths` の中にあり、集めるファイル名の形があればそのどれかに当たるか。"""
        if not in_scope(path, self.paths):
            return False
        name = PurePosixPath(path).name
        return not self.collects or any(fnmatch.fnmatchcase(name, p) for p in self.collects)


@dataclass(frozen=True)
class ScopedRun:
    """範囲のテストの 1 回: suite の名前・打つコマンド・当てたファイル。"""

    suite: str
    command: str
    files: tuple[str, ...]


@dataclass(frozen=True)
class LintSuite:
    """静的解析の suite 1 件: 名前と `command`。"""

    name: str
    command: str


def names_in(value: Any) -> frozenset[str]:
    """設定の suite の名前の並びのうち、空でない文字列の集まり。並びでなければ空。"""
    return frozenset(v for v in value if isinstance(v, str) and v) if isinstance(value, list) else frozenset()


def lint_suites(test: Mapping[str, Any]) -> list[LintSuite]:
    """設定の `test` のセクションから、push の前に打つ静的解析の suite を設定の順に返す（#5007）。

    `kind` が `lint` で `name` と `command` が空でない文字列のもの。`scope_command` は読まず、`lint_ci_only_suites` に
    名前のある suite は返さない。形の違う要素は読まない。
    """
    raw = test.get("suites")
    left_to_ci = names_in(test.get(LINT_CI_ONLY_KEY))
    found = []
    for s in raw if isinstance(raw, list) else []:
        if not isinstance(s, Mapping) or weight.is_test_suite(s):
            continue
        name, command = s.get("name"), s.get("command")
        if isinstance(name, str) and name and isinstance(command, str) and command and name not in left_to_ci:
            found.append(LintSuite(name, command))
    return found


def ci_only(test: Mapping[str, Any]) -> bool:
    """設定の `test` のセクションがテストを CI に寄せる（`ci.only` が真）か。"""
    ci = test.get("ci")
    return isinstance(ci, dict) and ci.get("only") is True


def in_scope(path: str, scope: Sequence[str]) -> bool:
    """`path` が範囲（ファイルかディレクトリの並び）の中か。`.` は作業場所の全体。"""
    for loc in scope:
        base = loc.rstrip("/")
        if base in ("", ".") or path == base or path.startswith(base + "/"):
            return True
    return False


def fill_paths(template: str, files: Sequence[str]) -> str:
    """テンプレートの `{paths}` へファイルを引用して入れる。`{paths}` の無いテンプレートは `ValueError`。"""
    if PATHS_SLOT not in template:
        raise ValueError(f"テンプレートに {PATHS_SLOT} が無い: {template}")
    return template.replace(PATHS_SLOT, " ".join(shlex.quote(f) for f in files))


def files_of(test_ids: Iterable[str]) -> list[str]:
    """テストの id をファイルへ戻す（`::` より前。重なりを除き、最初に出た順）。"""
    found = (t.split(NODE_SEPARATOR, 1)[0] for t in test_ids)
    return list(dict.fromkeys(f for f in found if f))


def scope_of_suite(raw: Mapping[str, Any]) -> tuple[str, ...]:
    """設定の suite 1 件の `paths`（ファイルかディレクトリの並び）。並びでないか省いていれば `.`（作業場所の全体）。"""
    paths = raw.get("paths")
    return tuple(str(p) for p in paths) if isinstance(paths, list) else (".",)


def suite_of(raw: Any) -> Suite | None:
    """設定の suite 1 件を読む。`scope_command` に `{paths}` を持たない suite と、dict でない要素は None。"""
    if not isinstance(raw, dict):
        return None
    template = raw.get(SCOPE_KEY)
    if not isinstance(template, str) or PATHS_SLOT not in template:
        return None
    runner = raw.get("runner")
    collects = related.collected_names(runner) if isinstance(runner, str) else ()
    return Suite(str(raw["name"]), template, scope_of_suite(raw), weight.is_test_suite(raw), collects)


def scoped_runs(suites: Any, files: Sequence[str]) -> tuple[list[ScopedRun], list[str]]:
    """`files` を、範囲を打てるテストの suite（設定の順）へ当てたコマンドと、どの suite にも当たらないファイル。

    1 つのファイルは、当たる最初の suite だけへ入れる（同じテストを 2 度打たない）。当たるファイルの無い suite は打たない。
    `runner` の集める名前が表 `test-files` にある suite には、その名前のファイルだけを入れる（pytest へ `.sh` を渡さない。#5239）。
    """
    rest = list(files)
    runs: list[ScopedRun] = []
    for s in (suite_of(r) for r in (suites if isinstance(suites, list) else [])):
        if s is None or not s.test:
            continue
        taken = [f for f in rest if s.takes(f)]
        if taken:
            runs.append(ScopedRun(s.name, fill_paths(s.template, taken), tuple(taken)))
            rest = [f for f in rest if f not in taken]
    return runs, rest
