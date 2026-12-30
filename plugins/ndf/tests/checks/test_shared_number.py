from __future__ import annotations

import pytest

from ndf import identity
from ndf.checks import ratchet, run, shared_number
from ndf.contracts import exit_codes


def _short(path: str) -> str:
    return path.partition("/src/ndf/")[2]


def found(plugin) -> list[tuple[str, int, list[str]]]:
    """指摘ごとの、定義のファイル・行・読む側のファイル。"""
    return [(_short(f.path), f.line, [_short(p) for p in f.related]) for f in shared_number.check(plugin.scope(), {})]


@pytest.mark.parametrize(
    "reader",
    [
        "from ndf.a import WAIT\n",
        "from ndf.a import WAIT as LIMIT\n",
        "from .a import WAIT\n",
        "from ndf import a\nx = a.WAIT\n",
        "from ndf import a as other\nx = other.WAIT\n",
        "import ndf.a\nx = ndf.a.WAIT\n",
        "import ndf.a as other\nx = other.WAIT.real\ny = other.WAIT\n",
        "def f():\n    from ndf import a\n    return a.WAIT\n",
    ],
)
def test_a_number_read_by_another_module_is_one_finding(plugin, reader):
    plugin.write("src/ndf/a.py", "\nWAIT = 5\n")
    plugin.write("src/ndf/b.py", reader)
    assert found(plugin) == [("a.py", 2, ["b.py"])]


@pytest.mark.parametrize("line", ["WAIT = 0.5", "WAIT: int = 5", "WAIT = -1", "WAIT = 24 * 60"])
def test_every_form_of_a_number_is_counted(plugin, line):
    plugin.write("src/ndf/a.py", line + "\n")
    plugin.write("src/ndf/b.py", "from ndf.a import WAIT\n")
    assert len(found(plugin)) == 1


@pytest.mark.parametrize("line", ["WAIT = 'five'", "WAIT = True", "WAIT = (1, 2)", "WAIT = 'a' * 3", "def f():\n    WAIT = 5"])
def test_a_constant_that_is_not_a_top_level_number_is_not_counted(plugin, line):
    plugin.write("src/ndf/a.py", line + "\n")
    plugin.write("src/ndf/b.py", "from ndf.a import WAIT\n")
    assert found(plugin) == []


def test_a_number_read_only_by_its_own_module_or_a_test_is_not_counted(plugin):
    plugin.write("src/ndf/a.py", "from ndf import a\nWAIT = 5\nx = a.WAIT + WAIT\n")
    plugin.write("src/ndf/b.py", "from ndf import a\nWAIT = 5\nx = WAIT\n")
    plugin.write("tests/test_a.py", "from ndf.a import WAIT\n")
    assert found(plugin) == []


def test_many_readers_of_one_number_are_one_finding(plugin):
    plugin.write("src/ndf/a.py", "WAIT = 5\n")
    plugin.write("src/ndf/b.py", "from ndf.a import WAIT\n")
    plugin.write("src/ndf/c.py", "from ndf.a import WAIT\n")
    assert found(plugin) == [("a.py", 1, ["b.py", "c.py"])]


def test_the_check_fails_when_the_count_exceeds_the_limit(plugin, monkeypatch, capsys, last_result):
    # 基準は 0 件（`plugin` が書く）。文字列の定数を足しても通り、数の定数をほかのモジュールが読むと落ちる
    monkeypatch.setattr(identity, "ROOT", plugin.root)
    plugin.write("src/ndf/a.py", "NAME = 'five'\nWAIT = 5\n")
    plugin.write("src/ndf/b.py", "from ndf.a import NAME\n")
    plugin.commit()
    argv = ["--only", shared_number.RULE]
    assert run.main(argv) == 0
    capsys.readouterr()
    plugin.write("src/ndf/b.py", "from ndf.a import NAME, WAIT\n")
    assert run.main(argv) == exit_codes.code_of("failed")
    items = last_result(capsys.readouterr().out)["items"]
    assert [(i["rule"], i["path"].rpartition("/")[2]) for i in items] == [
        (shared_number.RULE, "a.py"),
        (shared_number.RULE, ratchet.RATCHET_REL.rpartition("/")[2]),
    ]
