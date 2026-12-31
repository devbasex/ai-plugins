"""HTML コメントを除いた行の読み出し（`issue_sections.uncommented`）の現状固定テスト（#7436）。期待値の根拠は今の出力。"""

from __future__ import annotations

import pytest

from ndf.core import issue_sections


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["a", "", "b"], [("a", False), ("", False), ("b", False)]),
        # 囲みの開閉の行はコードにせず、リストに属する字下げだけを除く
        (
            ["- a", "  ```sh", "  run", "", "    deep", "  ```", "  <!-- c -->", "  b"],
            [("- a", False), ("  ```sh", False), ("run", True), ("", True), ("  deep", True), ("  ```", False), ("  b", False)],
        ),
        (["a", "", "    code", "", "    more"], [("a", False), ("", False), ("code", True), ("", True), ("more", True)]),
        # 中身の無い囲みと、閉じていない囲み
        (["```", "```"], [("```", False), ("```", False)]),
        (["```", "open", ""], [("```", False), ("open", True), ("", True)]),
        # 行をまたぐコメントは中の空行も返さず、除いた後の行でコードの範囲を決める
        (["a", "<!-- x", "", "y -->", "b"], [("a", False), ("b", False)]),
        (["p <!-- a --> q", "", "<!-- z -->", "    c"], [("p  q", False), ("", False), ("c", True)]),
        # コード表記の中の `<!--` はコメントを開かず、同じ行の本物のコメントだけを除く
        (["p `<!--` q <!-- a -->", "b"], [("p `<!--` q ", False), ("b", False)]),
        # 行をまたぐタグの属性値の中の `<!--` は、段落の中でも HTML のブロックでもコメントを開かない
        (['p <a t="', 'y <!-- x"> q', "b"], [('p <a t="', False), ('y <!-- x"> q', False), ("b", False)]),
        (['<div t="', '<!-- x">', "b"], [('<div t="', False), ('<!-- x">', False), ("b", False)]),
    ],
)
def test_comments_are_removed_and_code_lines_are_marked(lines: list[str], expected: list[tuple[str, bool]]) -> None:
    assert issue_sections.uncommented(lines) == expected
