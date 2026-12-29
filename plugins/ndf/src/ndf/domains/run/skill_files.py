"""`ndf run` の工程の指示から、NDF の Skill の文書（判断の基準）をファイルで指して AI に読ませる（#6105）。

`ndf run` の AI は Skill を読まずに起動されるので、工程に効く文書のパスを指示に書いて渡す。文は写さない。
どの工程でどの文書を読むかは、指示（`contracts/workflow/run/*.md`）の `- {skills}/<Skill からのパス>.md: <読むとき>` の行が持つ（パスに `*` を使える）。
書き方の基準のように Skill の外にある文書は、`- {contracts}/<contracts からのパス>.md: <読むとき>` の行で指す。
文書の一部の章だけが効く行は、`<読むとき>` に `（「<章の見出し>」の章だけ）` を添えて、ほかの章を読ませない（#7556）。
指す文書が無い行は、工程を止めずに省き、省いたことを知らせる。

作業場所にプロジェクトの MVV（`.ndf/mvv.md`）があれば、指示の `- {mvv_rule}` の行をそれを指す行にして読ませる（#5775）。
MVV で承認を通したり止めたりはせず、判断を MVV に沿わせるだけである。無ければ行ごと省く。

作業場所にプロジェクトの指針（`.ndf/policy.md`）があれば、指示の `- {policy_rule}` の行をその本文にして読ませる（#6489）。
`ndf supervisor` の判断の AI も、同じ `policy_section` で本文を受け取る。大きすぎる指針は上限で切り、切ったことを知らせる。

コードを書く工程とレビューの工程の指示は、`{out_of_scope_rule}` に範囲外の Issue の決まりを受け取る（`hooks.out_of_scope`。#7568）。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Optional

from ndf import contracts, identity
from ndf.contracts import facts
from ndf.domains.hooks import out_of_scope
from ndf.domains.records import files
from ndf.core.worker import SKILLS_DIR

RULE = (
    "次の文書（NDF が持つ判断の基準。作業場所の外だが読んでよい）のうち、書いた条件に当たるものだけを、その作業の前に読んで従う。"
    "行に「の章だけ」とあれば、文書の全体を表示せず、見出しを Grep で引いて、挙げた章（その下の小見出しまで）の行の範囲だけを読む。"
    "この指示・Issue・リポジトリの決まりと食い違う所は、そちらを優先する。文書の中の Skill の起動・コマンドの実行・起票・承認の手順は行わず、基準だけを使う"
)
_HEAD = "- {skills_rule}\n"
# 指示に差し込む、プロジェクトの MVV を読ませる行。基準は旧い MVV 判定の指示から移した（#5775）
MVV_RULE = (
    "{path}（このプロジェクトの MVV）を作業の前に読み、判断が NDF の共通原則に反せず、Mission と Vision に沿い、Value のどれにも反しないようにする。"
    "デプロイの前に取れない実測が無いことは、沿わない理由にしない。MVV に沿う・反すると書くときは、根拠に項目の番号（Value 2 など）を挙げる"
)
_MVV_HEAD = "- {mvv_rule}\n"
# 指示に差し込む、プロジェクトの指針の本文の前置き（#6489）。指針は MVV に反してはならない（設計書「プロジェクトの指針」）
POLICY_RULE = (
    "次の本文は、このプロジェクトの指針（{path}。オーナーが決めた判断の基準とやってよいこと）である。"
    "MVV に反しない範囲で判断をこれに沿わせる。食い違えば MVV を採る。指針で決めたと書くときは、根拠に当たる項目を挙げる"
)
POLICY_LIMIT = 8000  # 指示に入れる指針の本文の上限（文字数）。超えた分は入れない
POLICY_CUT = "（指針が上限の {limit} 文字を超えたので、ここから先は省いた。全文は {path} にある）"
_POLICY_HEAD = "- {policy_rule}\n"
_LINE = re.compile(r"^ *- \{(skills|contracts)\}/(\S+\.md): .*\n", re.MULTILINE)


def root() -> Path:
    """Skill の文書を置くディレクトリ。"""
    return identity.load().root / SKILLS_DIR


def roots() -> dict[str, Path]:
    """指示の差し込みの名前 → 指す文書を置くディレクトリ。"""
    return {"skills": root(), "contracts": contracts.contracts_dir()}


def load_prompt(name: str, say: Callable[[str], None], tree: Optional[Path] = None) -> str:
    """工程の指示 `name` を、Skill の文書のパスを埋めて返す（ほかの値は呼ぶ側が `format` で差し込む）。無い文書の行は省き、`say` で知らせる。

    作業場所 `tree` に MVV（`mvv_file`）があれば `{mvv_rule}` をそれを読ませる文にし、無いか作業場所がまだ無ければ行を省く。
    指針（`policy_file`）があれば `{policy_rule}` をその本文にし（`policy_section`）、無ければ行を省く。"""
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
    text = text.replace("{out_of_scope_rule}", _escaped_text(out_of_scope.rule_text()))
    mvv = tree / mvv_file() if tree is not None else None
    if mvv is not None and mvv.is_file():
        text = text.replace("{mvv_rule}", MVV_RULE.format(path=_escaped(mvv)))
    else:
        text = text.replace(_MVV_HEAD, "")
    for key, where in at.items():
        text = text.replace(f"{{{key}}}", _escaped(where))
    # 指針の本文は最後に入れる（本文の波括弧をほかの差し込みと取り違えない）
    policy = policy_section(tree, say, "  ") if tree is not None else ""
    return text.replace(_POLICY_HEAD, _escaped_text(policy))


def mvv_file() -> Path:
    """プロジェクトの MVV の本文の既定の保存先（作業場所の根から。表 ndf-files の mvv の隣の mvv-body）。"""
    return Path(files.relpath("mvv")).parent / facts.value("ndf-files", "mvv-body", "path")


def policy_file() -> Path:
    """プロジェクトの指針の保存先（作業場所の根から。表 ndf-files の policy）。"""
    return Path(files.relpath("policy"))


def policy_section(tree: Path, say: Callable[[str], None], indent: str = "") -> str:
    """作業場所 `tree` の指針の本文を、前置きの行と囲みを付けて返す（末尾は改行）。無いか空なら空の文字列。

    本文が `POLICY_LIMIT` 文字を超えれば、超えた分を省いて省いたことを本文の後に書き、`say` でも知らせる。
    `indent` は本文の行の頭に付ける字下げ（箇条書きの中に入れるとき）。"""
    path = tree / policy_file()
    body = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    if not body:
        return ""
    if len(body) > POLICY_LIMIT:
        body = body[:POLICY_LIMIT].rstrip() + "\n\n" + POLICY_CUT.format(limit=POLICY_LIMIT, path=path)
        say(f"指針 {path} が上限の {POLICY_LIMIT} 文字を超えたので、超えた分を省いて AI に渡す")
    fence = "~" * (max((len(run) for run in re.findall(r"~+", body)), default=0) + 3)
    lines = [fence, *body.splitlines(), fence]
    shown = "\n".join(f"{indent}{line}" if line else "" for line in lines)
    return f"- {POLICY_RULE.format(path=path)}\n\n{shown}\n\n"


def _escaped(path: Path) -> str:
    """呼ぶ側の `format` で崩れないよう、パスの波括弧を重ねる。"""
    return _escaped_text(str(path))


def _escaped_text(text: str) -> str:
    """呼ぶ側の `format` で崩れないよう、波括弧を重ねる。"""
    return text.replace("{", "{{").replace("}", "}}")
