"""規則 `copy-dup` と `copy-dup-body`: コピーで生まれた重複を、ファイルをまたぐ一致で数える。

`copy-dup`（名前と文字列の一致）:

- 2 つ以上のファイルの最上位に同じ名前の関数がある（名前ごとに 1 件。`_` で始まる関数も数える）
- 4 つ以上のファイルに同じ文字列が出る（文字列ごとに 1 件。docstring を除き、f 文字列の文字の部分を含む）

`copy-dup-body`（本体の一致。名前を変えて残したコピーを数える）:

- 最上位の関数を、名前・docstring・型注釈・デコレータを除き、引数と局所の名前を束縛ごとの記号にした本体（`normalized_body`）で
  組にする。2 つ以上のファイルにあり名前が 2 種類以上ある組の、先頭（ファイル, 行の順）以外の関数ごとに 1 件
- 本体のノードの数が `min_body_nodes` に満たない関数は比べない
- 正規化は費用が大きいので、名前によらない外形（`_outline`）と形（`_body_shape`）の組がその条件を満たす関数だけに当てる

ファイルの数・文字列の長さ・同名を認める関数の名前・本体のノードの数・共通にせず残す関数（`kept`）は `rules.json` の
`copy_dup` が持つ。今の件数を基準にしたラチェット（`ratchet`）が、規則ごとに合否を決める。
"""

from __future__ import annotations

import ast
import copy
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Iterable, Iterator, Mapping, Sequence
from types import MappingProxyType
from typing import Any, NamedTuple

from ndf import identity
from ndf.checks.model import SRC_DIR, CheckError, Finding, Scope, string_constants

RULE = "copy-dup"
BODY_RULE = "copy-dup-body"
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)
# `kept` の `path` の起点（プラグインの根からの相対）
KEPT_ROOT = f"{SRC_DIR}/{identity.FINAL_NAME}/"
# 本体の違う同名の関数を残す `kept` の項目の `body`
DIFFERS = "differs"
# 名前か文字列 → それを持つファイル → 最初の行
Places = Mapping[str, Mapping[str, int]]
Function = ast.FunctionDef | ast.AsyncFunctionDef
# （ファイル, 最上位の関数）
Located = tuple[str, Function]


class KeptEntry(NamedTuple):
    """`verified_kept` の表の値。`differs` の項目も本体を持ち、まとめない。"""

    number: int  # `kept` の項目の番号
    body: str  # 正規化した本体
    merge: bool  # `copy-dup-body` で同じ項目を 1 本にまとめるか


# `verified_kept` の表:（ファイル, 関数の名前）→ `KeptEntry`
Kept = Mapping[tuple[str, str], KeptEntry]
NOTHING_KEPT: Kept = MappingProxyType({})


def _places(found: Iterable[tuple[str, str, int]]) -> Places:
    """（名前か文字列・ファイル・行）の並びを、ファイルごとの最初の行にまとめる。"""
    places: dict[str, dict[str, int]] = defaultdict(dict)
    for key, rel, line in found:
        places[key][rel] = min(line, places[key].setdefault(rel, line))
    return places


def _findings(places: Places, min_files: int, what: str) -> list[Finding]:
    """`min_files` 以上のファイルが持つものを、辞書順の先頭のファイルの指摘にする（残りのファイルは `related`）。"""
    ordered = ((key, files, sorted(files)) for key, files in places.items() if len(files) >= min_files)
    return [
        Finding(RULE, rels[0], files[rels[0]], f"{what} {key!r} が {len(rels)} ファイルにある: {', '.join(rels)}", tuple(rels[1:]))
        for key, files, rels in ordered
    ]


def _apart(name: str, files: Iterable[str], kept: Kept) -> int:
    """名前 `name` の関数を持つファイルを、`kept` の同じ項目に載るものを 1 つにまとめて数える。"""
    return len({kept[rel, name][0] if (rel, name) in kept else rel for rel in files})


