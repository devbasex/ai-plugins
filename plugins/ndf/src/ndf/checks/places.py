"""規則 places: 保存先のパスは `ndf.core.places` だけが求める。呼び出し元が自分で求める形を違反にする。

見るのは製品のコード（`src/` の下の `.py`）の呼び出し・パスの連結・文字列リテラルで、変数の値は追わない。

| 形 | 違反と数えるもの | 例外のモジュール（`rules.json` の `places.params`） |
| --- | --- | --- |
| 表を読む | 保存先の表 `locations` の行全体か、列 `root`・`path` を読む呼び出し | `table_exempt` |
| git ディレクトリを求める | `common_dir()` の呼び出し（`places` の関数は除く）と、git ディレクトリを求める引数（`rules.json` の `places.git_dir_args`）の文字列リテラル | `git_dir_exempt` |
| 行の無いパス | NDF のディレクトリで始まるパスを文字列リテラルで直に書き、保存先の表のどの行にも当たらないもの | `path_exempt` |
| 起点に足すパス | 追跡しない行（`tracked` が偽）のパスを、変数や関数の返り値の後ろに文字列リテラルで足すもの | `path_exempt` |

あわせて、保存先の表の行どうしの決まり（JSON スキーマで表せないもの）を確かめる。保存先の表を持たないプラグインでは何も見ない。
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from functools import lru_cache, partial
from typing import Any, Optional

from ndf import contracts, identity
from ndf.checks import astwalk
from ndf.checks.model import RULES_PATH, CheckError, Finding, Scope, Source, module_name, module_rel
from ndf.contracts import facts

# 規則の名前はこのモジュールの名前
RULE = __name__.rsplit(".", 1)[-1]
TABLE, FILES = "locations", "ndf-files"
# NDF のディレクトリ（パスの先頭の要素）。`.ndf` の行は、この下の行の無いパスを当てない
SETTINGS_DIR = identity.FIXED_WORDS["ndf_settings_dir"]
OWN_DIRS = (SETTINGS_DIR, ".worktrees", ".cross_refactoring", ".ndf-evidence")
# 行全体を返すので、列 `root`・`path` も読める読み方
WHOLE_ROW_READS = frozenset({"rows", "row", "table"})
PATH_COLUMNS = frozenset({"root", "path"})
UNTRACKED_CLASSES = ("shared", "machine", "scratch")


def _name_of(node: ast.expr) -> Optional[str]:
    """名前か属性の末尾の名前。"""
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else None


def _text(node: Optional[ast.expr]) -> Optional[str]:
    """文字列リテラルの値。`identity.FIXED_WORDS[...]` の固定の語（f 文字列の中のものも含む）は、その値。"""
    if isinstance(node, ast.FormattedValue):
        return _text(node.value)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Subscript) and _name_of(node.value) == "FIXED_WORDS":
        key = _text(node.slice)
        return identity.FIXED_WORDS[key] if key in identity.FIXED_WORDS else None
    return None


def _reads_table(call: ast.Call) -> bool:
    func = call.func
    if not isinstance(func, ast.Attribute) or not call.args:
        return False
    owner, first = _name_of(func.value), _text(call.args[0])
    if owner == "tables":
        return func.attr == "load" and first == f"domains/{TABLE}.json"
    if owner != "facts" or first != TABLE:
        return False
    if func.attr != "value":
        return func.attr in WHOLE_ROW_READS
    column = call.args[2] if len(call.args) > 2 else next((k.value for k in call.keywords if k.arg == "col"), None)
    return _text(column) in PATH_COLUMNS


def _table_reads(tree: ast.Module) -> list[int]:
    """保存先の表の列 `root`・`path` を読める呼び出しの行。"""
    return sorted({n.lineno for n in astwalk.nodes(tree) if isinstance(n, ast.Call) and _reads_table(n)})


def _git_dir_reads(tree: ast.Module, args: Collection[str]) -> list[int]:
    """git の共通ディレクトリか worktree ごとの git ディレクトリを求める形の行。"""
    found = set()
    for node in astwalk.nodes(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in args:
            found.add(node.lineno)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "common_dir" and _name_of(node.func.value) != "places":
                found.add(node.lineno)
    return sorted(found)


def _joined(node: ast.expr) -> Optional[tuple[str, list[ast.expr]]]:
    """パスをつなぐ式なら、つなぎ（`+` と f 文字列は空、ほかは `/`）とつなぐ式の並び。"""
    if isinstance(node, ast.JoinedStr):
        return "", list(node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
        return ("/" if isinstance(node.op, ast.Div) else ""), [node.left, node.right]
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    if _name_of(func) == "Path":
        return "/", list(node.args)
    if isinstance(func, ast.Attribute) and func.attr == "join" and _name_of(func.value) == "path":
        return "/", list(node.args)
    if isinstance(func, ast.Attribute) and func.attr == "joinpath":
        return "/", [func.value, *node.args]
    return None


def _path_pieces(node: ast.expr) -> list[tuple[str, Optional[str], ast.expr]]:
    """式をつなぐ順の `(前のつなぎ, 文字列リテラルの値, 式)` に分ける。リテラルでない所の値は None。"""
    joined = _joined(node)
    if joined is None:
        return [("/", _text(node), node)]
    sep, operands = joined
    out: list[tuple[str, Optional[str], ast.expr]] = []
    for i, operand in enumerate(operands):
        inner = _path_pieces(operand)
        if i and inner:
            inner[0] = (sep, *inner[0][1:])
        out += inner
    return out


def _literal_paths(parts: Sequence[tuple[str, Optional[str], ast.expr]]) -> Iterator[tuple[int, str, bool]]:
    """続く文字列リテラルをつないだパスと、その先頭の行と、起点があるか。変数と関数の返り値の所で切る。

    変数や関数の返り値の後ろに続くパスは起点があり、先頭の `/` を除いて返す。
    """
    text, line, based = "", 0, False
    for sep, value, node in parts:
        if value is None:
            if text:
                yield line, text.lstrip("/") if based else text, based
            text, based = "", True
            continue
        if not text:
            text, line = value, node.lineno
        else:
            text = text + value if not sep else f"{text.rstrip('/')}/{value.lstrip('/')}"
    if text:
        yield line, text.lstrip("/") if based else text, based


def _chains(tree: ast.Module) -> Iterator[list[tuple[str, Optional[str], ast.expr]]]:
    """いちばん外側の連結の式と、連結に入らない文字列リテラルごとの部分の並び。docstring（文だけの文字列）は見ない。"""
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        if isinstance(node, ast.expr) and (_joined(node) is not None or _text(node) is not None):
            parts = _path_pieces(node)
            yield parts
            # つないだ部分は読み終えた。リテラルでない部分の中だけを続けて見る
            stack += [child for _, value, child in parts if value is None]
            continue
        stack += astwalk.children(node)


def _in_folders(path: str, folders: Collection[str]) -> bool:
    return any(path == folder or path.startswith(f"{folder}/") for folder in folders)


def _listed(path: str, folders: Collection[str], files: Collection[str]) -> bool:
    return path == SETTINGS_DIR or path in files or _in_folders(path, [f for f in folders if f != SETTINGS_DIR])


@lru_cache(maxsize=1)  # 同じファイルに続けて当てる 2 つの形（`_shapes`）で、1 回だけ歩く
def _own_paths(tree: ast.Module) -> list[tuple[int, str, bool]]:
    """直に書いた NDF のディレクトリのパスの `(行, パス, 起点があるか)`。"""
    found = ((line, text.rstrip("/"), based) for parts in _chains(tree) for line, text, based in _literal_paths(parts))
    return [(line, path, based) for line, path, based in found if path.split("/", 1)[0] in OWN_DIRS]


def _unlisted_paths(tree: ast.Module, folders: Collection[str], files: Collection[str]) -> list[int]:
    """直に書いた NDF のディレクトリのパスのうち、保存先の行 `folders` にもファイルの行 `files` にも当たらない行。"""
    return sorted({line for line, path, _ in _own_paths(tree) if not _listed(path, folders, files)})


def _joined_untracked_paths(tree: ast.Module, folders: Collection[str], files: Collection[str]) -> list[int]:
    """追跡しない保存先 `folders`・ファイル `files` のパスを、変数や関数の返り値の後ろに直に足す行。"""
    return sorted({line for line, path, based in _own_paths(tree) if based and (path in files or _in_folders(path, folders))})


def _row_fault(row: Mapping[str, Any], by_id: Mapping[str, Mapping[str, Any]]) -> Optional[str]:
    if "class" in row and row["root"] not in ("repo", "main"):
        return "`class` を持つ行の起点は repo か main"
    if row["root"] in ("repo", "main") and not row["tracked"] and ("class" not in row or row["class"] not in UNTRACKED_CLASSES):
        return f"追跡しない行の `class` は {'・'.join(UNTRACKED_CLASSES)} のどれか"
    if "ignored_by" not in row:
        return None
    if row["ignored_by"] not in by_id:
        return "`ignored_by` の行が表に無い"
    parent = by_id[row["ignored_by"]]
    if "ignored_by" in parent or parent["tracked"]:
        return "`ignored_by` の行は、追跡せず、自分では `ignored_by` を持たない"
    if parent["root"] != row["root"] or not row["path"].startswith(f"{parent['path']}/"):
        return "パスが `ignored_by` の行のパスの下に無い"
    return None


def _table_shape(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    """保存先の表の行どうしの決まりに合わない行の id と理由（`<id>: <理由>`）。"""
    by_id = {row["id"]: row for row in rows}
    faults = ((row["id"], _row_fault(row, by_id)) for row in rows)
    return [f"{row_id}: {fault}" for row_id, fault in faults if fault is not None]


def _table(scope: Scope, name: str) -> Optional[Source]:
    path = scope.plugin_root / contracts.contracts_dir().name / facts.location(name)
    return next((s for s in scope.sources if s.path == path), None)


def _rows(src: Source) -> list[dict[str, Any]]:
    value = src.contract("保存先の表を読めない")
    try:
        return list(value["rows"])
    except (KeyError, TypeError) as exc:
        raise CheckError(f"保存先の表を読めない: {src.rel}: {exc}") from exc


def _missing_exempt(scope: Scope, params: Mapping[str, Sequence[str]]) -> list[Finding]:
    """例外のモジュールの名前のうち、ファイルもパッケージも無いもの（名前の誤りは例外を黙って効かなくする）。"""
    named = sorted({name for names in params.values() for name in names})
    missing = [n for n in named if not any((scope.plugin_root / module_rel(n, s)).is_file() for s in (".py", "/__init__.py"))]
    where = scope.rel(scope.plugin_root / RULES_PATH.relative_to(identity.ROOT))
    return [Finding(RULE, where, 1, f"例外のモジュールが無い: {name}") for name in missing]


def _exempt(module: str, names: Collection[str]) -> bool:
    return any(module == name or module.startswith(f"{name}.") for name in names)


def _row_findings(table: Source, rows: Sequence[Mapping[str, Any]]) -> list[Finding]:
    """行どうしの決まりへの違反。行番号は表の中で id を引用した最初の行で、無ければ 1。"""
    lines = table.text.splitlines()
    return [
        Finding(RULE, table.rel, next((n for n, t in enumerate(lines, 1) if f'"{fault.split(":")[0]}"' in t), 1), f"表の行: {fault}")
        for fault in _table_shape(rows)
    ]


def _file_rows(files_table: Optional[Source], rows: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """ファイルの表の行を、保存先のパスにつないだパスから引く。保存先の表に無い `location` の行は除く。"""
    if files_table is None:
        return {}
    paths = {row["id"]: row["path"] for row in rows}
    return {f"{paths[r['location']]}/{r['path']}".rstrip("/"): r for r in _rows(files_table) if r["location"] in paths}


def _shapes(
    rows: Sequence[Mapping[str, Any]], file_rows: Mapping[str, Mapping[str, Any]], git_dir_args: Collection[str]
) -> tuple[tuple[str, Callable[[ast.Module], list[int]], str], ...]:
    """違反の形の `(例外のモジュールの名前の欄, 違反の行を探す関数, 違反の説明)` の並び。"""
    folders = {row["path"] for row in rows}
    files = set(file_rows)
    untracked_folders = {row["path"] for row in rows if not row["tracked"]}
    untracked_files = {path for path, row in file_rows.items() if not row["tracked"]}
    return (
        ("table_exempt", _table_reads, "保存先の表を読む（`ndf.core.places` から引く）"),
        ("git_dir_exempt", partial(_git_dir_reads, args=git_dir_args), "git ディレクトリを自分で求める（`ndf.core.places` から引く）"),
        ("path_exempt", partial(_unlisted_paths, folders=folders, files=files), "保存先の表に行の無いパスを直に書く"),
        (
            "path_exempt",
            partial(_joined_untracked_paths, folders=untracked_folders, files=untracked_files),
            "追跡しない保存先のパスを自分で起点に足す（`ndf.core.places` から引く）",
        ),
    )


def check(scope: Scope, rules: dict[str, Any]) -> list[Finding]:
    """例外のモジュールの外の 4 つの形と、保存先の表の行どうしの決まりへの違反を返す。"""
    table, files_table = _table(scope, TABLE), _table(scope, FILES)
    if table is None:
        return []
    rows = _rows(table)
    found = _row_findings(table, rows)
    file_rows = _file_rows(files_table, rows)
    params, git_dir_args = rules[RULE]["params"], rules[RULE]["git_dir_args"]
    found += _missing_exempt(scope, params)
    shapes = _shapes(rows, file_rows, git_dir_args)
    for src in scope.code():
        module = module_name(scope, src)
        for key, finder, detail in shapes:
            if not _exempt(module, params[key]):
                found += [Finding(RULE, src.rel, line, detail) for line in finder(src.tree)]
    return found
