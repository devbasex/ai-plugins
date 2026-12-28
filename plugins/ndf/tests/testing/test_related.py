"""関連するテストの選び方（`ndf.testing.related`。#4850 の決定 5・受け入れ条件 15）。

cross-refactoring の項目の範囲テスト（#3049）と cross-review のラウンドテストが、同じ差分から同じテストのファイルを選ぶ。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ndf.testing import related

FILES = {
    "lib/foo.py": "def f():\n    return 1\n",
    "lib/orphan.py": "X = 1\n",
    "tests/test_foo.py": "from lib import foo\n",
    "tests/test_bar.py": "import os\n",
    "tests/bar_test.py": "def broken(:\n",
    "web/button.ts": "export const b = 1\n",
    "web/button.test.ts": "import { b } from './button'\n",
}


def _work(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _picked(work: Path, changed: list[str]) -> related.PickedTests:
    return related.picked_in(work, changed, sorted(FILES))


def test_picked_in_selects_importing_and_name_matched_tests(tmp_path):
    work = _work(tmp_path, FILES)
    got = _picked(work, ["web/button.ts", "lib/foo.py"])
    assert got.files == ("tests/test_foo.py", "web/button.test.ts")
    assert got.unmapped == ()


def test_picked_in_returns_the_same_order_for_the_same_change(tmp_path):
    work = _work(tmp_path, FILES)
    first = _picked(work, ["lib/foo.py", "web/button.ts", "lib/orphan.py"])
    second = _picked(work, ["lib/orphan.py", "web/button.ts", "lib/foo.py"])
    assert first == second
    assert first.unmapped == ("lib/orphan.py",)


def test_picked_in_selects_a_changed_test_file_itself(tmp_path):
    work = _work(tmp_path, FILES)
    assert _picked(work, ["tests/test_bar.py"]).files == ("tests/test_bar.py",)


def test_picked_in_reports_an_unparsable_test_and_still_matches_it_by_name(tmp_path):
    work = _work(tmp_path, FILES)
    got = _picked(work, ["lib/bar.py"])
    assert got.files == ("tests/bar_test.py", "tests/test_bar.py")
    assert got.unreadable == ("tests/bar_test.py",)


def test_picked_in_reports_an_undecodable_test(tmp_path):
    work = _work(tmp_path, FILES)
    (work / "tests" / "test_foo.py").write_bytes(b"\xff\xfe")
    got = _picked(work, ["lib/foo.py"])
    assert got.files == ("tests/test_foo.py",)
    assert got.unreadable == ("tests/bar_test.py", "tests/test_foo.py")


def test_picked_in_reads_only_the_tracked_test_files(tmp_path):
    work = _work(tmp_path, {**FILES, "tests/test_untracked.py": "from lib import foo\n"})
    assert _picked(work, ["lib/foo.py"]).files == ("tests/test_foo.py",)


SUPPORT = {
    "conftest.py": "collect_ignore_glob = ['plugins/*']\n",
    "pkg/field/__init__.py": "X = 1\n",
    "tests/conftest.py": "import postgres_server\n",
    "tests/__init__.py": "",
    "tests/sub/conftest.py": "import os\n",
    "tests/sub/__init__.py": "",
    "tests/foo.py": "import os\n",
    "lib/foo.py": "X = 1\n",
}


def test_picked_in_does_not_pick_support_files_by_the_same_stem(tmp_path):
    # #5044: 根の conftest.py や任意の __init__.py を変えても、tests の下の準備ファイルを語幹の一致で選ばない
    work = _work(tmp_path, SUPPORT)
    got = related.picked_in(work, ["conftest.py", "pkg/field/__init__.py"], sorted(SUPPORT))
    assert got.files == ()
    assert got.unmapped == ("conftest.py", "pkg/field/__init__.py")


def test_picked_in_still_matches_a_test_in_a_test_dir_by_the_same_stem(tmp_path):
    # Python 以外は、テストの置く場所の同じ語幹のファイルをテストとして選ぶ（#5044）
    files = {"web/foo.ts": "export const f = 1\n", "tests/foo.ts": "import { f } from '../web/foo'\n"}
    work = _work(tmp_path, files)
    assert related.picked_in(work, ["web/foo.ts"], sorted(files)).files == ("tests/foo.ts",)


HELPERS = {
    "lib/foo.py": "X = 1\n",
    "tests/foo.py": "from lib import foo\n",
    "tests/core/_durable_run.py": "import sys\nfrom lib import foo\nsys.argv[1]\n",
    "tests/core/test_durable.py": "from tests.core import _durable_run\n",
    "tests/conftest.py": "from lib import foo\n",
    "tests/test_foo.py": "from lib import foo\n",
    "tests/foo_test.py": "import os\n",
}


def test_picked_in_picks_only_python_files_pytest_collects(tmp_path):
    # #5081: pytest の収集の規則（表 test-files の Python の名前の行）に当たらない補助のファイルと conftest.py は選ばない
    work = _work(tmp_path, HELPERS)
    got = related.picked_in(work, ["lib/foo.py"], sorted(HELPERS))
    assert got.files == ("tests/foo_test.py", "tests/test_foo.py")


def test_picked_in_picks_the_tests_that_import_a_changed_helper(tmp_path):
    # #5081: 変えた補助のファイルそのものではなく、それを import するテストを選ぶ
    work = _work(tmp_path, HELPERS)
    got = related.picked_in(work, ["tests/core/_durable_run.py", "tests/conftest.py"], sorted(HELPERS))
    assert got.files == ("tests/core/test_durable.py",)
    assert got.unmapped == ("tests/conftest.py",)


RELATIVE = {
    "conftest.py": "collect_ignore_glob = ['plugins/*']\n",
    "util.py": "X = 1\n",
    "plugins/ndf/tests/domains/conftest.py": "class FakePort: ...\n",
    "plugins/ndf/tests/domains/test_report.py": "from .conftest import FakePort\n",
    "lib/pkg/util.py": "X = 1\n",
    "lib/pkg/sub/test_deep.py": "from ..util import X\n",
}


def test_picked_in_resolves_relative_imports_against_the_test_package(tmp_path):
    # #5044: `from .conftest import X` は同じパッケージの conftest.py を指し、根の conftest.py の変更では選ばない
    work = _work(tmp_path, RELATIVE)
    tracked = sorted(RELATIVE)
    assert related.picked_in(work, ["conftest.py"], tracked).files == ()
    assert related.picked_in(work, ["util.py"], tracked).files == ()
    assert related.picked_in(work, ["lib/pkg/util.py"], tracked).files == ("lib/pkg/sub/test_deep.py",)


def test_imports_of_resolves_relative_imports_with_a_path():
    got = related.imports_of("from .conftest import F\nfrom .. import up\nimport os\n", path="a/tests/x/test_y.py")
    assert got == frozenset({"a.tests.x.conftest", "a.tests.x.conftest.F", "a.tests.up", "os"})


DOCS = {
    "scripts/parity/README.md": "# parity\n",
    "pkg/tests/samples/README.md": "# samples\n",
    "tests/smoke/README.md": "# smoke\n",
    "tests/fixtures/foo.json": "{}\n",
    "lib/foo.json": "{}\n",
}


def test_picked_in_does_not_pick_non_code_files_in_a_test_dir_by_the_same_stem(tmp_path):
    # #5044（PR 5051）: README.md を変えても、テストの置く場所の README.md や同じ語幹のデータを選ばない
    work = _work(tmp_path, DOCS)
    got = related.picked_in(work, ["scripts/parity/README.md", "lib/foo.json"], sorted(DOCS))
    assert got.files == ()
    assert got.unmapped == ("lib/foo.json", "scripts/parity/README.md")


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