def top_functions(trees: Mapping[str, ast.Module], conf: Mapping[str, Any], kept: Kept = NOTHING_KEPT) -> list[Finding]:
    """2 つ以上のファイルに同じ名前の最上位の関数がある組。`kept` の同じ項目の関数だけからなる組は数えない。"""
    named = [(node.name, rel, node.lineno) for rel, tree in trees.items() for node in tree.body if isinstance(node, FUNCTIONS)]
    places = _places(n for n in named if n[0] not in conf["allow_names"])
    counted = {name: files for name, files in places.items() if _apart(name, files, kept) >= 2}
    return _findings(counted, 2, "同じ名前の関数")


def repeated_strings(trees: Mapping[str, ast.Module], conf: Mapping[str, Any]) -> list[Finding]:
    """`min_files` 以上のファイルに出る、決めた長さの文字列。"""
    found = [(text, rel, line) for rel, tree in trees.items() for line, text in string_constants(tree)]
    counted = (row for row in found if conf["min_chars"] <= len(row[0]) <= conf["max_chars"])
    return _findings(_places(counted), conf["min_files"], "同じ文字列")


def _without_docstring(node: Function) -> list[ast.stmt]:
    """docstring を外した関数の本体。外して空になれば `pass` 1 つ。"""
    first = node.body[0]
    documented = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str)
    return (node.body[1:] or [ast.Pass()]) if documented else node.body


def _argument_shape(node: Function) -> tuple[Any, ...]:
    """名前によらない関数の形: `async` かどうかと、引数の種類ごとの数。"""
    args = node.args
    return (type(node).__name__, len(args.posonlyargs), len(args.args), bool(args.vararg), len(args.kwonlyargs), bool(args.kwarg))


def _outline(node: Function) -> tuple[Any, ...]:
    """1 回目の絞り込みに使う値。 引数の形と、本体の直下の文の型の並び（本体の中へは降りない）。"""
    return (*_argument_shape(node), tuple(type(statement).__name__ for statement in _without_docstring(node)))


def _field_children(node: ast.AST, stack: list[ast.AST]) -> None:
    """`node` のフィールドにある子を、先頭の子が最後になる順で `stack` に積む（`ast.iter_child_nodes` と同じ子）。"""
    for name in reversed(node._fields):
        value = getattr(node, name, None)
        if isinstance(value, list):
            stack += [item for item in reversed(value) if isinstance(item, ast.AST)]
        elif isinstance(value, ast.AST):
            stack.append(value)


def _compared(node: Function) -> Iterator[str]:
    """比べる範囲（docstring を外した本体）のノードの型名を、深さ優先で返す。

    内側の関数のデコレータ・型注釈・docstring は、正規化で外すのでたどらない。
    """
    # 最上位の関数の大半の全ノードをたどるので、ジェネレータの再開と、子の無いノード（`Load` など）の呼び出しを避ける
    types: list[str] = []
    stack: list[ast.AST] = [*reversed(_without_docstring(node))]
    while stack:
        child = stack.pop()
        types.append(type(child).__name__)
        if isinstance(child, FUNCTIONS):
            stack += reversed([child.args, *_without_docstring(child), *getattr(child, "type_params", ())])
        elif child._fields and not isinstance(child, ast.arg):
            _field_children(child, stack)
    return iter(types)


def _body_shape(node: Function) -> tuple[int, tuple[Any, ...]]:
    """2 回目の絞り込みに使う値。 本体のノードの数と、引数の形と本体のノードの型名の並び。"""
    types = tuple(_compared(node))
    return len(types), (*_argument_shape(node), types)


def _bound_name(node: ast.AST) -> str | None:
    """`node` がそのスコープに束縛する名前（束縛しなければ None）。"""
    match node:
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            return name
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            return name
        case ast.ExceptHandler(name=name) | ast.MatchAs(name=name) | ast.MatchStar(name=name):
            return name
        case ast.MatchMapping(rest=name):
            return name
        case ast.alias(name=name, asname=asname):
            return asname or name.partition(".")[0]
    return None


def _outer_parts(node: ast.AST) -> list[ast.AST]:
    """`node` の子のうち、`node` を囲むスコープで評価する部分（内側のスコープを持たない構文は、すべての子）。"""
    if isinstance(node, (*FUNCTIONS, ast.Lambda)):
        defaults = [d for d in (*node.args.defaults, *node.args.kw_defaults) if d is not None]
        return [*getattr(node, "decorator_list", ()), *defaults]
    if isinstance(node, ast.ClassDef):
        return [*node.decorator_list, *node.bases, *node.keywords]
    if isinstance(node, COMPREHENSIONS):
        return [node.generators[0].iter]
    return list(ast.iter_child_nodes(node))


