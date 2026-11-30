"""変更点の部品（`notes_decide`）のうち、PR の本文から単位ごとのブロックを組む側の関数（#4882）。"""

from __future__ import annotations

import hashlib

from ndf.contracts import facts, limits
from ndf.domains.release import approval_decide
from ndf.domains.release import notes_decide as nd


def _pull(number: int, body: str, title: str = "") -> nd.PullBody:
    return nd.PullBody(number=number, title=title or f"題名 {number}", body=body)


def _unit(*pulls: nd.PullBody, unit: str = "ndf", version: str = "11.0.60") -> nd.UnitInput:
    return nd.UnitInput(unit=unit, version=version, pulls=tuple(pulls))


CHANGES = facts.value("pr-body", "changes", "text")
MIGRATION = facts.value("pr-body", "migration", "text")
REPLACES = facts.value("pr-body", "replaces", "text")


# --- sections ---


def test_sections_reads_three_sections():
    body = (
        f"## 概要\n本文\n\n{CHANGES}\n- 変化 A\n  - 子\n- 変化 B\n\n{MIGRATION}\n- 操作 1\n\n"
        f"{REPLACES}\n- #10: 前の説明（#10）\n\n## 同意を求めること\n無し\n"
    )
    got = nd.sections(body)
    assert got.changes == ("- 変化 A\n  - 子", "- 変化 B")
    assert got.changes_present is True
    assert got.migration == ("- 操作 1",)
    assert got.replaces == (nd.Replace(source=0, target=10, text="前の説明（#10）"),)


def test_sections_missing_and_none_are_empty():
    for body in ("## 概要\n本文\n", f"{CHANGES}\n無し\n\n{MIGRATION}\n- なし\n"):
        got = nd.sections(body)
        assert got.changes == () and got.changes_present is False
        assert got.migration == ()


def test_sections_code_block_lines_are_not_headings_or_items():
    body = f"{CHANGES}\n- 変化\n```\n## 見出しではない\n- 箇条ではない\n```\n後ろの地の文\n\n{MIGRATION}\n- 操作\n"
    got = nd.sections(body)
    assert got.changes == ("- 変化\n  ```\n  ## 見出しではない\n  - 箇条ではない\n  ```\n  後ろの地の文",)
    assert got.migration == ("- 操作",)


def test_sections_stop_at_line_marker_and_trailers_and_skip_closing_lines():
    body = (
        f"{CHANGES}\n- 変化\nCloses #12\n- Fixes owner/repo#3\n\nモード: light\n- 入らない\n"
        f"\n{MIGRATION}\n- 操作\n\n<!-- I want to review in Japanese. -->\n- 入らない\n\n🤖 Generated with x\n"
    )
    got = nd.sections(body)
    assert got.changes == ("- 変化",)
    assert got.migration == ("- 操作",)


def test_sections_defuse_closing_keywords_inside_sentences_but_not_in_code():
    body = f"{CHANGES}\n- 変化で Fixes #12 を直す\n  - 子は closes owner/repo#3 と fix Fixes #4\n```\nFixes #5\n```\n"
    got = nd.sections(body)
    assert got.changes == ("- 変化で #12 を直す\n  - 子は owner/repo#3 と #4\n  ```\n  Fixes #5\n  ```",)


def test_sections_prose_before_first_item_is_first_item():
    got = nd.sections(f"{CHANGES}\n地の文だけ\n続き\n- 変化\n")
    assert got.changes == ("地の文だけ\n続き", "- 変化")


# --- has_notes ---


def test_has_notes():
    assert nd.has_notes(f"{CHANGES}\n- 変化\n") is True
    assert nd.has_notes(f"{CHANGES}\n無し\n\n{MIGRATION}\n- 操作\n") is True
    assert nd.has_notes(f"{CHANGES}\n無し\n\n{MIGRATION}\nなし\n") is False
    assert nd.has_notes("## 概要\n本文\n") is False


# --- build・render_block ---


def test_build_keeps_numbers_order_and_nesting():
    a = _pull(4820, f"{CHANGES}\n- 再起動で…\n  - 実行中の計画へ…\n    - 孫\n\n{MIGRATION}\n- 前のバージョンで…\n")
    b = _pull(4899, f"{CHANGES}\n- 並列の…\n")
    got = nd.build([_unit(a, b)])
    assert got.unmatched == ()
    (notes,) = got.notes
    assert notes.unit == "ndf" and notes.version == "11.0.60" and notes.pulls == (4820, 4899)
    assert notes.block == (
        "<!-- ndf:release-notes ndf 11.0.60 #4820 #4899 -->\n"
        "#### 利用者向けの変化\n\n"
        "- 再起動で…（#4820）\n  - 実行中の計画へ…\n    - 孫\n"
        "- 並列の…（#4899）\n\n"
        "#### 移行の手順\n\n"
        "- 前のバージョンで…（#4820）\n"
        "<!-- ndf:release-notes-end -->"
    )
    assert notes.sha256 == nd.digest(notes.block)


