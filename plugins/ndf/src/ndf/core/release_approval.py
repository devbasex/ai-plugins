"""リリースの承認資料が固定した値の行を読み書きする（#4795 の「承認資料と提示の時点の突き合わせ」）。

承認資料は、対象のコミット（`approval_words.HEAD_LINE`）に並べて、資料を組んだときに読んだ PR のマージ先（`BASE_LINE`）と、
マージ先の `.ndf/project.json` の blob の oid（`CONFIG_LINE`）を書く。資料を組んだ後に設定かマージ先が変わると、承認する人は
古い届け先を読んで回答するので、読み手役の確かめ（`ndf document-rebuild gate`）と提示は、この 3 行を今の値と照らす。
"""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from ndf.core.approval_words import HEAD_LINE

# 承認資料のマージ先と設定のバージョン（マージ先の設定の blob の oid）の行の見出し
BASE_LINE = "マージ先:"
CONFIG_LINE = "設定のバージョン:"
_SHA = re.compile(r"\b([0-9a-f]{40})\b")


class MaterialFixed(NamedTuple):
    """承認資料が固定した値。`head` は対象のコミット、`base` はマージ先、`config` はマージ先の設定の oid（行が無ければ None）。"""

    head: str
    base: Optional[str]
    config: Optional[str]


def line_value(body: str, label: str) -> Optional[str]:
    """見出し `label` で始まる行の値（最初の 1 行。囲みの「`」を外す）。無ければ None。"""
    for line in body.splitlines():
        if line.startswith(label):
            return line[len(label) :].strip().strip("`").strip()
    return None


def material_lines(head: str, base: str, config: str) -> list[str]:
    """承認資料の、対象のコミット・マージ先・設定のバージョンの 3 行。"""
    return [f"{HEAD_LINE} `{head}`", f"{BASE_LINE} `{base}`", f"{CONFIG_LINE} `{config}`"]


def material_fixed(material: str) -> Optional[MaterialFixed]:
    """承認資料の 3 行を読む。対象のコミットの行が無い・先頭が 40 桁の SHA でなければ None。

    SHA の後ろの注記（`（版上げの PR の HEAD）` など）は読まない。マージ先と設定のバージョンの行が無ければ、その値を None に
    する（設計 PR の承認資料は 2 行を持たない）。"""
    got = line_value(material, HEAD_LINE)
    found = _SHA.match(got.lstrip("`")) if got is not None else None
    if found is None:
        return None
    return MaterialFixed(found.group(1), line_value(material, BASE_LINE), line_value(material, CONFIG_LINE))