def _walruses(node: ast.AST) -> Iterator[str]:
    """内包表記の中の `:=` が、内包表記を囲むスコープに束縛する名前。"""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.NamedExpr):
            yield child.target.id
        if not isinstance(child, ast.Lambda):
            yield from _walruses(child)


def _scope_nodes(nodes: Sequence[ast.AST]) -> Iterator[ast.AST]:
    """`nodes` から、同じスコープに属するノードを先頭から深さ優先で返す。"""
    for node in nodes:
        yield node
        yield from _scope_nodes(_outer_parts(node))


def _bindings(nodes: Sequence[ast.AST]) -> tuple[list[str], set[str], set[str], set[str]]:
    """スコープの本体 `nodes` が束縛する名前（最初に束縛した順）と、`global`・`nonlocal` に書いた名前と、
    `def` の 1 回だけで束縛する名前（呼ぶ先の関数を決められる名前）。"""
    bound: Counter[str] = Counter()
    defs: set[str] = set()
    global_names: set[str] = set()
    nonlocal_names: set[str] = set()
    for node in _scope_nodes(nodes):
        if isinstance(node, ast.Global):
            global_names.update(node.names)
        if isinstance(node, ast.Nonlocal):
            nonlocal_names.update(node.names)
        names = list(_walruses(node)) if isinstance(node, COMPREHENSIONS) else [name] if (name := _bound_name(node)) else []
        for name in names:
            bound[name] += 1
        if isinstance(node, FUNCTIONS):
            defs.add(node.name)
    declared = global_names | nonlocal_names
    single = {name for name in defs if bound[name] == 1 and name not in declared}
    return [name for name in bound if name not in declared], global_names, nonlocal_names, single


class _Names:
    """1 つのスコープの名前の解決表。`symbols` はこのスコープが束縛する名前 → 置き換える先。"""

    def __init__(self, parent: _Names | None, is_class: bool, symbols: dict[str, str], global_names: set[str]) -> None:
        self.parent = parent
        self.is_class = is_class
        self.symbols = symbols
        self.global_names = global_names

    def lookup(self, name: str) -> str:
        """このスコープで書いた `name` の置き換える先。外へたどるときは `class` の本体を飛ばし、モジュールの名前は変えない。"""
        if name in self.global_names:
            return name
        if name in self.symbols:
            return self.symbols[name]
        outer = self.parent
        while outer is not None and outer.is_class:
            outer = outer.parent
        return name if outer is None else outer.lookup(name)


