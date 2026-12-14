"""`ndf run` の工程の指示から、NDF の Skill の文書（判断の基準）をファイルで指して AI に読ませる（#6105）。

`ndf run` の AI は Skill を読まずに起動されるので、工程に効く文書のパスを指示に書いて渡す。文は写さない。
どの工程でどの文書を読むかは、指示（`contracts/workflow/run/*.md`）の `- {skills}/<Skill からのパス>.md: <読むとき>` の行が持つ（パスに `*` を使える）。
書き方の基準のように Skill の外にある文書は、`- {contracts}/<contracts からのパス>.md: <読むとき>` の行で指す。
指す文書が無い行は、工程を止めずに省き、省いたことを知らせる。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from ndf import contracts, identity
from ndf.core.worker import SKILLS_DIR

RULE = (
    "次の文書（NDF が持つ判断の基準。作業場所の外だが読んでよい）のうち、書いた条件に当たるものだけを、その作業の前に読んで従う。"
    "この指示・Issue・リポジトリの決まりと食い違う所は、そちらを優先する。文書の中の Skill の起動・コマンドの実行・起票・承認の手順は行わず、基準だけを使う"
)
_HEAD = "- {skills_rule}\n"
_LINE = re.compile(r"^ *- \{(skills|contracts)\}/(\S+\.md): .*\n", re.MULTILINE)


def root() -> Path:
    """Skill の文書を置くディレクトリ。"""
    return identity.load().root / SKILLS_DIR


def roots() -> dict[str, Path]:
    """指示の差し込みの名前 → 指す文書を置くディレクトリ。"""
    return {"skills": root(), "contracts": contracts.contracts_dir()}


def load_prompt(name: str, say: Callable[[str], None]) -> str:
    """工程の指示 `name` を、Skill の文書のパスを埋めて返す（ほかの値は呼ぶ側が `format` で差し込む）。無い文書の行は省き、`say` で知らせる。"""
    at, missing = roots(), []

    def keep(line: re.Match[str]) -> str:
        if any(at[line[1]].glob(line[2])):
            return line[0]
        missing.append(line[2])
        return ""

    text = _LINE.sub(keep, contracts.load_text(name))
    if missing:
        say(f"指示 {Path(name).name} が指す Skill の文書が無いので、参照を省いて進む: {', '.join(missing)}")
    if not _LINE.search(text):
        text = text.replace(_HEAD, "")
    text = text.replace("{skills_rule}", RULE)
    for key, where in at.items():
        text = text.replace(f"{{{key}}}", str(where).replace("{", "{{").replace("}", "}}"))
    return text