def test_build_without_migration_has_no_heading_and_none_pull_is_title_line():
    a = _pull(1, "## 概要\n本文\n", title="セクションの無い PR")
    b = _pull(2, f"{CHANGES}\n無し\n", title="無しの PR")
    (notes,) = nd.build([_unit(a, b)]).notes
    assert "#### 移行の手順" not in notes.block
    assert "- セクションの無い PR（#1）\n- 無しの PR（#2）" in notes.block


def test_build_title_line_defuses_closing_keywords():
    a = _pull(7, "## 概要\n本文\n", title="Fix: 落ちる不具合を直す Resolves #30")
    (notes,) = nd.build([_unit(a)]).notes
    assert "- Fix: 落ちる不具合を直す #30（#7）\n" in notes.block


def test_build_prose_goes_under_title_item():
    a = _pull(5, f"{CHANGES}\n地の文\n- 変化\n", title="題")
    (notes,) = nd.build([_unit(a)]).notes
    assert "- 題（#5）\n  地の文\n- 変化（#5）\n" in notes.block


def test_build_no_pulls_marker_is_none():
    (notes,) = nd.build([_unit()]).notes
    assert notes.block.startswith("<!-- ndf:release-notes ndf 11.0.60 none -->\n")


def test_build_replace_removes_whole_item_but_keeps_migration():
    early = _pull(10, f"{CHANGES}\n- 前の説明\n  - 子\n- 残る説明\n\n{MIGRATION}\n- 前の操作\n")
    late = _pull(20, f"{CHANGES}\n- 新しい説明\n\n{REPLACES}\n- #10:  前の説明（#10）\n")
    got = nd.build([_unit(early, late)])
    assert got.unmatched == ()
    block = got.notes[0].block
    assert "前の説明" not in block and "  - 子" not in block
    assert "- 残る説明（#10）" in block and "- 新しい説明（#20）" in block
    assert "- 前の操作（#10）" in block


def test_build_replace_regardless_of_number_order():
    early = _pull(10, f"{CHANGES}\n- 新しい説明\n\n{REPLACES}\n- #20: 後の説明\n")
    late = _pull(20, f"{CHANGES}\n- 後の説明\n- 残る\n")
    got = nd.build([_unit(early, late)])
    assert "後の説明" not in got.notes[0].block and "- 残る（#20）" in got.notes[0].block


def test_build_unmatched_replaces_are_not_applied():
    a = _pull(10, f"{CHANGES}\n- 説明\n")
    b = _pull(20, f"{CHANGES}\n- 別\n\n{REPLACES}\n- #10: 一致しない文\n- #30: 別の単位\n")
    c = _pull(30, f"{CHANGES}\n- 他の単位\n")
    got = nd.build([_unit(a, b), _unit(c, unit="playwright-kit", version="1.0.1")])
    assert "- 説明（#10）" in got.notes[0].block
    assert "- 他の単位（#30）" in got.notes[1].block
    assert got.unmatched == (nd.Replace(20, 10, "一致しない文"), nd.Replace(20, 30, "別の単位"))


# --- digest ---


def test_digest_normalizes_newlines_and_trailing_spaces():
    assert nd.digest("a\nb") == hashlib.sha256(b"a\nb").hexdigest()
    assert nd.digest("a  \r\nb\t") == nd.digest("a\nb")
    assert nd.digest("a\nb") != nd.digest("a\nc")


# --- excess・pull_chars ---


def test_excess_counts_presentation_comment_form():
    limit = int(limits.value("github.body-chars", "count"))
    wrap = len(approval_decide.render_request("", "0" * 40, "0" * 64))
    assert nd.excess("x") <= 0
    fits_body = "x" * (limit - 10)
    assert len(fits_body) <= limit and nd.excess(fits_body) == len(fits_body) + wrap - limit > 0


def test_pull_chars_largest_first():
    a = _pull(1, f"{CHANGES}\n- 短い\n")
    b = _pull(2, f"{CHANGES}\n- とても長い説明の箇条\n\n{MIGRATION}\n- 操作\n")
    got = nd.pull_chars([_unit(a, b)])
    assert [n for n, _ in got] == [2, 1]
    assert got[1] == (1, len("- 短い（#1）"))


# --- unmatched_line・placement_lines ---


def test_unmatched_and_placement_lines():
    assert nd.unmatched_line(()) == "- 当たらなかった置き換える箇条: 無し"
    line = nd.unmatched_line([nd.Replace(20, 10, "文")])
    assert line == "- 当たらなかった置き換える箇条: #20 → #10: 文"
    assert nd.placement_lines("ndf", [4801], [], []) == [
        "- どの単位のディレクトリも変えていないので ndf に載せた PR: #4801",
        "- どの単位の変更点にも載らない PR: 無し",
        "- 当たらなかった置き換える箇条: 無し",
    ]
