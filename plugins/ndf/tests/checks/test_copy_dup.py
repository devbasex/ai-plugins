from __future__ import annotations

import ast
import copy
import json
import subprocess
from collections import defaultdict

import git_sandbox
import pytest

from ndf import identity
from ndf.checks import copy_dup, model, ratchet, run
from ndf.contracts import exit_codes

CONF = {"min_files": 4, "min_chars": 8, "max_chars": 80, "allow_names": ["check", "main"], "min_body_nodes": 20, "kept": []}
# 本体のノードの数が `min_body_nodes` 以上の本体
LONG = "    total = 0\n    for item in {a}:\n        total += item * {b}\n    return total - {b}\n"
OTHER = "    found = []\n    for item in {a}:\n        found.append(str(item) + {b})\n    return sorted(found)\n"


def function(name: str, body: str = LONG, a: str = "rows", b: str = "scale") -> str:
    return f"def {name}({a}, {b}):\n" + body.format(a=a, b=b)


def trees(*texts: str) -> dict[str, ast.Module]:
    return {f"src/{name}.py": ast.parse(text) for name, text in zip("abcdef", texts)}


def found(findings):
    return [(f.rule, f.path, f.line) for f in findings]


def test_the_same_function_name_in_two_files_is_one_finding():
    given = trees("x = 1\n", "x = 1\n\ndef _load(): ...\n", "async def _load(): ...\n")
    assert found(copy_dup.top_functions(given, CONF)) == [("copy-dup", "src/b.py", 3)]
    assert found(copy_dup.top_functions(dict(reversed(given.items())), CONF)) == [("copy-dup", "src/b.py", 3)]


def test_a_finding_names_its_first_file_and_lists_every_file_in_text_order():
    """代表と並びはパスの文字列の順（`.` は `/` より前）で、行は代表のファイルの最初の行。"""
    given = {
        "src/b.py": ast.parse("def _load(): ...\n"),
        "src/a/z.py": ast.parse("def _load(): ...\n"),
        "src/a.py": ast.parse("x = 1\ny = 2\ndef _load(): ...\ndef _load(): ...\n"),
    }
    assert [(f.path, f.line, f.detail) for f in copy_dup.top_functions(given, CONF)] == [
        ("src/a.py", 3, "同じ名前の関数 '_load' が 3 ファイルにある: src/a.py, src/a/z.py, src/b.py")
    ]


def test_findings_keep_the_order_of_first_appearance():
    """指摘の順は代表のパスでなく、名前か文字列が最初に出た順。数に満たないものは並べない。"""
    names = trees("def f(): ...\ndef h(): ...\n", "def z(): ...\ndef g(): ...\ndef f(): ...\n", "def g(): ...\ndef z(): ...\n")
    backward = dict(reversed(names.items()))
    assert [f.detail for f in copy_dup.top_functions(backward, CONF)] == [
        "同じ名前の関数 'g' が 2 ファイルにある: src/b.py, src/c.py",
        "同じ名前の関数 'z' が 2 ファイルにある: src/b.py, src/c.py",
        "同じ名前の関数 'f' が 2 ファイルにある: src/a.py, src/b.py",
    ]
    strings = trees(*["x = 'the second'\n"] * 2, *["y = 'it\\'s the first'\nx = 'the second'\n"] * 4)
    assert [(f.path, f.line, f.detail) for f in copy_dup.repeated_strings(dict(reversed(strings.items())), CONF)] == [
        ("src/c.py", 1, '同じ文字列 "it\'s the first" が 4 ファイルにある: src/c.py, src/d.py, src/e.py, src/f.py'),
        ("src/a.py", 1, f"同じ文字列 'the second' が 6 ファイルにある: {', '.join(strings)}"),
    ]


@pytest.mark.parametrize(
    "texts",
    [
        ("def f():\n    def g(): ...\ndef h():\n    def g(): ...\n",),  # 同じファイルの中の入れ子
        ("class A:\n    def f(self): ...\n", "class B:\n    def f(self): ...\n"),  # 最上位でない
        ("def check(): ...\ndef main(): ...\n", "def check(): ...\ndef main(): ...\n"),  # 同名を認める名前
        ("def f(): ...\ndef f(): ...\n", "def g(): ...\n"),  # 1 つのファイルにしか無い
        (),
    ],
)
def test_what_is_not_the_same_top_level_function(texts):
    assert copy_dup.top_functions(trees(*texts), CONF) == []


