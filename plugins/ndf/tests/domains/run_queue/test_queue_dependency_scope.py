"""人が Dependabot の設定で外した更新の見分け（`dependency_scope`）。依存を書いたディレクトリと、設定の行のディレクトリの組み合わせ。

現状固定（#7844）: `is_left_out` を簡単にする前の振る舞いを残す。"""

from __future__ import annotations

import pytest
from ndf.domains.queue.dependency_look import Found
from ndf.domains.queue.dependency_scope import Allowed, Rule, is_left_out


def _found(*files: str) -> Found:
    return Found("npm/leaf", "npm", "leaf", files, "1.0.0", "2.0.0", None, None)


def _rule(*folders: str, kind: str = "npm", name: str = "leaf") -> Rule:
    return Rule(kind, folders, name, (), ())


@pytest.mark.parametrize(
    ("rule", "files", "is_left"),
    [
        (_rule("/a"), ("a/package.json",), True),
        (_rule("/a"), ("b/package.json",), False),
        (_rule("/a"), ("b/package.json", "a/package.json"), True),  # どれか 1 つのディレクトリで外していれば外す
        (_rule("/b", "/*"), ("a/package.json",), True),
        (_rule("/a", kind="python"), ("a/package.json",), False),
        (_rule("/a", name="other"), ("a/package.json",), False),
        (_rule("/"), (), True),  # 依存のファイルを読めなければ、根に書いたとみなす
        (_rule("/a"), (), False),
    ],
)
def test_ignore_は種類と名前とディレクトリのすべてに当たる依存だけを外す(rule: Rule, files: tuple[str, ...], is_left: bool) -> None:
    assert is_left_out([rule], [], _found(*files)) is is_left


@pytest.mark.parametrize(
    ("rows", "files", "is_left"),
    [
        ([], ("a/package.json",), False),
        ([("/a", "other")], ("a/package.json",), True),
        ([("/a", "other")], ("b/package.json",), False),  # 当たる行の無いディレクトリは、対象を絞っていない
        ([("/a", "other")], ("b/package.json", "a/package.json"), True),
        ([("/a", "other"), ("/a", "leaf")], ("a/package.json",), False),
        ([("/a", "other"), ("/b", "leaf")], ("a/package.json", "b/package.json"), True),
    ],
)
def test_allow_はディレクトリごとに_当たる行のどれかが挙げた依存だけを残す(
    rows: list[tuple[str, str]], files: tuple[str, ...], is_left: bool
) -> None:
    allowed = [Allowed("npm", (folder,), ((_rule(folder, name=name), None),)) for folder, name in rows]
    assert is_left_out([], allowed, _found(*files)) is is_left
