"""指標の測定（`codemetrics`）: ツールの出力の読み取り・言語の分け・測れない理由（#1319 の test_code_metrics*.py を戻したもの）。

ツール（lizard・jscpd・vulture）は偽物に置き換える。出力の形は 2026-12-14 のバージョンの実物で確かめた（今はバージョンを固定せず最新を使う。#6507）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from ndf.domains.release import ndf_settings
from ndf.domains.run import codemetrics as cm
from ndf.domains.run import debt, debt_places

# 言語ごとの見本。偽の lizard は `function` か `def` の行を、分岐の数（`if` の数 + 1）の複雑度で返す
SAMPLES = {
    "src/a.py": "def a(x):\n    if x:\n        return 1\n    return 2",
    "web/b.ts": "function b(x) {\n  if (x) { return 1 }\n  if (!x) { return 2 }\n}",
    "app/C.php": "<?php\nfunction c($x) {\n  if ($x) { return 1; }\n}",
}
FAKE = """#!{python}
import ast, json, os, re, sys, time
from fnmatch import fnmatchcase
from pathlib import Path
args = sys.argv[1:]
name = next(n for n in ("lizard", "jscpd", "vulture") if any(a.startswith(n) for a in args))
mode = os.environ.get("FAKE_" + name.upper(), "")
if mode == "fail" or (mode == "offline-only" and "--offline" not in args):
    sys.exit("boom")
if mode == "garbage":
    print("not,a csv")
    sys.exit(0)
if mode == "slow":
    time.sleep(60)
code = sorted(p for p in Path(".").rglob("*") if p.is_file())
if name == "lizard":
    for p in code:
        if found := re.search(r"(?:function|def) (\\w+)", p.read_text()):
            lines, n = p.read_text().count("\\n"), p.read_text().count("if ") + 1
            print(f'1,{{n}},9,1,{{lines}},"at","./{{p}}","{{found[1]}}","{{found[1]}}()",1,{{lines}}')
elif name == "jscpd":
    assert "--no-gitignore" in args
    side = lambda p: {{"name": str(p.resolve()), "start": 1, "end": 9}}
    found = [{{"format": "x", "lines": 9, "firstFile": side(code[0]), "secondFile": side(code[-1])}}]
    Path(args[-1], "jscpd-report.json").write_text(json.dumps({{"duplicates": found}}))
else:
    ignored = args[args.index("--ignore-decorators") + 1].split(",")
    named = lambda d: "@" + ast.unparse(d.func if isinstance(d, ast.Call) else d)
    for p in Path(".").rglob("*.py"):
        for f in ast.walk(ast.parse(p.read_text())):
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not any(fnmatchcase(named(d), i) for d in f.decorator_list for i in ignored):
                    print(f"{{p}}:{{f.lineno}}: unused function '{{f.name}}' (60% confidence)")
    print("src/a.py:2: unused variable 'v' (60% confidence)")
    sys.exit(3)
"""


@pytest.fixture
def tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """偽のランナー（uvx・npx）を PATH の先頭に置く。"""
    for name in ("uvx", "npx"):
        made = tmp_path / "bin" / name
        made.parent.mkdir(exist_ok=True)
        made.write_text(FAKE.format(python=sys.executable), encoding="utf-8")
        made.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=":")
    monkeypatch.setattr(cm, "which", lambda name: str(tmp_path / "bin" / name))
    return tmp_path


def measure(files: dict[str, str]) -> cm.Snapshot:
    return cm.measure({p: text.split("\n") for p, text in files.items()}, 3)


def test_Python_と_TypeScript_と_PHP_の指標を測り_測れない指標は理由の識別子で出す(tools: Path) -> None:
    found = measure(SAMPLES)
    assert {(f.path, f.name, f.complexity, f.lines) for f in found.functions} == {
        ("src/a.py", "a", 2, 4),
        ("web/b.ts", "b", 3, 4),
        ("app/C.php", "c", 2, 4),
    }
    assert [f.name for f in found.complex_functions(2)] == ["b"]
    assert [c.places for c in found.clones] == [(("app/C.php", 1, 9), ("web/b.ts", 1, 9))]
    assert [u.text for u in found.unused] == ["`src/a.py:1` の `a`"]  # 変数は数えない
    assert found.files == {"src/a.py": 4, "web/b.ts": 4, "app/C.php": 4}
    assert found.gaps_of("complexity") == set() == found.gaps_of("clones")
    for python_only in ("unused", "copies", "cyclic"):
        assert found.gaps_of(python_only) == {("php", cm.UNSUPPORTED_LANGUAGE), ("typescript", cm.UNSUPPORTED_LANGUAGE)}


@pytest.mark.parametrize(
    ("decorator", "names"),
    [
        *((f"@{d}\n", []) for d in ('router.get("/x")', 'app.post("/x")', 'users.api_route("/x", methods=["GET"])', 'api.v1.delete("/x")')),
        *(
            (f"@{d}\n", [])
            for d in ('app.websocket("/x")', 'app.on_event("startup")', 'app.middleware("http")', "app.exception_handler(E)")
        ),
        *(
            (f"@{module}{d}\n", [])
            for module in ("", "pydantic.")
            for d in (
                'model_validator(mode="after")',
                'field_validator("x")',
                'field_serializer("x")',
                "model_serializer",
                "computed_field\n@property",
            )
        ),
        ("", ["f"]),
        ("@functools.cache\n", ["f"]),  # 登録しないデコレータ
    ],
)
def test_フレームワークに登録するデコレータの付いた関数だけを_使われないコードの候補から外す(
    tools: Path, decorator: str, names: list[str]
) -> None:
    """#7506・#8182: 偽の vulture は、どの関数も呼ばれていないとみなし、`--ignore-decorators` に当たるものだけを出さない（パターンの当て方は実物と同じ）。"""
    found = measure({"src/a.py": f"{decorator}async def f(): ..."})
    assert [u.text.rpartition(" ")[2] for u in found.unused] == [f"`{n}`" for n in names]