@pytest.mark.parametrize(("files", "chars", "count"), [(4, 20, 1), (3, 20, 0), (4, 7, 0), (4, 8, 1), (4, 80, 1), (4, 81, 0)])
def test_a_string_counts_by_its_files_and_length(files, chars, count):
    text = f"x = 1\ny = [{'s' * chars!r}, {'s' * chars!r}]\n"
    expected = [("copy-dup", "src/a.py", 2)] * count
    assert found(copy_dup.repeated_strings(trees(*[text] * files), CONF)) == expected


def test_docstrings_are_not_counted():
    doc = '"""同じ説明の文章です"""\n'
    text = f"{doc}class A:\n    {doc}    def f(self):\n        {doc}async def g():\n    {doc}"
    assert copy_dup.repeated_strings(trees(*[text] * 4), CONF) == []


def test_a_string_equal_to_a_docstring_is_counted():
    text = '"""同じ説明の文章です"""\nx = "同じ説明の文章です"\n'
    assert found(copy_dup.repeated_strings(trees(*[text] * 4), CONF)) == [("copy-dup", "src/a.py", 2)]


def test_the_rule_reads_only_the_product_code(plugin, rules):
    plugin.write("src/ndf/a.py", "def twice(): ...\n")
    plugin.write("tests/test_a.py", "def twice(): ...\n")
    assert copy_dup.check(plugin.scope(), rules) == []
    plugin.write("src/ndf/b.py", "def twice(): ...\n")
    for name in "cdef":
        plugin.write(f"src/ndf/{name}.py", "x = 'a repeated string'\n")
    rules["copy_dup"] = {**CONF, "min_files": 4}
    assert [f.path.rsplit("/", 1)[-1] for f in copy_dup.check(plugin.scope(), rules)] == ["a.py", "c.py"]


# --- 規則 `copy-dup-body`: 本体の正規化 ---


def normalized(source: str) -> str:
    return copy_dup.normalized_body(ast.parse(source).body[0])


def outline_and_shape(source: str):
    node = ast.parse(source).body[0]
    return copy_dup._outline(node), copy_dup._body_shape(node)


