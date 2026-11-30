"""関連するテストの選び方（`ndf.testing.related`。#4850 の決定 5・受け入れ条件 15）。

cross-refactoring の項目の範囲テスト（#3049）と cross-review のラウンドテストが、同じ差分から同じテストのファイルを選ぶ。
"""

from __future__ import annotations

from pathlib import Path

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
