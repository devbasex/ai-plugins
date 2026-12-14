"""差分に関連するテストのファイルの選び方（#3049・#4850 の決定 5）。

cross-refactoring の項目の範囲テストと cross-review のラウンドテストが共用する。同じ差分とテストの一覧から、同じテストの
ファイルが同じ並びで選ばれる（#4850 の受け入れ条件 15）。

- 触ったテストのファイルはそれ自身を選ぶ
- Python のソースは、それを import するテストのファイルを選ぶ
- どの言語のソースも、名前の対応するテストのファイル（`test_<語幹>`・`<語幹>.test.ts` など）を選ぶ
- 返す並びにディレクトリは入れず、実質の全体テストにしない

テストのファイルの見分け方は領域の表 `test-files`（cross-review・試走の候補と同じ表）から読む。
"""

from __future__ import annotations

import ast
import fnmatch
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from ndf.contracts import facts

TABLE = "test-files"
# テストを支える役割（`conftest.py` など）。この役割の行はテストとして集めない（列 `role` を省いた行はテストそのもの）
SUPPORT_ROLE = "support"
# 名前の対応（Python 以外のソースと、import を持たないテスト）。`{s}` はソースのファイル名の語幹
NAME_FORMS = ("test_{s}", "{s}_test", "{s}Test", "{s}Tests", "{s}_spec")
PYTHON_SUFFIX = ".py"
# 語幹の一致で選ばない Python のパッケージを表すファイル。どのディレクトリにもあり、語幹が同じでも関連を表さない（#5044）。
# 表 `test-files` に足すとリリースがすべての `__init__.py` を対象外に数えるので、表には置かない
PACKAGE_MARKERS = frozenset({"__init__.py"})


def is_test_file(path: str) -> bool:
    """表 `test-files` の役割 `test` の行（列 `role` を省いた行を含む）のどれか 1 つに当たればテストのファイル。"""
    p = PurePosixPath(path)
    for row in facts.rows(TABLE):
        if "role" in row and row["role"] == SUPPORT_ROLE:
            continue
        if row["where"] == "name" and fnmatch.fnmatchcase(p.name, row["pattern"]):
            return True
        if row["where"] == "dir" and row["pattern"] in p.parts[:-1]:
            return True
    return False


def is_support_file(path: str) -> bool:
    """テストを支えるファイル（表 `test-files` の役割 `support` の名前の行に当たるか、パッケージを表す `__init__.py`）。語幹の一致では選ばない。"""
    name = PurePosixPath(path).name
    if name in PACKAGE_MARKERS:
        return True
    return any(
        row.get("role") == SUPPORT_ROLE and row["where"] == "name" and fnmatch.fnmatchcase(name, row["pattern"])
        for row in facts.rows(TABLE)
    )


def collected_names(runner: str) -> tuple[str, ...]:
    """実行器 `runner` が集めるファイル名の形（表 `test-files` の名前の行のうち、列 `runners` に `runner` を持つもの）。無ければ空（#5239）。"""
    return tuple(row["pattern"] for row in facts.rows(TABLE) if row["where"] == "name" and "runners" in row and runner in row["runners"])


def _python_language() -> str:
    """拡張子 `.py` を持つ言語の名前（表 `languages` の `id`）。表 `test-files` の行の `language` と突き合わせる。"""
    return next(r["id"] for r in facts.rows("languages") if PYTHON_SUFFIX in r["extensions"])


def is_collected(path: str) -> bool:
    """範囲テストへ引数として渡すテストのファイルか（#5081）。

    テストのファイルのうち、テストを支えるファイル（`conftest.py`・`__init__.py`）を外す。Python のファイルは、
    表 `test-files` の Python の名前の行（テストの実行器が集める名前 `test_*.py`・`*_test.py`）に当たるものだけにする。
    テストの置く場所の補助のファイル（`_durable_run.py` など）をテストの実行器の引数に入れると、import の時点で止まるためである。
    """
    if not is_test_file(path) or is_support_file(path):
        return False
    if not path.endswith(PYTHON_SUFFIX):
        return True
    name, language = PurePosixPath(path).name, _python_language()
    return any(
        row.get("language") == language and row["where"] == "name" and fnmatch.fnmatchcase(name, row["pattern"])
        for row in facts.rows(TABLE)
        if row.get("role") != SUPPORT_ROLE
    )


def module_names(path: str) -> frozenset[str]:
    """Python のファイルが import されうる名前（パスの末尾から数えた各段の点区切り）。`pkg/__init__.py` は `pkg`。"""
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return frozenset(".".join(parts[i:]) for i in range(len(parts)))


def imports_of(source: str, path: str | None = None) -> frozenset[str]:
    """テストのファイルが import する名前。`from a import b` は `a` と `a.b` の両方。構文の誤りは `SyntaxError`。

    `path`（テストのファイルのパス）を渡すと、相対の import（`from .conftest import X`）をそのパッケージから数えた名前にする。
    渡さなければ相対の点を落とした名前にする（同じ語幹の別のファイル、たとえば根の `conftest.py` にも当たる。#5044）。
    """
    package = PurePosixPath(path).parent.parts if path is not None else None
    return frozenset(name for node in ast.walk(ast.parse(source)) for name in _imported(node, package))