SAME = {
    "名前・引数・局所名": (
        "def f(a, b):\n    total = a - b\n    return total\n",
        "def g(x, y):\n    rest = x - y\n    return rest\n",
    ),
    "docstring・型注釈・デコレータ": (
        'def f(a):\n    """説明"""\n    return a\n',
        '@cache\ndef g(x: int) -> str:\n    """別の説明"""\n    return x\n',
    ),
    "内側の関数の注釈・docstring・デコレータ": (
        'def f(a):\n    @wraps(a)\n    def h(b: int) -> str:\n        """説明"""\n        return b\n    return h\n',
        "def g(x):\n    def k(y):\n        return y\n    return k\n",
    ),
    "内側の class のメソッドの型注釈": (
        "def f():\n    class C:\n        def m(self, a: int) -> str:\n            return a\n    return C\n",
        "def g():\n    class C:\n        def m(self, a):\n            return a\n    return C\n",
    ),
    "内包表記の中の :=": (
        "def f(xs):\n    ys = [(z := x) for x in xs]\n    return ys, z\n",
        "def g(vs):\n    ws = [(q := v) for v in vs]\n    return ws, q\n",
    ),
    "内側から外側の名前を読む": (
        "def f(a):\n    def h():\n        return a\n    return h\n",
        "def g(x):\n    def k():\n        return x\n    return k\n",
    ),
    "nonlocal と一緒の改名": (
        "def f():\n    n = 0\n    def h():\n        nonlocal n\n        n += 1\n    return h\n",
        "def g():\n    m = 0\n    def h():\n        nonlocal m\n        m += 1\n    return h\n",
    ),
    "既定値は外側": (
        "def f(a):\n    def h(a=a):\n        return a\n    return h\n",
        "def g(x):\n    def h(y=x):\n        return y\n    return h\n",
    ),
    "最初の反復対象は外側": (
        "def f(x):\n    return [x for x in x]\n",
        "def g(y):\n    return [z for z in y]\n",
    ),
    "class の本体の内包表記の要素は関数の引数": (
        "def f(x):\n    class C:\n        x = 1\n        y = [x for _ in range(x)]\n    return C\n",
        "def g(a):\n    class C:\n        x = 1\n        y = [a for _ in range(x)]\n    return C\n",
    ),
    "メソッドの引数と局所名": (
        "def f():\n    class C:\n        def m(self, a):\n            b = a\n            return b\n    return C\n",
        "def g():\n    class C:\n        def m(me, x):\n            y = x\n            return y\n    return C\n",
    ),
    "import の局所名": (
        "def f():\n    import m as x\n    return x.run()\n",
        "def g():\n    import m as y\n    return y.run()\n",
    ),
    "別名の有無": (
        "def f():\n    import m\n    return m.run()\n",
        "def g():\n    import m as x\n    return x.run()\n",
    ),
    "from の別名の有無": (
        "def f():\n    from m import h\n    return h()\n",
        "def g():\n    from m import h as k\n    return k()\n",
    ),
    "ドットを含む import どうし": (
        "def f():\n    import a.b\n    return a.b.c()\n",
        "def g():\n    import a.b\n    return a.b.c()\n",
    ),
    "class の global は外側の局所名と別": (
        "def f():\n    x = 1\n    class C:\n        global x\n        y = x\n    return C, x\n",
        "def g():\n    z = 1\n    class C:\n        global x\n        y = x\n    return C, z\n",
    ),
    "class の nonlocal はクラスの属性にしない": (
        "def f():\n    x = 0\n    class C:\n        nonlocal x\n        x = 1\n    return C, x\n",
        "def g():\n    z = 0\n    class C:\n        nonlocal z\n        z = 1\n    return C, z\n",
    ),
    "入れ子の class は外の class の属性を飛ばす": (
        "def f():\n    x = 0\n    class C:\n        x = 1\n        class D:\n            y = x\n    return C, x\n",
        "def g():\n    z = 0\n    class C:\n        x = 1\n        class D:\n            y = z\n    return C, z\n",
    ),
    "途中の関数の global で打ち切る（class）": (
        "def f():\n    x = 0\n    def g():\n        global x\n        class C:\n            y = x\n        return C\n    return g, x\n",
        "def f():\n    z = 0\n    def g():\n        global x\n        class C:\n            y = x\n        return C\n    return g, z\n",
    ),
    "途中の関数の global で打ち切る（def）": (
        "def f():\n    x = 0\n    def g():\n        global x\n        def h():\n            return x\n        return h\n    return g, x\n",
        "def f():\n    z = 0\n    def g():\n        global x\n        def h():\n            return x\n        return h\n    return g, z\n",
    ),
    "except・match の名前": (
        "def f(v):\n    try:\n        pass\n    except E as e:\n        return e\n    match v:\n        case [a, *b]:\n            return a, b\n        case {**c}:\n            return c\n",
        "def g(w):\n    try:\n        pass\n    except E as k:\n        return k\n    match w:\n        case [x, *y]:\n            return x, y\n        case {**z}:\n            return z\n",
    ),
    "lambda": ("def f(a):\n    return lambda b=a: (a, b)\n", "def g(x):\n    return lambda y=x: (x, y)\n"),
    "内側の関数の仮引数と呼ぶ側のキーワードを一緒に改名": (
        "def f(data):\n    def convert(value, *, scale):\n        return value * scale\n    return convert(value=data, scale=2)\n",
        "def g(rows):\n    def convert(item, *, factor):\n        return item * factor\n    return convert(item=rows, factor=2)\n",
    ),
}

