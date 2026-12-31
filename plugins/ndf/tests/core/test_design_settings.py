"""設計書の章「移す先の設定」を、書く設定の値にする（#7711）。"""

from __future__ import annotations

import json
from typing import Any

import pytest
from ndf.contracts import load_json
from ndf.core import design_settings

SECTION: dict[str, Any] = load_json("data/branch-strategy-presets.json")["kinds"]["web-develop"]["section"]
HEAD = "## 移す先の設定\n\n| リポジトリ | キー | 項目 | 値 |\n| --- | --- | --- | --- |\n"
PHASE = '| `example/tool` | `project.phase` | — | `"early"` |\n'
KIND = '| `example/tool` | `project.branch_strategy` | `/kind` | `"docs"` |\n'


def _rows(value: Any, at: str = "") -> str:
    if isinstance(value, dict) and value:
        return "".join(_rows(v, f"{at}/{k}") for k, v in value.items())
    return f"| `example/tool` | `project.branch_strategy` | `{at}` | `{json.dumps(value)}` |\n"


def _read(text: str) -> Any:
    return design_settings.read_settings({"issues/1/design.md": text}, "example/source")


def test_every_item_of_the_table_is_put_back_together() -> None:
    assert _read(HEAD + PHASE + _rows(SECTION)) == {
        "path": "issues/1/design.md",
        "rows": [
            {"repository": "example/tool", "key": "project.phase", "value": "early"},
            {"repository": "example/tool", "key": "project.branch_strategy", "value": SECTION},
        ],
    }


def test_an_escaped_bar_is_part_of_the_value() -> None:
    section = {**SECTION, "channels": [{"name": "stable", "ref": "a|b"}]}
    assert _read(HEAD + _rows(section).replace("a|b", "a\\|b"))["rows"][0]["value"] == section


@pytest.mark.parametrize("text", ["# 設計\n", f"```markdown\n{HEAD}{PHASE}```\n", f"### 設計書の章「移す先の設定」\n\n{PHASE}"])
def test_a_design_without_the_chapter_or_with_only_a_sample_has_no_settings(text: str) -> None:
    assert _read(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "## 移す先の設定\n\n無し\n",
        HEAD,
        HEAD + PHASE + PHASE,
        HEAD + PHASE + "\n" + HEAD + PHASE,
        HEAD + PHASE + PHASE.replace("example/tool", "Example/Tool"),
        HEAD + PHASE.replace("example/tool", "tool"),
        HEAD + PHASE.replace("example/tool", "Example/source"),
        HEAD + PHASE.replace("project.phase", "issues.primary"),
        HEAD + PHASE.replace("—", "/phase"),
        HEAD + PHASE.replace('"early"', "early"),
        HEAD + PHASE.replace('"early"', '"later"'),
        HEAD + PHASE.replace(" |\n", " | 余り |\n"),
        HEAD + PHASE + PHASE.lstrip("| "),
        HEAD + PHASE + KIND,
        HEAD + _rows(SECTION) + KIND.replace("/kind", "/merge").replace('"docs"', "{}"),
        HEAD + _rows(SECTION) + KIND.replace("/kind", "/merge/actor/name"),
        HEAD + KIND.replace('"docs"', '{"a": 1}'),
    ],
)
def test_one_wrong_row_makes_the_whole_table_unusable(text: str) -> None:
    with pytest.raises(design_settings.Unusable):
        _read(text)


def test_the_chapter_in_two_designs_is_unusable() -> None:
    with pytest.raises(design_settings.Unusable):
        design_settings.read_settings({"issues/1/design.md": HEAD + PHASE, "issues/1/design-detail.md": HEAD + PHASE}, "example/source")


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (HEAD, "列が リポジトリ・キー・項目・値 の表と、その行が無い"),
        ("## 移す先の設定\n\n無し\n", "列が リポジトリ・キー・項目・値 の表と、その行が無い"),
        (HEAD.replace("| --- | --- |", "| 1 | 2 |") + PHASE, "列が リポジトリ・キー・項目・値 の表と、その行が無い"),
        (HEAD + PHASE + PHASE.lstrip("| "), "表の行の始めに縦棒が無い"),
        (HEAD + "続き\n", "表の行の始めに縦棒が無い"),  # 行が足りないことより先に、縦棒の無い行を伝える
        (HEAD + PHASE + PHASE, "6 行目: 同じ位置の行が重なる"),
        (HEAD + PHASE + PHASE + PHASE.replace("example/tool", "tool"), "6 行目: 同じ位置の行が重なる"),  # 先の行の誤りを伝える
    ],
)
def test_the_reason_names_the_first_wrong_place_of_the_table(text: str, why: str) -> None:
    # 現状固定（#7811）: 構造を直す前の出力をそのまま期待値にした
    with pytest.raises(design_settings.Unusable) as found:
        _read(text)
    assert str(found.value) == why
