"""`ndf run` の文書の工程が書く、非エンジニアが読む 2 つの文書（テスト手順書とマニュアル。#7193）の、指示・保存先・記録の形。

書くかは AI が選ぶ。文書の一式が無いリポジトリなどで文書の AI を呼ばない Issue でも、コードを書いた AI が画面か人の操作を変えたと
返していれば（記録の `CHANGED`）、文書の AI を呼んで選ばせる。返していなければ、AI を呼ばずに書かなかった理由を記録に残す。
書いたものは次の工程（`guide_review`）が事情を知らない AI に読ませる。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.adapters.git import Git
from ndf.domains.records import doc_parts
from ndf.domains.run import human_guide
from ndf.domains.run.flow import DOCS_REDO, Job, definition_file

# コードを書いた AI が返した、画面か人の操作する手順を変えたか（`answer.schema.json` の同じ名前の項目）を残す記録の項目
CHANGED = "operation_changed"
# 書いた結果を残す記録の項目: `written`・`reason`・`no_capture`（AI の回答の `guides`）・`read`（読ませた結果。`guide_review` が書く）
KEY = "guides"
# テスト手順書とマニュアルの、文書の一式の中の保存先
PROCEDURES, MANUALS = "test-procedure", "manual"
_HEADING = re.compile(r"^#+[ \t]+(\S.*?)[ \t]*$", re.MULTILINE)
UNTOUCHED = "コードを書いた AI が、画面と人の操作する手順を変えたと返していない"
UNTOLD = "文書を書いた AI が、理由を返していない"


def guide_rules() -> str:
    """書く AI と読む AI の両方へ渡す、文の決まり。"""
    return contracts.load_text(definition_file("guide_rules.md")).strip()


def existing_guides(tree: Path) -> list[str]:
    """一式の保存先に既にあるテスト手順書とマニュアル。"""
    found = (f for folder in (PROCEDURES, MANUALS) for f in tree.glob(f"{doc_parts.ROOT}/*/{folder}/*.md"))
    return sorted(f.relative_to(tree).as_posix() for f in found)


def procedure_headings(tree: Path) -> list[tuple[str, str]]:
    """作業場所にあるテスト手順書の、パスと見出しの組。"""
    paths = [p for p in existing_guides(tree) if Path(p).parent.name == PROCEDURES]
    return [(p, heading) for p in paths for heading in _HEADING.findall((tree / p).read_text(encoding="utf-8"))]


def writing_prompt(job: Job) -> str:
    """文書の AI の指示に足す、テスト手順書とマニュアルの章。"""
    return job.prompt(
        {"prompt": "guides.md"},
        guide_rules=guide_rules(),
        existing="\n".join(f"- {p}" for p in existing_guides(job.tree)) or "- 無い",
        headings="・".join(human_guide.HEADINGS),
        procedures=PROCEDURES,
        manuals=MANUALS,
    )


def unwritten(reason: str) -> dict[str, Any]:
    """どちらも書かなかった `reason` を残す記録の値。"""
    return {KEY: {"written": [], "reason": reason, "no_capture": None, "read": None}}


def answer_record(job: Job, answer: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """文書の AI の回答 `answer`（回答の `guides`）から組む記録の値。作業場所の索引に無いファイルは書いたものに数えず、理由に残す。

    前に読ませた結果は引き継ぐ。どの文書を読み直すかは `guide_review` が決める。書き直しを求めた記録（`DOCS_REDO`）があれば捨てる。"""
    if answer is None:
        return unwritten(UNTOLD)
    tracked = set(Git(job.tree).run("ls-files", "-z").split("\0"))
    written = [g for g in answer["written"] if g["path"] in tracked]
    lost = [f"{g['path']} は、書いたと返されたが Git の管理の中に無い" for g in answer["written"] if g["path"] not in tracked]
    reasons = [r for r in (answer["reason"], *lost) if r]
    if not (written or reasons):
        reasons = [UNTOLD]
    past = job.data.get(KEY)
    read = None if past is None or job.data.get(DOCS_REDO) else past["read"]
    return {KEY: {"written": written, "reason": "。".join(reasons), "no_capture": answer["no_capture"], "read": read}}