DIFFERENT = {
    "引数の使う順": ("def f(a, b):\n    return a - b\n", "def g(a, b):\n    return b - a\n"),
    "呼ぶ先": ("def f(a):\n    return len(a)\n", "def g(a):\n    return sum(a)\n"),
    "async": ("def f(a):\n    return a\n", "async def g(a):\n    return a\n"),
    "内側の class の docstring": (
        'def f():\n    class C:\n        """a"""\n    return C\n',
        'def g():\n    class C:\n        """b"""\n    return C\n',
    ),
    "読む引数のスコープ": (
        "def f(a):\n    def g(b):\n        return a\n    return g\n",
        "def f(a):\n    def g(b):\n        return b\n    return g\n",
    ),
    "要素がモジュールの変数": (
        "def f():\n    class C:\n        y = 1\n        z = [y for _ in ()]\n    return C\n",
        "def g():\n    class C:\n        w = 1\n        z = [w for _ in ()]\n    return C\n",
    ),
    "class の本体で後から束縛する名前": (
        "def f():\n    class C:\n        ys = [i for i in range(x)]\n        x = 1\n    return C\n",
        "def g():\n    class C:\n        ys = [i for i in range(z)]\n        z = 1\n    return C\n",
    ),
    "class の本体で先に束縛する名前": (
        "def f():\n    class C:\n        x = 1\n        ys = [i for i in range(x)]\n    return C\n",
        "def g():\n    class C:\n        z = 1\n        ys = [i for i in range(z)]\n    return C\n",
    ),
    "値の無い注釈だけの名前": (
        "def f():\n    class C:\n        x: int\n        ys = [i for i in range(x)]\n    return C\n",
        "def g():\n    class C:\n        z: int\n        ys = [i for i in range(z)]\n    return C\n",
    ),
    "条件の中でだけ束縛する名前": (
        "def f(c):\n    class C:\n        if c:\n            x = 1\n        ys = [i for i in range(x)]\n    return C\n",
        "def g(c):\n    class C:\n        if c:\n            z = 1\n        ys = [i for i in range(z)]\n    return C\n",
    ),
    "公開する属性の名前": (
        "def f():\n    class C:\n        size = 1\n    return C\n",
        "def g():\n    class C:\n        length = 1\n    return C\n",
    ),
    "import の参照先": ("def f():\n    import m\n    return m.run()\n", "def g():\n    import n\n    return n.run()\n"),
    "ドットを含む import と別名": (
        "def f():\n    import a.b\n    return a.b.c()\n",
        "def g():\n    import a.b as x\n    return x.c()\n",
    ),
    "class の import の属性名": (
        "def f():\n    class C:\n        import json as codec\n    return C\n",
        "def g():\n    class C:\n        import json as parser\n    return C\n",
    ),
    "global の名前": (
        "def f():\n    class C:\n        global x\n        y = x\n    return C\n",
        "def g():\n    class C:\n        global w\n        y = w\n    return C\n",
    ),
    "基底クラスは外の class の属性": (
        "def f():\n    class C:\n        x = 1\n        class D(x):\n            pass\n    return C\n",
        "def g():\n    class C:\n        z = 1\n        class D(z):\n            pass\n    return C\n",
    ),
    "モジュールの関数へのキーワード": (
        "def f(data):\n    return convert(value=data)\n",
        "def g(data):\n    return convert(item=data)\n",
    ),
    "2 回束縛する内側の関数へのキーワード": (
        "def f(data, c):\n    def h(value):\n        return value\n    if c:\n        h = other\n    return h(value=data)\n",
        "def g(data, c):\n    def h(item):\n        return item\n    if c:\n        h = other\n    return h(item=data)\n",
    ),
    "内側の nonlocal で書き換える関数へのキーワード": (
        "def f(data, other):\n    def h(value):\n        return value\n    def swap():\n        nonlocal h\n        h = other\n    swap()\n    return h(value=data)\n",
        "def g(data, other):\n    def h(item):\n        return item\n    def swap():\n        nonlocal h\n        h = other\n    swap()\n    return h(item=data)\n",
    ),
    "** と一緒に渡すキーワード": (
        "def f(options):\n    def h(value, **rest):\n        return value\n    return h(value=1, **options)\n",
        "def g(options):\n    def h(item, **rest):\n        return item\n    return h(item=1, **options)\n",
    ),
    "途中の関数の global の名前": (
        "def f():\n    def g():\n        global x\n        def h():\n            return x\n        return h\n    return g\n",
        "def f():\n    def g():\n        global w\n        def h():\n            return w\n        return h\n    return g\n",
    ),
}


@pytest.mark.parametrize("pair", SAME.values(), ids=SAME)
def test_names_that_point_to_the_same_binding_normalize_to_the_same_body(pair):
    """同じ本体になる 2 本は、絞り込みの外形と形も同じ（絞り込みで取りこぼさない）。"""
    first, second = pair
    assert normalized(first) == normalized(second)
    assert outline_and_shape(first) == outline_and_shape(second)


@pytest.mark.parametrize("pair", DIFFERENT.values(), ids=DIFFERENT)
def test_bodies_that_read_or_expose_different_things_stay_apart(pair):
    first, second = pair
    assert normalized(first) != normalized(second)


def test_normalizing_leaves_the_tree_as_it_was():
    node = ast.parse(SAME["内側の関数の注釈・docstring・デコレータ"][0]).body[0]
    before = ast.dump(node)
    copy_dup.normalized_body(node)
    assert ast.dump(node) == before