def _imported(node: ast.AST, package: tuple[str, ...] | None = None) -> list[str]:
    """1 つのノードが import する名前（import でなければ空）。`package` はテストのファイルのディレクトリ（相対の import の起点）。"""
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    base = _relative_base(node, package)
    if not base:
        return [a.name for a in node.names]
    if not node.module:
        return [f"{base}.{a.name}" for a in node.names]
    return [*(f"{base}.{a.name}" for a in node.names), base]


def _relative_base(node: ast.ImportFrom, package: tuple[str, ...] | None) -> str:
    """`from <base> import ...` の base。相対の import は `package` から `level - 1` 段上がった所に付ける。"""
    if not node.level or package is None:
        return "" if node.module is None else node.module
    up = node.level - 1
    parts = [*(package[: len(package) - up] if up else package), *([node.module] if node.module else [])]
    return ".".join(parts)


def code_language(path: str) -> Mapping[str, Any] | None:
    """表 `languages` の `code` の言語のうち、ファイル名の末尾に最も長い拡張子が当たる行。コードでなければ None。"""
    name = PurePosixPath(path).name
    found = [(len(e), r) for r in facts.rows("languages", code=True) for e in r["extensions"] if name.endswith(e)]
    return max(found, key=lambda f: f[0])[1] if found else None


def _is_code(path: str) -> bool:
    """コードの言語のファイルか。テストの置く場所の文書やデータ（README.md など）を語幹の一致で選ばない（#5044）。"""
    return code_language(path) is not None


def _stem(path: str) -> str:
    return PurePosixPath(path).name.split(".", 1)[0]


def names_match(source: str, test: str) -> bool:
    """テストのファイルの名前が、ソースの語幹の名前の形（`test_<語幹>`・`<語幹>.test.ts` など）に当たるか。

    語幹が同じだけの一致は、テストの置く場所の中のコードのテストのファイルに限り、準備ファイル（`conftest.py`・`__init__.py`）と
    文書・データ（`README.md` など）は選ばない（#5044）。
    """
    s, t = _stem(source), _stem(test)
    if t in {form.format(s=s) for form in NAME_FORMS}:
        return True
    return t == s and test != source and is_test_file(test) and not is_support_file(test) and _is_code(test)


@dataclass(frozen=True)
class PickedTests:
    """範囲テストに渡すテストのファイル。`unmapped` は対応するテストを引けなかったソース、`unreadable` は読めないテスト。"""

    files: tuple[str, ...]
    unmapped: tuple[str, ...]
    unreadable: tuple[str, ...] = ()

    def as_json(self) -> dict[str, Any]:
        return {"files": list(self.files), "unmapped": list(self.unmapped), "unreadable": list(self.unreadable)}


def _tests_of(source: str, imports: Mapping[str, frozenset[str]]) -> set[str]:
    names = module_names(source) if source.endswith(PYTHON_SUFFIX) else frozenset()
    picked = {t for t, imported in imports.items() if not imported.isdisjoint(names)}
    picked |= {t for t in imports if names_match(source, t)}
    return picked


def _parsed_imports(path: str, text: str | None) -> frozenset[str] | None:
    """テストの import。読めない・構文木にできないテストは None（名前の対応だけで選ぶ）。"""
    if text is None:
        return None
    if not path.endswith(PYTHON_SUFFIX):
        return frozenset()
    try:
        return imports_of(text, path)
    except SyntaxError:  # noqa: NDF401 ファイル: 構文の誤りのテストは import を読まず、名前の対応だけで選ぶ
        return None


def _import_index(tests: Mapping[str, str | None]) -> tuple[dict[str, frozenset[str]], list[str]]:
    """テストのファイル → その import（読めなければ空）と、読めないテストの並び（ファイルの順）。"""
    imports: dict[str, frozenset[str]] = {}
    unreadable: list[str] = []
    for path, text in sorted(tests.items()):
        parsed = _parsed_imports(path, text)
        if parsed is None:
            unreadable.append(path)
        imports[path] = frozenset() if parsed is None else parsed
    return imports, unreadable


def tests_for_change(changed: Iterable[str], tests: Mapping[str, str | None]) -> PickedTests:
    """触るファイルから範囲テストのファイルを選ぶ。

    `tests` はテストのファイル → 中身（読めなければ None）。触ったテストのファイルはそれ自身を選ぶ。範囲テストが
    収集しないファイル（`is_collected` が偽）は選ばず、触ったときはそれを import するテストを選ぶ。
    Python のソースはそれを import するテスト、どの言語でも名前の対応するテストを選ぶ。返す並びにディレクトリは入らない。
    """
    imports, unreadable = _import_index({p: t for p, t in tests.items() if is_collected(p)})
    files: set[str] = set()
    unmapped: list[str] = []
    for path in sorted(set(changed)):
        picked = {path} if is_collected(path) else _tests_of(path, imports)
        files |= picked
        if not picked:
            unmapped.append(path)
    return PickedTests(tuple(sorted(files)), tuple(unmapped), tuple(unreadable))


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 読めないテストは None として名前の対応だけで選ぶ
        return None


def picked_in(work: Path, changed: Sequence[str], tracked: Iterable[str]) -> PickedTests:
    """作業場所の追跡されるファイル `tracked` のうちテストのファイルを読み、`changed` に関連するものを選ぶ。

    `tracked` は呼び出し元が git で一覧にする（`ndf.testing` は `ndf.adapters.git` を読まない。規則 child-deps）。
    """
    tests = {p: _read(work / p) for p in tracked if is_collected(p)}
    return tests_for_change(changed, tests)