class _Renamer(ast.NodeTransformer):
    """関数の名前・docstring・型注釈・デコレータを外し、引数と局所名を、指す束縛で決まる記号へ置き換える。

    記号は `@<スコープの番号>.a<引数の位置>` と `@<スコープの番号>.v<束縛した順>`。`class` の本体で束縛する名前は
    属性の名前なので変えない。内側の関数を直接呼ぶ箇所のキーワード名は、その関数の仮引数の記号へ置き換える
    （呼ぶ先が `def` の 1 回だけで束縛した関数に決まり、内側のスコープが `nonlocal` で書き換え得ず、`**` で展開する辞書の
    キーと衝突し得ないときだけ。`rename` が最後にまとめて置き換える）。
    """

    def __init__(self) -> None:
        self.names = _Names(None, False, {}, set())
        self.scopes = 0
        # 呼ぶ先を決められる内側の関数の記号 → その関数のキーワードで渡せる仮引数の名前 → 記号
        self.defined: dict[str, dict[str, str]] = {}
        self.calls: list[tuple[ast.keyword, str]] = []
        # 内側のスコープが `nonlocal` で受け、書き換え得る束縛の記号（呼ぶ先を `def` に決められない）
        self.rebound: set[str] = set()

    def rename(self, node: Function) -> Function:
        """`node` の名前を置き換え、内側の関数を呼ぶキーワード名を、その関数の仮引数の記号にする。"""
        node = self.visit(node)
        for keyword, target in self.calls:
            params = self.defined[target]
            if target not in self.rebound and keyword.arg in params:
                keyword.arg = params[keyword.arg]
        return node

    def _all(self, nodes: list[Any]) -> list[Any]:
        return [None if node is None else self.visit(node) for node in nodes]

    def _enter(self, nodes: Sequence[ast.AST], params: Sequence[ast.arg] = (), is_class: bool = False) -> _Names:
        """内側のスコープへ入り、囲むスコープの解決表を返す。"""
        outer, number = self.names, self.scopes
        self.scopes += 1
        bound, global_names, nonlocal_names, single = _bindings(nodes)
        if is_class:
            symbols = {name: name for name in bound}
        else:
            declared = global_names | nonlocal_names
            arguments = {p.arg: f"@{number}.a{i}" for i, p in enumerate(params) if p.arg not in declared}
            local = (name for name in bound if name not in arguments)
            symbols = arguments | {name: f"@{number}.v{i}" for i, name in enumerate(local)}
            self.defined.update({symbols[name]: {} for name in single if name not in arguments})
        self.names = _Names(outer, is_class, symbols, global_names)
        self.rebound.update(self.names.lookup(name) for name in nonlocal_names)
        return outer

    def _arguments(self, args: ast.arguments, body: Sequence[ast.AST]) -> _Names:
        """関数か `lambda` のスコープへ入り、引数の名前を置き換える。既定値は呼ぶ前に囲むスコープで置き換えておく。"""
        params = [*args.posonlyargs, *args.args, args.vararg, *args.kwonlyargs, args.kwarg]
        present = [p for p in params if p is not None]
        outer = self._enter(body, present)
        for param in present:
            param.arg, param.annotation, param.type_comment = self.names.lookup(param.arg), None, None
        return outer

    def visit_FunctionDef(self, node: Function) -> Function:
        node.name = "" if self.names.parent is None else self.names.lookup(node.name)
        node.decorator_list, node.returns, node.type_comment = [], None, None
        node.body = _without_docstring(node)
        node.args.defaults, node.args.kw_defaults = self._all(node.args.defaults), self._all(node.args.kw_defaults)
        named = [*node.args.args, *node.args.kwonlyargs]
        written = [param.arg for param in named]
        outer = self._arguments(node.args, node.body)
        if node.name in self.defined:
            self.defined[node.name] = {name: param.arg for name, param in zip(written, named)}
        node.body = self._all(node.body)
        self.names = outer
        return node

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node: ast.Call) -> ast.Call:
        expanded = any(keyword.arg is None for keyword in node.keywords)
        if not expanded and isinstance(node.func, ast.Name) and (target := self.names.lookup(node.func.id)) in self.defined:
            self.calls += [(keyword, target) for keyword in node.keywords if keyword.arg]
        return self.generic_visit(node)

    def visit_Lambda(self, node: ast.Lambda) -> ast.Lambda:
        node.args.defaults, node.args.kw_defaults = self._all(node.args.defaults), self._all(node.args.kw_defaults)
        outer = self._arguments(node.args, [node.body])
        node.body = self.visit(node.body)
        self.names = outer
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        node.name = self.names.lookup(node.name)
        node.decorator_list, node.bases, node.keywords = self._all(node.decorator_list), self._all(node.bases), self._all(node.keywords)
        outer = self._enter(node.body, is_class=True)
        node.body = self._all(node.body)
        self.names = outer
        return node

    def _comprehension(self, node: Any) -> Any:
        first = node.generators[0]
        first.iter = self.visit(first.iter)
        # 内包表記のスコープが束縛するのは `for` の対象だけ（`:=` は囲むスコープに束縛する）
        outer = self._enter([generator.target for generator in node.generators])
        first.target, first.ifs = self.visit(first.target), self._all(first.ifs)
        node.generators[1:] = self._all(node.generators[1:])
        for part in ("key", "value", "elt"):
            if part in node._fields:
                setattr(node, part, self.visit(getattr(node, part)))
        self.names = outer
        return node

    visit_ListComp = visit_SetComp = visit_GeneratorExp = visit_DictComp = _comprehension

    def visit_Name(self, node: ast.Name) -> ast.Name:
        node.id = self.names.lookup(node.id)
        return node

    def visit_alias(self, node: ast.alias) -> ast.alias:
        """参照先は残し、局所名だけを置き換える。`class` の本体の属性と、別名の無いドットを含む `import` は書いたまま。"""
        local = _bound_name(node)
        attribute = self.names.is_class and local in self.names.symbols
        dotted = node.asname is None and "." in node.name
        if not attribute and not dotted and node.name != "*":
            node.asname = self.names.lookup(local)
        return node

    def visit_Global(self, node: ast.Global | ast.Nonlocal) -> ast.Global | ast.Nonlocal:
        node.names = [self.names.lookup(name) for name in node.names]
        return node

    visit_Nonlocal = visit_Global

    def _named(self, node: Any) -> Any:
        """名前を文字列のフィールドに持つノード（`except ... as` と `match` の捕まえる名前）。"""
        field = "rest" if isinstance(node, ast.MatchMapping) else "name"
        if name := getattr(node, field):
            setattr(node, field, self.names.lookup(name))
        return self.generic_visit(node)

    visit_ExceptHandler = visit_MatchAs = visit_MatchStar = visit_MatchMapping = _named