def test_the_key_skips_empty_fields_that_only_some_versions_have():
    node = ast.parse("def f(a):\n    class C:\n        pass\n    def g():\n        return 'x'\n    return g\n").body[0]
    later = copy.deepcopy(node)
    for child in ast.walk(later):
        if isinstance(child, (ast.FunctionDef, ast.ClassDef)):
            child.type_params = []
        if isinstance(child, ast.Constant):
            del child.kind
    assert copy_dup._key(later) == copy_dup._key(node)
    assert copy_dup._key(ast.parse("f(1)")) != copy_dup._key(ast.parse("f()"))


@pytest.mark.parametrize(
    ("first", "second"),
    [("return a - b", "return a + b"), ("return a - b", "return a - b.c")],
)
def test_the_shape_separates_bodies_with_other_node_types(first, second):
    shapes = [copy_dup._body_shape(ast.parse(f"def f(a, b):\n    {text}\n").body[0]) for text in (first, second)]
    assert shapes[0] != shapes[1]


def test_the_outline_looks_at_arguments_and_direct_statements_only():
    def outline(source):
        return copy_dup._outline(ast.parse(source).body[0])

    assert outline('def f(a):\n    """d"""\n    return a\n') == outline("def g(b):\n    return b + 1\n")
    assert outline("def f(a):\n    return a\n") != outline("def f(a):\n    if a:\n        pass\n")
    assert outline("def f(a):\n    return a\n") != outline("async def f(a):\n    return a\n")
    assert outline("def f(a):\n    return a\n") != outline("def f(a, *, b):\n    return a\n")


def test_a_docstring_does_not_change_the_number_of_nodes():
    plain = ast.parse(function("f")).body[0]
    documented = ast.parse(function("f").replace(":\n", ':\n    """説明"""\n', 1)).body[0]
    assert copy_dup._body_shape(plain) == copy_dup._body_shape(documented)
    assert copy_dup._body_shape(plain)[0] >= CONF["min_body_nodes"]


# --- 規則 `copy-dup-body`: 組の集計 ---


def parsed(**files: str) -> dict[str, ast.Module]:
    return {f"src/ndf/{name}.py": ast.parse(text) for name, text in files.items()}


def bodies(given, conf=CONF):
    return copy_dup.same_bodies(given, conf, copy_dup.verified_kept(given, conf))


def test_the_same_body_under_another_name_is_one_finding_on_the_later_function():
    given = parsed(a=function("load"), b="x = 1\n\n\n" + function("read", a="items", b="factor"))
    (finding,) = bodies(given)
    assert (finding.rule, finding.path, finding.line) == ("copy-dup-body", "src/ndf/b.py", 4)
    assert finding.related == ("src/ndf/a.py",)
    for word in ("'read'", "src/ndf/a.py:1", "'load'", "README.md"):
        assert word in finding.detail


@pytest.mark.parametrize(
    ("names", "count"),
    [
        (("load", "load", "load"), 0),  # 同じ名前の組は `copy-dup` が数える
        (("load", "load", "read"), 2),  # 同名の 3 本のうち 1 本の改名
        (("load", "read", "fetch"), 2),  # 同名の 3 本のうち 2 本を別々の名前へ
        (("load", "read", "fetch", "pull"), 3),  # 既存の組へのコピーの追加で 1 件増える
    ],
)
def test_the_count_is_the_copies_beyond_the_first(names, count):
    assert len(bodies(parsed(**{f"m{i}": function(name) for i, name in enumerate(names)}))) == count


def test_different_bodies_are_not_counted_with_or_without_the_same_name():
    assert bodies(parsed(a=function("load"), b=function("load", OTHER))) == []
    assert bodies(parsed(a=function("load"), b=function("read", OTHER))) == []


def test_copies_in_one_file_and_short_bodies_are_not_counted():
    assert bodies(parsed(a=function("load") + "\n\n" + function("read"))) == []
    short = "def {}(a):\n    return a\n"
    assert bodies(parsed(a=short.format("f"), b=short.format("g"))) == []


def test_inner_annotations_do_not_hide_a_copy():
    inner = "def {name}(rows):\n    def pick(item{note}){returns}:\n{doc}        return item.value + item.size\n    return [pick(row) for row in rows if row]\n"
    plain = inner.format(name="first", note="", returns="", doc="")
    noted = inner.format(name="second", note=": int", returns=" -> str", doc='        """説明"""\n').replace(
        "    def pick", "    @cache\n    def pick"
    )
    assert len(bodies(parsed(a=plain, b=noted))) == 1


