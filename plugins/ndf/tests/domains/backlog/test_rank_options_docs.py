"""棚卸しの手順書の設定の表が案内する引数を、`ndf issues rank` がすべて受けることを確かめる。"""

from __future__ import annotations

import re
from pathlib import Path

from ndf import contracts

RANKING = Path(__file__).resolve().parents[3] / "skills/backlog-refinement/references/ranking.md"
_OPTION = re.compile(r"`(--[a-z][a-z-]*)")


def options_in_tables(text: str) -> set[str]:
    """文書の表の行に書いた引数の名前。"""
    return {name for line in text.splitlines() if line.startswith("|") for name in _OPTION.findall(line)}


def _rank_options() -> set[str]:
    """`ndf issues rank` が受ける引数（実装から生成する引数のスキーマ）。"""
    schema = contracts.load_json("schemas/io/issues.args.schema.json")
    return next(set(row["properties"]) for row in schema["oneOf"] if row["properties"]["subcommand"].get("const") == "rank")


def test_rank_accepts_every_option_in_the_tables_of_the_procedure():
    found = options_in_tables(RANKING.read_text(encoding="utf-8"))
    assert "--capacity" in found  # 読み方が壊れて空にならない
    assert found - _rank_options() == set()
