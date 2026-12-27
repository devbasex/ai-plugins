"""スプリント PR の「通した工程」の実行の行（`ndf.core.run_trailer_decide`）のテスト（#4735 の Task 13）。

書く側（`run_lines`）と読む側（`parse_trailer`）が同じ形を使うことを、往復で確かめる。
"""

from __future__ import annotations

from ndf.core import run_trailer_decide as rt

RUN = "5d1c9e0a44b7"


def _body(lines: str, after: str = "- 要求 — 2026-11-29 10:00") -> str:
    return f"本文\n\n{rt.HEADING}\n\n{lines}\n\n{after}\n<!-- ndf:section-end -->\n"


def test_a_body_without_the_lines_is_none() -> None:
    assert rt.parse_trailer("本文だけ\n") is None
    assert rt.parse_trailer(_body("- 設計 — 2026-11-29 10:00")) is None


def test_a_broken_value_is_none() -> None:
    assert rt.parse_trailer(_body(f"対象の Issue: 七\n実行: {RUN}\nモード: standard")) is None
    assert rt.parse_trailer(_body(f"対象の Issue: #7\n確認の表: issues/x.md\n実行: {RUN}\nモード: standard")) is None
    assert rt.parse_trailer(_body("対象の Issue: #7\nモード: standard")) is None


def test_the_lines_are_read_into_one_trailer() -> None:
    """現状固定（#7436）。対象の Issue は空白区切りで複数、確認の表は 0 行以上を読む。"""
    head = f"対象の Issue: #7 #12\n実行: {RUN}\nモード: standard"
    assert rt.parse_trailer(_body(head)) == rt.Trailer((7, 12), (), RUN, "standard")
    tables = "確認の表: #7 issues/7/a.md\n確認の表: #12 issues/12/b.md"
    assert rt.parse_trailer(_body(f"{head}\n{tables}")) == rt.Trailer(
        (7, 12), ((7, "issues/7/a.md"), (12, "issues/12/b.md")), RUN, "standard"
    )


def test_an_empty_issue_or_run_or_one_broken_value_among_several_is_none() -> None:
    """現状固定（#7436）。"""
    assert rt.parse_trailer(_body(f"対象の Issue:\n実行: {RUN}\nモード: standard")) is None
    assert rt.parse_trailer(_body("対象の Issue: #7\n実行:\nモード: standard")) is None
    assert rt.parse_trailer(_body(f"対象の Issue: #7 八\n実行: {RUN}\nモード: standard")) is None