def spy(monkeypatch, name: str) -> list[str]:
    """`copy_dup.<name>` を、呼ばれた関数の名前を覚える形に差し替える。"""
    seen: list[str] = []
    real = getattr(copy_dup, name)

    def remember(node):
        seen.append(node.name)
        return real(node)

    monkeypatch.setattr(copy_dup, name, remember)
    return seen


def test_only_candidates_are_walked_and_normalized(monkeypatch):
    shifted = LONG.replace("total - {b}", "total + {b}")
    given = parsed(
        a=function("load") + "\n\ndef alone(a):\n    if a:\n        return a\n",
        b=function("read") + "\n\n" + function("shifted", shifted).replace("(rows, scale)", "(rows, scale, extra)"),
        c=function("minus", shifted),
    )
    shaped = spy(monkeypatch, "_body_shape")
    normalized_names = spy(monkeypatch, "normalized_body")
    expected = bodies(given)
    assert sorted(shaped) == ["load", "minus", "read"]
    assert sorted(normalized_names) == ["load", "read"]
    monkeypatch.setattr(copy_dup, "_outline", lambda _node: ())
    assert bodies(given) == expected


# --- 共通にせず残す関数（`copy_dup.kept`） ---


def kept(*functions: tuple[str, str], body: str = "same") -> dict:
    return {"functions": [{"path": path, "name": name} for path, name in functions], "body": body, "reason": "理由"}


def with_kept(*items: dict) -> dict:
    return {**CONF, "kept": list(items)}


@pytest.mark.parametrize("copy_file", ["a0", "z"])
def test_a_kept_group_counts_as_one_function_against_a_new_copy(copy_file):
    given = parsed(b=function("load"), c=function("read"))
    conf = with_kept(kept(("b.py", "load"), ("c.py", "read")))
    assert bodies(given, conf) == []
    given |= parsed(**{copy_file: function("fetch")})
    (finding,) = bodies(given, conf)
    new, old = f"src/ndf/{copy_file}.py", "src/ndf/b.py"
    assert (finding.path, finding.related) == ((old, (new,)) if copy_file == "a0" else (new, (old,)))


def test_a_kept_function_is_normalized_once_per_rule(monkeypatch):
    given = parsed(a=function("load"), b=function("read"), c=function("fetch"))
    normalized_names = spy(monkeypatch, "normalized_body")
    assert len(bodies(given, with_kept(kept(("a.py", "load"), ("b.py", "read"))))) == 1
    assert sorted(normalized_names) == ["fetch", "load", "read"]


def test_a_differs_function_is_normalized_once_per_rule(monkeypatch):
    given = parsed(a=function("load"), b=function("load", OTHER), c=function("fetch"))
    normalized_names = spy(monkeypatch, "normalized_body")
    assert len(bodies(given, with_kept(kept(("a.py", "load"), ("b.py", "load"), body="differs")))) == 1
    assert sorted(normalized_names) == ["fetch", "load", "load"]


def test_kept_applies_to_the_listed_functions_only():
    short = "def load(a):\n    return a\n\n\ndef save(a):\n    return a\n"
    given = parsed(a=short, b=short)
    conf = with_kept(kept(("a.py", "load"), ("b.py", "load")))
    names = [f.detail for f in copy_dup.top_functions(given, conf, copy_dup.verified_kept(given, conf))]
    assert len(names) == 1 and "'save'" in names[0]
    given |= parsed(c="def load(a):\n    return a\n")
    assert len(copy_dup.top_functions(given, conf, copy_dup.verified_kept(given, conf))) == 2


@pytest.mark.parametrize("second", [function("load", OTHER), "def load(name):\n    return shared(name, strict=True)\n"])
def test_a_differs_item_excuses_the_name_only(second):
    given = parsed(a=function("load"), b=second)
    conf = with_kept(kept(("a.py", "load"), ("b.py", "load"), body="differs"))
    table = copy_dup.verified_kept(given, conf)
    assert copy_dup.top_functions(given, conf, table) == []
    assert copy_dup.same_bodies(given, conf, table) == []


# --- `ndf check` のエントリポイント ---