def _key(node: Any) -> str:
    """構文木を、Python のバージョンによらない文字列にする。`None` と空の list のフィールドと、位置の属性は書かない。

    `ast.dump` は、バージョンによってフィールドの増減（`type_params`）と省き方が変わる。
    """
    if isinstance(node, list):
        return f"[{','.join(map(_key, node))}]"
    if not isinstance(node, ast.AST):
        return repr(node)
    values = ((name, getattr(node, name, None)) for name in node._fields)
    return f"{type(node).__name__}({','.join(f'{name}={_key(v)}' for name, v in values if v is not None and v != [])})"


def normalized_body(node: Function) -> str:
    """名前の付け替えだけが違う関数が同じ値になる、最上位の関数の本体の文字列。`node` は変えない。"""
    return _key(_Renamer().rename(copy.deepcopy(node)))


def _shared_groups(functions: Iterable[Located], key: Callable[[Function], Hashable]) -> list[list[Located]]:
    """`key` が同じ関数の組のうち、2 つ以上のファイルと 2 種類以上の関数名にまたがる組。"""
    groups: dict[Hashable, list[Located]] = defaultdict(list)
    for rel, node in functions:
        groups[key(node)].append((rel, node))
    return [g for g in groups.values() if len({rel for rel, _ in g}) >= 2 and len({node.name for _, node in g}) >= 2]


def _top_level(trees: Mapping[str, ast.Module]) -> list[Located]:
    """最上位の関数を（ファイル, 行）の順で返す。"""
    return [(rel, node) for rel in sorted(trees) for node in trees[rel].body if isinstance(node, FUNCTIONS)]


def _candidates(functions: list[Located], min_nodes: int) -> list[Located]:
    """外形、次に形で、同じ本体の組になり得る関数だけに絞る。"""
    outlined = [f for group in _shared_groups(functions, _outline) for f in group]
    shapes = {id(node): _body_shape(node) for _, node in outlined}
    big = [(rel, node) for rel, node in outlined if shapes[id(node)][0] >= min_nodes]
    return [f for group in _shared_groups(big, lambda node: shapes[id(node)][1]) for f in group]


def _one_per_item(group: list[Located], kept: Kept) -> list[Located]:
    """組の中で `kept` の同じ項目に載る関数を、先頭の 1 本にまとめる。"""
    first: dict[Hashable, Located] = {}
    for rel, node in group:
        known = kept.get((rel, node.name))
        first.setdefault(known[0] if known and known[2] else (rel, node.lineno), (rel, node))
    return list(first.values())


