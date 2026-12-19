"""指標の測定（`codemetrics`）: ツールの出力の読み取り・言語の分け・測れない理由（#1319 の test_code_metrics*.py を戻したもの）。

ツール（lizard・jscpd・vulture）は偽物に置き換える。出力の形は 2026-12-14 のバージョンの実物で確かめた（今はバージョンを固定せず最新を使う。#6507）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from ndf.domains.run import codemetrics as cm

# 言語ごとの見本。偽の lizard は `function` か `def` の行を、分岐の数（`if` の数 + 1）の複雑度で返す
SAMPLES = {
    "src/a.py": "def a(x):\n    if x:\n        return 1\n    return 2",
    "web/b.ts": "function b(x) {\n  if (x) { return 1 }\n  if (!x) { return 2 }\n}",
    "app/C.php": "<?php\nfunction c($x) {\n  if ($x) { return 1; }\n}",
}
FAKE = """#!{python}
import json, os, re, sys, time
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
    print("src/a.py:1: unused function 'a' (60% confidence)\\nsrc/a.py:2: unused variable 'v' (60% confidence)")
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
    assert found.clones == (cm.Clone(9, (("app/C.php", 1, 9), ("web/b.ts", 1, 9))),)
    assert [u.text for u in found.unused] == ["`src/a.py:1` の `a`"]  # 変数は数えない
    assert found.files == {"src/a.py": 4, "web/b.ts": 4, "app/C.php": 4}
    assert found.gaps_of("complexity") == set() == found.gaps_of("clones")
    for python_only in ("unused", "copies", "cyclic"):
        assert found.gaps_of(python_only) == {("php", cm.UNSUPPORTED_LANGUAGE), ("typescript", cm.UNSUPPORTED_LANGUAGE)}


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
    assert found.block_places == (cm.Clone(4, (("a.ts", 1, 5), ("b.ts", 2, 6))),)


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