class Entry:
    """合成のプラグインへ `ndf check` のエントリポイント（`run.main`）を同じプロセスで当てる。子のプロセスは起動しない。"""

    def __init__(self, plugin, monkeypatch, capsys, last_result) -> None:
        self.plugin, self.capsys, self.last_result = plugin, capsys, last_result
        self.changed: set[str] = set()
        self.rules = model.load_rules()
        monkeypatch.setattr(identity, "ROOT", plugin.root)
        monkeypatch.setattr(run, "load_rules", self.load)
        monkeypatch.setattr(run, "_repo_root", lambda _root: plugin.repo)
        monkeypatch.setattr(run, "_changed_paths", lambda *_: frozenset(self.changed))
        monkeypatch.setattr(run.lint, "scan", lambda *_: defaultdict(set))
        monkeypatch.setattr(run, "_git_stdout", lambda *_: b"c1\n")
        monkeypatch.setattr(run, "_ratchet_base", lambda *_: {})
        monkeypatch.setattr(subprocess, "Popen", lambda *a, **_: pytest.fail(f"子のプロセスを起動した: {a}"))

    def load(self) -> dict:
        path = self.plugin.repo / "rules.json"
        path.write_text(json.dumps(self.rules), encoding="utf-8")
        return model.load_rules(path)

    def write(self, name: str, text: str, changed: bool = False) -> str:
        path = self.plugin.write(f"src/ndf/{name}.py", text)
        rel = path.relative_to(self.plugin.repo).as_posix()
        if changed:
            self.changed.add(rel)
        return rel

    def baseline(self, **counts: int) -> None:
        path = self.plugin.root / ratchet.RATCHET_REL
        data = json.loads(path.read_text(encoding="utf-8"))
        for rule, count in counts.items():
            data["rules"][rule.replace("_", "-")]["max"] = count
        path.write_text(json.dumps(data), encoding="utf-8")

    def run(self, *args: str) -> tuple[int, dict]:
        code = run.main(list(args))
        return code, self.last_result(self.capsys.readouterr().out)

    def found(self, report: dict, rule: str) -> list[dict]:
        """`rule` の指摘のうち、基準の行の要約でないもの。"""
        return [i for i in report["items"] if i["rule"] == rule and not i["path"].endswith("ratchet.json")]


@pytest.fixture
def entry(request, monkeypatch, capsys, last_result):
    monkeypatch.setattr(git_sandbox, "sh", lambda *_, **__: "")  # 差し替えたエントリポイントは git を読まない
    return Entry(request.getfixturevalue("plugin"), monkeypatch, capsys, last_result)


FAILED = exit_codes.code_of("failed")
UNREADABLE = exit_codes.unreadable_code()


def test_a_copy_over_the_baseline_fails_the_check(entry):
    entry.write("b", function("load"))
    assert entry.run()[0] == 0
    new = entry.write("z", function("read"), changed=True)
    code, report = entry.run()
    assert code == FAILED
    assert [i["path"] for i in entry.found(report, "copy-dup-body")] == [new]


def test_a_copy_in_a_file_sorted_first_is_still_listed(entry):
    """指摘は変更していない既存の関数に付くが、元のファイルが変更したファイルなので残る。"""
    old = entry.write("m", function("load"))
    entry.write("x", function("keep", OTHER))
    entry.write("y", function("hold", OTHER))
    entry.baseline(copy_dup_body=1)
    new = entry.write("a", function("read"), changed=True)
    code, report = entry.run()
    assert code == FAILED
    (item,) = entry.found(report, "copy-dup-body")
    assert item["path"] == old and new in item["detail"] and "'read'" in item["detail"]


def test_a_same_name_in_a_file_sorted_last_is_still_listed(entry):
    entry.write("a", function("load"))
    new = entry.write("z", function("load", OTHER), changed=True)
    code, report = entry.run()
    assert code == FAILED
    (item,) = entry.found(report, "copy-dup")
    assert item["detail"].startswith("同じ名前の関数 'load'") and new in item["detail"]


def test_renaming_a_different_body_passes_once_the_baseline_is_lowered(entry):
    """受け入れ条件 8。"""
    entry.write("a", function("load"))
    entry.write("b", function("load", OTHER))
    entry.baseline(copy_dup=1)
    assert entry.run("--ratchet-base", "base")[0] == 0
    entry.write("b", function("listing", OTHER), changed=True)
    code, report = entry.run()
    assert code == FAILED
    assert [i["rule"] for i in report["items"]] == ["copy-dup"]
    code, report = entry.run("--write-spec")
    assert [i for i in report["items"] if i["rule"].startswith("copy-dup")] == []
    code, report = entry.run()
    assert (code, report["items"]) == (0, [])


