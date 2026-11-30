"""変更点の部品（`notes_decide`）。PR の本文から単位ごとのブロックを組む側と、読み戻して照らす側の関数（#4882）。"""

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


# --- blocks・inner_spans ---


def _block(unit: str = "ndf", version: str = "11.0.60", *pulls: int, item: str = "- 変化（#1）") -> str:
    return nd.render_block(unit, version, pulls or (1,), [item], [])


def test_blocks_reads_paired_markers_with_spans():
    a, b = _block(), _block("playwright-kit", "1.0.1", 2, 3)
    text = f"## 利用者向けの変化\n- 行\n\n### ndf\n{a}\n\n### playwright-kit\n{b}\n末尾\n"
    got = nd.blocks(text)
    assert [(x.unit, x.version, x.pulls) for x in got] == [("ndf", "11.0.60", (1,)), ("playwright-kit", "1.0.1", (2, 3))]
    assert [text[x.start : x.end] for x in got] == [a, b] == [x.text for x in got]
    assert nd.inner_spans(text) == [(x.start, x.end) for x in got]


def test_blocks_none_pulls_and_crlf():
    a = nd.render_block("ndf", "11.0.60", [], [], [])
    text = ("前\n" + a + "\n後").replace("\n", "\r\n")
    (got,) = nd.blocks(text)
    assert got.pulls == () and nd.digest(got.text) == nd.digest(a)


def test_blocks_skip_unpaired_and_interrupted_markers():
    a = _block()
    start_only = a.split("\n")[0]
    end_only = nd.END_MARK
    text = f"{end_only}\n{start_only}\n途中\n{a}\n{start_only}\n後\n"
    (got,) = nd.blocks(text)
    assert got.text == a
    assert nd.blocks(f"{start_only}\n途中\n") == [] and nd.inner_spans(end_only) == []


def test_blocks_ignore_indented_markers():
    quoted = f"  {nd.END_MARK}"
    a = nd.render_block("ndf", "11.0.60", [1], [f"- 引用（#1）\n{quoted}"], [])
    (got,) = nd.blocks(f"{a}\n")
    assert got.text == a


# --- replace_blocks ---


def test_replace_blocks_changes_only_blocks_and_unmatched_line():
    old_a, old_b = _block(item="- 古い（#1）"), _block("playwright-kit", "1.0.1", 2)
    body = (
        f"## 利用者向けの変化\n- ndf: 12 件\n{nd.unmatched_line(())}\n\n### ndf\n{old_a}\n\n"
        f"### playwright-kit\n{old_b}\n\n## 同意を求めること\n無し\n"
    )
    new = nd.build([_unit(_pull(1, f"{CHANGES}\n- 新しい\n"))]).notes
    line = nd.unmatched_line([nd.Replace(20, 10, "文")])
    got = nd.replace_blocks(body, new, line)
    assert got == body.replace(old_a, new[0].block).replace(nd.unmatched_line(()), line)


def test_replace_blocks_keeps_unmatched_like_line_inside_blocks():
    inner = nd.render_block("ndf", "11.0.60", [1], [f"{nd.unmatched_line(())}（#1）"], [])
    body = f"{nd.unmatched_line(())}\n{inner}\n"
    (note,) = nd.build([_unit()]).notes
    got = nd.replace_blocks(body, [note._replace(block=inner)], "- 当たらなかった置き換える箇条: 新")
    assert got == f"- 当たらなかった置き換える箇条: 新\n{inner}\n"


def test_replace_blocks_missing_block_raises():
    (note,) = nd.build([_unit()]).notes
    try:
        nd.replace_blocks(_block("playwright-kit", "1.0.1"), [note], nd.unmatched_line(()))
    except nd.NotesError as e:
        assert "ndf 11.0.60" in str(e)
    else:
        raise AssertionError("NotesError が出ない")


# --- release_body ---


def test_release_body_drops_markers_and_raises_headings():
    a = _pull(1, f"{CHANGES}\n- 変化\n  - 子\n\n{MIGRATION}\n- 操作\n")
    (notes,) = nd.build([_unit(a)]).notes
    assert nd.release_body(notes.block) == "## 利用者向けの変化\n\n- 変化（#1）\n  - 子\n\n## 移行の手順\n\n- 操作（#1）"


def test_release_body_without_migration_and_crlf():
    (notes,) = nd.build([_unit(_pull(1, f"{CHANGES}\n- 変化\n"))]).notes
    assert nd.release_body(notes.block.replace("\n", "\r\n")) == "## 利用者向けの変化\n\n- 変化（#1）"


# --- notes_trailer・notes_of_message・recorded ---

SHA_A, SHA_B = "a" * 64, "b" * 64


def _commit(sha: str, parent: str | None, message: str) -> dict:
    return {"sha": sha, "parents": [{"sha": parent}] if parent else [], "commit": {"message": message}}


def test_notes_trailer_round_trip_and_broken_lines():
    message = "\n".join(
        [
            "Release: 版上げ",
            "",
            nd.notes_trailer("ndf", "11.0.60", SHA_A),
            nd.notes_trailer("playwright-kit", "1.0.1", SHA_B),
            f"{nd.TRAILER}: ndf 11.0.61 {'a' * 63}",
            f"{nd.TRAILER}: ndf {SHA_A}",
            f" {nd.TRAILER}: ndf 11.0.62 {SHA_A}",
        ]
    )
    assert nd.notes_trailer("ndf", "11.0.60", SHA_A) == f"Ndf-Notes: ndf 11.0.60 {SHA_A}"
    assert nd.notes_of_message(message) == {("ndf", "11.0.60"): SHA_A, ("playwright-kit", "1.0.1"): SHA_B}


def test_recorded_reads_newest_commit_with_lines():
    first = f"Release\n\n{nd.notes_trailer('ndf', '11.0.60', SHA_A)}\n{nd.notes_trailer('playwright-kit', '1.0.1', SHA_A)}"
    again = f"Notes: 変更点を組み直す\n\n{nd.notes_trailer('ndf', '11.0.60', SHA_B)}\n{nd.notes_trailer('playwright-kit', '1.0.1', SHA_A)}"
    commits = [_commit("c1", "base", first), _commit("c2", "c1", again), _commit("c3", "c2", "Fix: 直し")]
    assert nd.recorded(commits, "c3") == {("ndf", "11.0.60"): SHA_B, ("playwright-kit", "1.0.1"): SHA_A}
    assert nd.recorded(commits, "c1") == {("ndf", "11.0.60"): SHA_A, ("playwright-kit", "1.0.1"): SHA_A}
    assert nd.recorded([_commit("c1", None, "Fix: 直し")], "c1") is None


# --- mismatched ---


def test_mismatched():
    (notes,) = nd.build([_unit(_pull(1, f"{CHANGES}\n- 変化\n"))]).notes
    body = f"前\n{notes.block}\n後\n"
    assert nd.mismatched(body, {("ndf", "11.0.60"): notes.sha256}) == []
    loose = body.replace("\n", "  \r\n")
    assert nd.mismatched(loose, {("ndf", "11.0.60"): notes.sha256}) == []
    one_char = body.replace("変化", "変更")
    recorded = {("ndf", "11.0.60"): notes.sha256, ("playwright-kit", "1.0.1"): SHA_A}
    assert nd.mismatched(one_char, recorded) == ["ndf 11.0.60", "playwright-kit 1.0.1"]
