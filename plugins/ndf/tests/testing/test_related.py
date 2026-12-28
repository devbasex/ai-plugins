"""テストのファイルとコードの言語の見分け方と、import の読み取り（`ndf.testing.related`）。"""

from __future__ import annotations

import pytest

from ndf.testing import related


def test_imports_of_resolves_relative_imports_with_a_path():
    got = related.imports_of("from .conftest import F\nfrom .. import up\nimport os\n", path="a/tests/x/test_y.py")
    assert got == frozenset({"a.tests.x.conftest", "a.tests.x.conftest.F", "a.tests.up", "os"})


def test_is_test_file_reads_the_names_and_directories_but_not_the_support_files():
    # 現状固定（#7465）: 関連するテストの選び方を消した後も残る呼び手（測定・検査・レビュー）が使う見分け方
    picked = ["pkg/test_a.py", "pkg/a_test.py", "tests/README.md", "web/button.test.ts", "tests/conftest.py"]
    others = ["conftest.py", "pkg/latest_version.py", "pkg/contest_rules.ts", "lib/foo.py"]
    assert [p for p in [*picked, *others] if related.is_test_file(p)] == picked


def test_code_language_takes_the_code_rows_only():
    # 現状固定（#7465）
    found = [related.code_language(p) for p in ("lib/foo.py", "tests/README.md", "lib/foo.json")]
    assert [None if row is None else row["id"] for row in found] == ["python", None, None]


def test_imports_of_reads_absolute_imports_and_refuses_broken_source():
    # 現状固定（#7465）
    assert related.imports_of("import a.b\nfrom c import d\n", "x.py") == frozenset({"a.b", "c", "c.d"})
    with pytest.raises(SyntaxError):
        related.imports_of("def broken(:\n", "x.py")