def test_fewer_copies_than_the_baseline_fail_until_it_is_lowered(entry):
    entry.write("a", function("load"))
    entry.baseline(copy_dup_body=1)
    code, report = entry.run()
    assert code == FAILED and [i["rule"] for i in report["items"]] == ["copy-dup-body"]
    assert "--write-spec" in report["items"][0]["detail"]
    entry.run("--write-spec")
    assert ratchet.baseline(entry.plugin.root / ratchet.RATCHET_REL)["copy-dup-body"].max == 0
    assert entry.run()[0] == 0


def _item(**changes) -> dict:
    return {**kept(("a.py", "load"), ("b.py", "read")), **changes}


BROKEN_SETTINGS = {
    "min_body_nodes が無い": {"min_body_nodes": None},
    "min_body_nodes が 0": {"min_body_nodes": 0},
    "min_body_nodes が真偽値": {"min_body_nodes": True},
    "min_body_nodes が文字列": {"min_body_nodes": "20"},
    "kept が無い": {"kept": None},
    "kept が list でない": {"kept": {}},
    "項目がオブジェクトでない": {"kept": ["a.py"]},
    "関数が 1 本": {"kept": [kept(("a.py", "load"))]},
    "理由が空": {"kept": [_item(reason="")]},
    "path が空": {"kept": [kept(("", "load"), ("b.py", "read"))]},
    "name が文字列でない": {"kept": [kept(("a.py", 1), ("b.py", "read"))]},
    "同じ関数が 2 つの項目": {"kept": [_item(), kept(("b.py", "read"), ("c.py", "load"))]},
    "body が null": {"kept": [_item(body=None)]},
    "body が知らない値": {"kept": [_item(body="other")]},
    "differs の名前がそろわない": {"kept": [_item(body="differs")]},
}


@pytest.mark.parametrize("changes", BROKEN_SETTINGS.values(), ids=BROKEN_SETTINGS)
def test_a_broken_setting_stops_the_check(entry, changes):
    entry.write("a", function("load"))
    entry.write("b", function("read"))
    conf = entry.rules["copy_dup"]
    for key, value in changes.items():
        conf.pop(key) if value is None else conf.update({key: value})
    code, report = entry.run()
    assert (code, report["cause"]["kind"]) == (UNREADABLE, "config_broken")
    assert "copy_dup" in report["summary"]


UNMATCHED = {
    "関数が無い": (function("load"), function("other"), "same"),
    "本体が一致しない": (function("load"), function("read", OTHER), "same"),
    "同じ名前の定義が 2 つ": ("def load(a): ...\n\n\n" + function("load"), function("read"), "same"),
    "differs の関数が無い": (function("load"), function("other"), "differs"),
    "differs の本体が同じになった": (function("load"), function("load", a="items", b="factor"), "differs"),
    "短い本体が同じになった": ("def load(a):\n    return a\n", "def load(b):\n    return b\n", "differs"),
}


@pytest.mark.parametrize("only", [(), ("--only", "copy-dup"), ("--only", "copy-dup-body")])
@pytest.mark.parametrize("case", UNMATCHED.values(), ids=UNMATCHED)
def test_a_kept_item_that_no_longer_holds_stops_each_rule(entry, case, only):
    first, second, body = case
    entry.write("a", first)
    entry.write("b", second)
    name = "load" if body == "differs" else "read"
    entry.rules["copy_dup"]["kept"] = [kept(("a.py", "load"), ("b.py", name), body=body)]
    code, report = entry.run(*only)
    assert (code, report["cause"]["kind"]) == (UNREADABLE, "config_broken")
    assert "a.py" in report["summary"]


@pytest.mark.parametrize(
    "item",
    [
        kept(("a.py", "load"), ("b.py", "read")),
        {k: v for k, v in kept(("a.py", "load"), ("b.py", "read")).items() if k != "body"},
    ],
)
def test_a_kept_pair_passes_the_check(entry, item):
    entry.write("a", function("load"))
    entry.write("b", function("read"))
    entry.rules["copy_dup"]["kept"] = [item]
    assert entry.run()[0] == 0


@pytest.mark.parametrize("body", ["same", "differs"])
def test_a_short_same_name_pair_can_be_kept(entry, body):
    entry.write("a", "def load(a):\n    return a\n")
    entry.write("b", "def load(a):\n    return a\n" if body == "same" else "def load(a):\n    return -a\n")
    entry.rules["copy_dup"]["kept"] = [kept(("a.py", "load"), ("b.py", "load"), body=body)]
    assert entry.run()[0] == 0
