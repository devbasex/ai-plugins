"""スプリント PR の「通した工程」の実行の行（`ndf.core.run_trailer_decide`）のテスト（#4735 の Task 13）。

書く側（`run_lines`）と読む側（`parse_trailer`）が同じ形を使うことを、往復で確かめる。
"""

from __future__ import annotations

from ndf.core import run_trailer_decide as rt
from ndf.core import tracker

RUN = "5d1c9e0a44b7"
TABLES = ((7, "issues/7/requirements.md"), (9, "issues/9/requirements.md"))


def _body(lines: str, after: str = "- 要求 — 2026-11-29 10:00") -> str:
    return f"本文\n\n{rt.HEADING}\n\n{lines}\n\n{after}\n<!-- ndf:section-end -->\n"


def test_two_requirements_write_two_table_lines_and_read_back_the_same_values() -> None:
    lines = rt.run_lines([7, 9], TABLES, RUN, "standard")
    assert lines.splitlines() == [
        "対象の Issue: #7 #9",
        "確認の表: #7 issues/7/requirements.md",
        "確認の表: #9 issues/9/requirements.md",
        f"実行: {RUN}",
        "モード: standard",
    ]
    assert rt.parse_trailer(_body(lines)) == rt.Trailer((7, 9), TABLES, RUN, "standard")


def test_one_issue_without_tables_reads_back() -> None:
    lines = rt.run_lines([7], (), RUN, "legacy-refactor")
    assert rt.parse_trailer(_body(lines)) == rt.Trailer((7,), (), RUN, "legacy-refactor")


def test_a_body_without_the_lines_is_none() -> None:
    assert rt.parse_trailer("本文だけ\n") is None
    assert rt.parse_trailer(_body("- 設計 — 2026-11-29 10:00")) is None


def test_lines_outside_the_section_are_not_read() -> None:
    # 本文のほかの場所に同じ語の行があっても、「通した工程」のセクションの行だけを読む
    lines = rt.run_lines([7], (), RUN, "standard")
    body = f"対象の Issue: #1\n実行: 000000000000\nモード: fix\n\n{rt.HEADING}\n\n{lines}\n<!-- ndf:section-end -->\n"
    assert rt.parse_trailer(body) == rt.Trailer((7,), (), RUN, "standard")


def test_a_broken_value_is_none() -> None:
    assert rt.parse_trailer(_body(f"対象の Issue: 七\n実行: {RUN}\nモード: standard")) is None
    assert rt.parse_trailer(_body(f"対象の Issue: #7\n確認の表: issues/x.md\n実行: {RUN}\nモード: standard")) is None
    assert rt.parse_trailer(_body("対象の Issue: #7\nモード: standard")) is None


def test_redmine_lines_use_the_ticket_ref_and_read_back_with_the_same_prefix() -> None:
    # #5418 の受け入れ条件 21: 「対象の Issue」と「確認の表」の番号を `redmine#<番号>` で書き、同じ形で読む
    lines = rt.run_lines([7, 9], TABLES, RUN, "standard", prefix="redmine")
    assert lines.splitlines()[:2] == ["対象の Issue: redmine#7 redmine#9", "確認の表: redmine#7 issues/7/requirements.md"]
    assert rt.parse_trailer(_body(lines), prefix="redmine") == rt.Trailer((7, 9), TABLES, RUN, "standard")


def test_redmine_lines_carry_no_bare_number() -> None:
    assert not tracker.bare_refs(rt.run_lines([7, 9], TABLES, RUN, "standard", prefix="redmine"), [7, 9])


def test_bare_lines_are_not_read_as_redmine_and_redmine_lines_not_as_bare() -> None:
    assert rt.parse_trailer(_body(rt.run_lines([7], (), RUN, "standard")), prefix="redmine") is None
    assert rt.parse_trailer(_body(rt.run_lines([7], (), RUN, "standard", prefix="redmine"))) is None