def same_bodies(trees: Mapping[str, ast.Module], conf: Mapping[str, Any], kept: Kept) -> list[Finding]:
    """本体が同じで名前の違う関数の組の、先頭以外の関数ごとの指摘。`kept` は `verified_kept` の返り値。"""
    candidates = _candidates(_top_level(trees), conf["min_body_nodes"])
    bodies: dict[int, str] = {}
    for rel, node in candidates:
        known = kept.get((rel, node.name))
        bodies[id(node)] = known[1] if known else normalized_body(node)
    found = []
    for group in _shared_groups(sorted(candidates, key=lambda f: (f[0], f[1].lineno)), lambda node: bodies[id(node)]):
        (origin_rel, origin), *copies = _one_per_item(group, kept)
        source = f"元は {origin_rel}:{origin.lineno} の {origin.name!r}"
        found += [
            Finding(
                BODY_RULE,
                rel,
                node.lineno,
                f"関数 {node.name!r} の本体が同じ。{source}。直し方は checks/README.md の「コピーで生まれた重複の規則」",
                (origin_rel,),
            )
            for rel, node in copies
        ]
    return found


def _kept_item(trees: Mapping[str, ast.Module], files: Mapping[str, str], item: Mapping[str, Any]) -> list[Located]:
    """`kept` の項目が指す最上位の関数。（パス, 名前）に当たる関数がちょうど 1 つでなければ `CheckError`。"""
    listed = [(f["path"], f["name"]) for f in item["functions"]]
    where = ", ".join(f"{path} の {name}" for path, name in listed)
    found = []
    for path, name in listed:
        nodes = [n for n in trees[files[path]].body if isinstance(n, FUNCTIONS) and n.name == name] if path in files else []
        if len(nodes) != 1:
            raise CheckError(f"copy_dup.kept の関数がファイルの最上位にちょうど 1 つ無い（{path} の {name} は {len(nodes)} 個）: {where}")
        found.append((files[path], nodes[0]))
    return found


def verified_kept(trees: Mapping[str, ast.Module], conf: Mapping[str, Any]) -> dict[tuple[str, str], KeptEntry]:
    """`kept` の項目が今のコードで成り立つことを確かめ、数え方に当てる表を返す。成り立たなければ `CheckError`。

    `same` の項目は本体がすべて一致し、`differs` の項目は本体がすべて違う（本体の大きさによらない）。
    """
    files = {rel.partition(KEPT_ROOT)[2]: rel for rel in trees if KEPT_ROOT in rel}
    table: dict[tuple[str, str], KeptEntry] = {}
    for number, item in enumerate(conf["kept"]):
        found = _kept_item(trees, files, item)
        bodies = [normalized_body(node) for _, node in found]
        differs = item.get("body") == DIFFERS
        if len(set(bodies)) != (len(bodies) if differs else 1):
            why = "differs の項目に本体が同じ関数がある" if differs else "項目の本体が一致しない"
            listed = ", ".join(f"{rel} の {node.name}" for rel, node in found)
            raise CheckError(f"copy_dup.kept の{why}: {listed}")
        table.update({(rel, node.name): KeptEntry(number=number, body=body, merge=not differs) for (rel, node), body in zip(found, bodies)})
    return table


def _trees(scope: Scope) -> dict[str, ast.Module]:
    """製品のコードの、ファイル → 構文木。"""
    return {src.rel: src.tree for src in scope.code()}


def unkept(trees: Mapping[str, ast.Module], rules: Mapping[str, Any]) -> list[Finding]:
    """`kept` を当てずに数えた、`trees` の同じ名前の関数と同じ文字列。どのリポジトリのコードにも使う（`domains.run.codemetrics`）。"""
    conf = rules["copy_dup"]
    return top_functions(trees, conf) + repeated_strings(trees, conf)


def check(scope: Scope, rules: dict[str, Any]) -> list[Finding]:
    """製品のコードの、ファイルをまたぐ名前と文字列の重複を並べる。"""
    trees, conf = _trees(scope), rules["copy_dup"]
    return top_functions(trees, conf, verified_kept(trees, conf)) + repeated_strings(trees, conf)


def check_bodies(scope: Scope, rules: dict[str, Any]) -> list[Finding]:
    """製品のコードの、本体が同じで名前の違う関数を並べる（規則 `copy-dup-body`）。"""
    trees, conf = _trees(scope), rules["copy_dup"]
    return same_bodies(trees, conf, verified_kept(trees, conf))
