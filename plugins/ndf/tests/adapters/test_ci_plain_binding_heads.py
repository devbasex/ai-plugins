"""通常のマージの記録の承認の 6 項目（承認・提示・設定・方式・マージ先・先頭）の書き方と読み戻し方を固定する（I-002 の前の現状）。

`_binding_lines` が書く見出しの並びと、`_binding_of` が読む見出しが一致していることを、書いた本文の行と、1 項目ずつ欠かした本文で確かめる。
"""

from __future__ import annotations

import pytest

from ndf import ci_queue_merged
from ndf.core import merge_approval

_BINDING = ci_queue_merged.PlainBinding(100, 90, "c1", "squash", "main", "a" * 40)
_HEADS = (
    merge_approval.APPROVAL_LINE,
    merge_approval.PRESENTED_LINE,
    merge_approval.CONFIG_LINE,
    merge_approval.METHOD_LINE,
    "承認したマージ先:",
    "承認した先頭:",
)


def test_binding_lines_writes_the_six_heads_in_order() -> None:
    """6 項目を決まった順の「見出し 値」の行で書き、最後に改行を付ける。"""
    expected = "".join(f"{head} {value}\n" for head, value in zip(_HEADS, _BINDING))
    assert ci_queue_merged._binding_lines(_BINDING) == expected
    assert ci_queue_merged.render_send(_BINDING).endswith(expected)


@pytest.mark.parametrize(
    "body",
    [
        ci_queue_merged.render_send(_BINDING),
        ci_queue_merged.render_check(_BINDING, "b" * 40, ci_queue_merged.PlainFound({}, [], ()), 1),
        ci_queue_merged.render_held(_BINDING, "b" * 40, None),
    ],
    ids=["send", "check", "held"],
)
def test_binding_of_reads_back_what_each_render_wrote(body: str) -> None:
    assert ci_queue_merged._binding_of(ci_queue_merged._fields(body)) == _BINDING


@pytest.mark.parametrize("missing", _HEADS)
def test_binding_of_rejects_a_body_without_any_one_head(missing: str) -> None:
    fields = ci_queue_merged._fields(ci_queue_merged._binding_lines(_BINDING))
    del fields[missing]
    assert ci_queue_merged._binding_of(fields) is None


@pytest.mark.parametrize("emptied", _HEADS)
def test_binding_of_rejects_an_empty_value(emptied: str) -> None:
    fields = ci_queue_merged._fields(ci_queue_merged._binding_lines(_BINDING))
    fields[emptied] = ""
    assert ci_queue_merged._binding_of(fields) is None


@pytest.mark.parametrize("numeric", _HEADS[:2])
def test_binding_of_rejects_non_digit_approval_or_presentation(numeric: str) -> None:
    fields = ci_queue_merged._fields(ci_queue_merged._binding_lines(_BINDING))
    fields[numeric] = "x1"
    assert ci_queue_merged._binding_of(fields) is None


def test_binding_of_ignores_head_order_and_extra_fields() -> None:
    """読み戻しは見出しで引くので、行の順や他の欄に左右されない。"""
    lines = ci_queue_merged._binding_lines(_BINDING).splitlines(keepends=True)
    body = "その他: 1\n" + "".join(reversed(lines))
    assert ci_queue_merged._binding_of(ci_queue_merged._fields(body)) == _BINDING