@pytest.mark.parametrize("mode, reason", [("fail", cm.TOOL_FAILED), ("garbage", cm.UNREADABLE_OUTPUT), ("slow", cm.TOOL_TIMEOUT)])
def test_ツールが落ちても_読めなくても_遅くても_理由を残してほかの指標を測る(
    tools: Path, monkeypatch: pytest.MonkeyPatch, mode: str, reason: str
) -> None:
    monkeypatch.setenv("FAKE_LIZARD", mode)
    monkeypatch.setattr(cm.limits, "seconds", lambda name, real=cm.limits.seconds: 2 if name == "run.code-metrics" else real(name))
    found = measure(SAMPLES)
    assert found.functions == () and found.gaps_of("complexity") == {(lang, reason) for lang in ("python", "typescript", "php")}
    assert found.files


def test_最新を取れずにツールが落ちても_手元のキャッシュのバージョンで測り直す(tools: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#6507: 偽のランナーは `--offline` が無いと落ちる（最新を取れない）。測定は止まらず、同じ指標がそろう。"""
    expected = measure(SAMPLES)
    for name in ("LIZARD", "JSCPD", "VULTURE"):
        monkeypatch.setenv(f"FAKE_{name}", "offline-only")
    found = measure(SAMPLES)
    assert found == expected
    assert found.gaps_of("complexity") == set() == found.gaps_of("clones")
    assert [u.text for u in found.unused] == ["`src/a.py:1` の `a`"]


def test_ランナーが無ければ_tool_missing_で_重複の塊は自前で場所まで測る() -> None:
    same = "x = 1\n\ny = 2\nz = 3\nw = 4"
    found = measure({"a.ts": same, "b.ts": f"// 頭\n{same}"})
    assert found.gaps_of("complexity") == {("typescript", cm.TOOL_MISSING)} == found.gaps_of("clones")
    # 3 行の塊 2 つが 1 行ずれて続くので、場所は 1 つにまとめる
    assert len(found.blocks) == 2
    assert found.block_places == (cm.Clone(4, (("a.ts", 1, 5), ("b.ts", 2, 6)), "x=1y=2z=3w=4"),)


def test_import_の循環に入るファイルと_同じ名前の関数を数える() -> None:
    found = measure(
        {
            "src/p/__init__.py": "",
            "src/p/a.py": "from p import b\nimport json\ndef same(): pass",
            "src/p/b.py": "from .c import z\ndef same(): pass",
            "src/p/c.py": "import p.a",
            "src/p/json.py": "from p import a",  # 標準の json を import しても、この名前には当たらない
        }
    )
    assert found.cyclic == ("src/p/a.py", "src/p/b.py", "src/p/c.py")
    assert [c.paths for c in found.copies] == [("src/p/a.py", "src/p/b.py")]


def test_言語は最も長い拡張子で決め_コードでないファイルは数えない() -> None:
    assert [cm.language_of(p) for p in ("a/x.blade.php", "a/x.php", "a/x.tsx", "a/x.md", "package-lock.json")] == [
        "blade",
        "php",
        "typescript",
        None,
        None,
    ]


# --- import の並びだけの一致（#7312） ----------------------------------

BOUNDS = ndf_settings.DEBT_DEFAULTS
IMPORTS = "\n".join(["from __future__ import annotations", *(f"import m{i}" for i in range(7))])
SPLIT_IMPORTS = "from a import (\n    b,  # 注（1\n\n    c,\n    d,\n)\n\n# 区切り\nimport e\nfrom f import g, \\\n    h\nimport i"
TS_IMPORTS = '/* 頭\n * の注 */\nimport a from "a";\nimport {\n  b,\n  c,\n} from "b";\n\n// 区切り\nimport "d";\nimport * as e from "e";'
GO_IMPORTS = "import (\n" + "\n".join(f'\t"p/m{i}"' for i in range(7)) + "\n)"


def _three(shared: str, suffix: str = "py") -> dict[str, str]:
    """前後の行が違い、`shared` だけが一致する 3 つのファイル。"""
    return {f"src/{n}.{suffix}": f"first_{n}()\n{shared}\nlast_{n}()" for n in "abc"}


def _duplicate_keys(found: cm.Snapshot) -> list[str]:
    return [p.key for p in debt_places.exceeding(found, BOUNDS) if p.key.startswith("duplicate:")]


def _blocks(files: dict[str, str]) -> cm.Snapshot:
    return cm.measure({p: text.split("\n") for p, text in files.items()}, BOUNDS["block_lines"])


@pytest.mark.parametrize(
    ("shared", "suffix"),
    [
        (IMPORTS, "py"),
        (f'"""\n\n{IMPORTS}', "py"),  # 冒頭の docstring を閉じる行から続く
        (SPLIT_IMPORTS, "py"),
        (TS_IMPORTS, "ts"),
        (GO_IMPORTS, "go"),
        ("\n".join(f"use App\\M{i};" for i in range(7)), "php"),
        ("\n".join(f"#include <m{i}.h>" for i in range(7)), "c"),
        ("use a::{\n    b,\n    c,\n};\n" + "\n".join(f"use m{i};" for i in range(4)), "rs"),
        ("\n".join(f"using System.M{i};" for i in range(7)), "cs"),
    ],
)
def test_import_の並びだけが一致する_3_つのファイルは_重複の所が_0_件(shared: str, suffix: str) -> None:
    found = _blocks(_three(shared, suffix))
    assert found.blocks == () == found.block_places
    assert _duplicate_keys(found) == []


@pytest.mark.parametrize(
    ("shared", "suffix", "lines"),
    [
        (f"{IMPORTS}\nrun(m1)", "py", 9),
        (f"{IMPORTS}; run(m1)", "py", 8),  # import と同じ行の処理
        (f"{TS_IMPORTS}\nrun(a);", "ts", 11),
        ("\n".join(f"# {i}" for i in range(8)), "py", 8),  # コメントだけの並びは import の並びでない
        ("\n".join(f"    use Trait{i};" for i in range(8)), "php", 8),  # クラスの中の trait
        ("\n".join(f"#define M{i}" for i in range(8)), "c", 8),
        ("call(\n" + "\n".join(f"    v{i}," for i in range(7)) + "\n)", "py", 9),
    ],
)
def test_import_でない行まで一致する塊は_並びの全体を重複に数える(shared: str, suffix: str, lines: int) -> None:
    found = _blocks(_three(shared, suffix))
    assert [c.lines for c in found.block_places] == [lines]
    assert len(found.blocks) == lines - BOUNDS["block_lines"] + 1
    assert len(_duplicate_keys(found)) == 1


@pytest.mark.parametrize(("tail", "grown"), [("", False), ("\nrun(m1)\nrun(m2)", True)])
def test_import_の並びだけが一致するファイルが増えても_重複の塊は増えない(tail: str, grown: bool) -> None:
    after = _three(IMPORTS + tail)
    before = {"src/a.py": after["src/a.py"]}
    reasons = debt.exceeded(debt.Measured(0, 0, [], _blocks(before), _blocks(after)), BOUNDS)
    assert any("重複の塊" in r for r in reasons) is grown


@pytest.mark.parametrize(
    ("shared", "count"),
    [
        ("\n".join(f"import m{i}" for i in range(12)), 0),
        ("\n".join([*(f"import m{i}" for i in range(12)), "run(m1)"]), 1),
        ("\n".join(["  }", "  );"] * 6), 0),
        ("\n".join([*(["  }", "  );"] * 6), "run()"]), 1),
    ],
)
def test_jscpd_の報告も_import_か閉じる括弧の並びだけの一致は出さず_処理の行まで一致すれば出す(
    tools: Path, monkeypatch: pytest.MonkeyPatch, shared: str, count: int
) -> None:
    """jscpd の範囲は、途中まで一致した次の行（`def f_a` と `def f_b`）も含む。自前の塊は `block_lines` を大きくして外す。"""
    files = {f"src/{n}.py": f"{shared}\ndef f_{n}(): ...".split("\n") for n in "ab"}
    size = len(files["src/a.py"])
    monkeypatch.setattr(cm, "read_jscpd", lambda out, root: [cm.Clone(size, (("src/a.py", 1, size), ("src/b.py", 1, size)))])
    assert len(_duplicate_keys(cm.measure(files, 100))) == count


# --- 閉じるタグと括弧だけの一致（#7946） ----------------------------------

CLOSING = "          </li>\n        ))}\n      </ul>\n    </>\n  );\n}"


@pytest.mark.parametrize(
    ("shared", "count"),
    [
        (CLOSING, 0),
        ("      },\n    ],\n  });\n};\n\n/>\n):\n,", 0),  # 区切りの記号が混じる
        (f"          <b>{{name}}</b>\n{CLOSING}", 1),
        (f"{CLOSING}\nrun();", 1),
    ],
)
def test_閉じるタグと括弧と区切りの記号だけの一致は重複に数えず_処理を含めば並びの全体を数える(shared: str, count: int) -> None:
    found = _blocks(_three(shared, "tsx"))
    assert len(_duplicate_keys(found)) == len(found.block_places) == count
    assert bool(found.blocks) is bool(count)
