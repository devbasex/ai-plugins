"""設計の承認で承認した中身の記録（#7261）を、Issue の本文の章 `HEADING` に書く形と読む形。文を読んで返すだけの純粋な関数。

承認した設計書と画面モックの中身は写さず、中身を持つ Git のコミットとファイルのパスを残す。後から `git diff <コミット> -- <ファイル>` で、
承認した設計から変わった所だけを出せる。書くのは設計の承認の後、読むのは本番へ入れる前の承認の資料を作るときである（どちらも後の Issue が呼ぶ）。
"""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from ndf.domains.run import start_conditions

# `## ndf run` で始め、人の書き換えと見分ける（`leftover.NDF_HEADINGS`）
HEADING = "## ndf run が残した承認済みの設計"
_PULL, _COMMIT, _FILE = "設計の PR", "承認したコミット", "ファイル"
_ROW = re.compile(rf"^- ({_PULL}|{_COMMIT}|{_FILE}): `?(.+?)`?\s*$", re.MULTILINE)


class ApprovedDesign(NamedTuple):
    """承認した設計。`pull` は設計の PR の URL、`commit` は承認したときの先頭のコミット、`files` は設計書と画面モックのパス。"""

    pull: str
    commit: str
    files: tuple[str, ...]


def design_lines(design: ApprovedDesign) -> str:
    """記録の章に書く文（見出しは除く）。"""
    rows = [f"- {_PULL}: {design.pull}", f"- {_COMMIT}: `{design.commit}`", *(f"- {_FILE}: `{path}`" for path in design.files)]
    return "\n".join(rows)


def approved_of(body: Optional[str]) -> Optional[ApprovedDesign]:
    """本文に残した、承認した設計。章が無いか、PR・コミット・ファイルのどれかが欠けていれば None。"""
    text = start_conditions.section_text(body, HEADING)
    if text is None:
        return None
    found: dict[str, list[str]] = {_PULL: [], _COMMIT: [], _FILE: []}
    for name, value in _ROW.findall(text):
        found[name].append(value)
    if not all(found.values()):
        return None
    return ApprovedDesign(found[_PULL][0], found[_COMMIT][0], tuple(found[_FILE]))
