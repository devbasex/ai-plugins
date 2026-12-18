"""棚卸しの手順書が plan に書けと決めるキーを、`ndf issues apply` がすべて受けることを確かめる。"""

from __future__ import annotations

import re
from pathlib import Path

from ndf.domains.backlog import cli

SKILL_DIR = Path(__file__).resolve().parents[3] / "skills" / "backlog-refinement"
# 「plan の `キー`」と、1 文の中の「plan に（は）… を書く」の間に括った `キー` / `"キー": 値`
_OF_PLAN = re.compile(r"plan ?の ?`(\w+)`")
_WRITE_IN_PLAN = re.compile(r"plan ?には?([^。]*?)を書く")
_KEY = re.compile(r'`"?(\w+)"?(?::[^`]*)?`')


def plan_keys_in(text: str) -> set[str]:
    """手順書の文から、plan の一番上のキーとして書けと決める名前を読む（段落をまたがない）。"""
    keys: set[str] = set()
    for para in re.split(r"\n\s*\n", text):
        keys |= set(_OF_PLAN.findall(para))
        for span in _WRITE_IN_PLAN.findall(para):
            keys |= set(_KEY.findall(span))
    return keys


def _doc_keys() -> dict[str, set[str]]:
    return {str(p.relative_to(SKILL_DIR)): plan_keys_in(p.read_text(encoding="utf-8")) for p in sorted(SKILL_DIR.rglob("*.md"))}


def test_reader_finds_keys_the_procedure_asks_for():
    text = '2 回目の plan には `"depth": "overhaul"` と `reparent` を書く。\n\nplan の `rank` に digest を書く。'
    assert plan_keys_in(text) == {"depth", "reparent", "rank"}


def test_apply_accepts_every_plan_key_the_procedure_asks_for():
    found = _doc_keys()
    assert set().union(*found.values()) >= {"repo", "rank", "create", "reparent"}  # 読み方が壊れて空にならない
    unknown = {doc: sorted(keys - cli.PLAN_KEYS) for doc, keys in found.items() if keys - cli.PLAN_KEYS}
    assert unknown == {}
