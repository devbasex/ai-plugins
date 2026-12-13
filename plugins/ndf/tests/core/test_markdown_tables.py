"""製品が書く Markdown の表の書式（#4330）。tabulate の包み（`ndf.core.mdtable`）へ置き換えても、列の幅をそろえない・
`|` を逃がす・区切りの行の書き方が変わらないことを、呼び出し元ごとの出力の字面で固定する。"""

from __future__ import annotations

from ndf.checks import spec_render
from ndf.core import mdtable
from ndf.core.plan import inputs_decide as inputs
from ndf.core.plan import units_files
from ndf.domains.loop import acceptance_decide
from ndf.domains.records import glossary_decide as gd


def test_spec_render_table_escapes_pipes_and_fills_empty_cells() -> None:
    got = spec_render.md_table(["名前", "説明"], [["a|b", ""], ["長い名前", "1 行目\n2 行目"]])
    assert got == "| 名前 | 説明 |\n| --- | --- |\n| a\\|b | — |\n| 長い名前 | 1 行目 2 行目 |\n"


def test_glossary_context_file_keeps_the_unpadded_rows() -> None:
    g = {
        "contexts": [{"id": "flow", "name": "工程"}],
        "terms": [
            {"context": "flow", "term": "語", "code": "word", "meaning": "a|b", "source": "x.md"},
            {"context": "flow", "term": "とても長い語", "meaning": "意味"},
        ],
    }
    got = gd.render_files(g, gd.Layout("glossary.json", "docs/words.md", "docs/words", 50))["docs/words/flow.md"]
    assert got.splitlines()[-4:] == [
        "| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |",
        "| --- | --- | --- | --- | --- | --- |",
        "| 語 | `word` | a\\|b | — | — | `x.md` |",
        "| とても長い語 | — | 意味 | — | — | — |",
    ]


def test_glossary_context_without_terms_keeps_the_header() -> None:
    g = {"contexts": [{"id": "empty", "name": "空"}], "terms": []}
    got = gd.render_files(g, gd.Layout("glossary.json", "docs/words.md", "docs/words", 50))["docs/words/empty.md"]
    assert got.endswith("| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |\n| --- | --- | --- | --- | --- | --- |\n")


def test_acceptance_table_uses_left_rules_and_reads_back() -> None:
    rows = (inputs.TableRow("マージ前", "a|b\nc", "h1", 1), inputs.TableRow("リリース後", "", "h22", 12))
    table = inputs.RunTable("r1", "docs/req.md", rows)
    got = acceptance_decide.table_text(table)
    assert got.splitlines()[2:] == [
        "| " + " | ".join(inputs.RUN_HEAD) + " |",
        "| " + " | ".join(":---" for _ in inputs.RUN_HEAD) + " |",
        "| 1 | マージ前 | a\\|b<br>c | h1 |",
        "| 12 | リリース後 | — | h22 |",
    ]
    back = inputs.read_tables(f"{inputs.CHECKS_HEADING}\n\n{got}\n")[("r1", "docs/req.md")]
    assert back.rows == rows


def test_units_table_escapes_every_cell() -> None:
    assert units_files._markdown_table(["a", "b|c"], [["x", "1\n2"], ["長い値", ""]]) == [
        "| a | b\\|c |",
        "| --- | --- |",
        "| x | 1<br>2 |",
        "| 長い値 |  |",
    ]


def test_mdtable_writes_rows_without_padding() -> None:
    assert mdtable.table(["a", "長い見出し"], [["長い値", "1"], ["0", ""]]) == [
        "| a | 長い見出し |",
        "| --- | --- |",
        "| 長い値 | 1 |",
        "| 0 |  |",
    ]


def test_mdtable_keeps_the_rule_and_the_header_without_rows() -> None:
    assert mdtable.table(["a", "b"], [], ":---") == ["| a | b |", "| :--- | :--- |"]


def test_mdtable_does_not_parse_numbers() -> None:
    assert mdtable.table(["n"], [["1.50"], ["007"]]) == ["| n |", "| --- |", "| 1.50 |", "| 007 |"]
