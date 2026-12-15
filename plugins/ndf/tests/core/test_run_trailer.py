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
