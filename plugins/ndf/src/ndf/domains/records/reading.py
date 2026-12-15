"""読み手役への指示を作る口（#4285 の決定 7。document-rebuild と launch-config が文書・質問の文を読ませるのに使う）。

承認の前の確認の記録（承認ゲートの読み手役の確認）は #5775 で消した。指示を作るだけで、記録を書かない。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf.contracts import writing

# 読み手の説明の 3 点（入力のキーと、指示に書く見出し）
READER = {
    "position": "立場（何をする人か。読んだ後に何を判断するか、どんな作業をするか）",
    "words": "ふだん使う言葉",
    "knowledge": "知っていること・知らないこと",
}
# 文書の種類ごとに、要点の言い直しへ含めさせる質問（どちらでもない文書は none で、質問を足さない）
RESTATE = {
    "requirements": "言い直しには、次の 2 つへの回答を含める。(a) 何が起きて誰が困ったか。(b) 何を満たせば終わりか。",
    "design": "言い直しには、次の 2 つへの回答を含める。(a) どう解くか。(b) 何を採らなかったか、なぜか。",
}
PROMPT_KEYS = {"files", "reader", "questions_kind"}
# 任意のキー（真偽。省けば真）。偽なら現状と改善の案の書き分けの小見出しを渡さない（#4543 の決定 6）
DISTINCTION_KEY = "distinction"


class ReadingInvalid(ValueError):
    """入力の形が違う。文に入力の値を含まない。"""


def prompt(entry: Mapping[str, Any]) -> str:
    """読み手役への指示。文書は加工しない（補足を外した文書・直した部分だけの文書は、頼む側が先に別のファイルへ作る）。"""
    _require_prompt(entry)
    files, reader, kind = entry["files"], entry["reader"], entry["questions_kind"]
    types = writing.types_section()
    if DISTINCTION_KEY in entry and not entry[DISTINCTION_KEY]:
        types = writing.without_distinction(types)
    lines = [
        "次の文書を、下に示す読み手になったつもりで最初から最後まで読み、読み手に通じるかを確かめてください。",
        "読むのは次の文書だけです。ほかのファイル・Issue・Pull Request・会話の記録を読まず、ファイルを変えないでください。",
        "",
        "## 読む文書",
        *(f"- {f}" for f in files),
        "",
        "## 読み手",
        *(f"- {label}: {reader[key]}" for key, label in READER.items()),
        "",
        "## 通じない文の見分け方",
        "次は、文書の書き方の基準の一部である。",
        "",
        types,
        "",
        "## 返すもの",
        "1. 要点を自分の言葉で言い直したもの。" + (RESTATE[kind] if kind in RESTATE else ""),
        "2. 通じない文の一覧。1 件ごとに、文の引用・型（A〜D）・読み手がつまずく理由・書き直した案・区分（「判断や作業を誤らせる文」か「読みにくいだけの文」）を書く。無ければ「無し」と書く。",
        "3. 2 に入れるか迷って入れなかった文。最大 3 つで、迷った理由も書く。無ければ「無し」と書く。",
        "",
        "合格か不合格かは決めない（頼んだ側が決める）。",
    ]
    return "\n".join(lines)


def _require_prompt(entry: Any) -> None:
    _require_keys({k: v for k, v in entry.items() if k != DISTINCTION_KEY} if isinstance(entry, Mapping) else entry, PROMPT_KEYS)
    files, reader, kind = entry["files"], entry["reader"], entry["questions_kind"]
    if not (isinstance(files, list) and files and all(_is_text(f) for f in files)):
        raise ReadingInvalid("files は、読ませるファイルのパスの空でない配列にする")
    if not (isinstance(reader, Mapping) and set(reader) == set(READER) and all(_is_text(v) for v in reader.values())):
        raise ReadingInvalid(f"reader は、{'・'.join(READER)} の 3 つの空でない文字列を持つオブジェクトにする")
    if not (isinstance(kind, str) and (kind == "none" or kind in RESTATE)):
        raise ReadingInvalid(f"questions_kind は {'・'.join(RESTATE)}・none のどれかにする")
    if DISTINCTION_KEY in entry and not isinstance(entry[DISTINCTION_KEY], bool):
        raise ReadingInvalid(f"{DISTINCTION_KEY} は、真偽（true か false）にする")


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _require_keys(entry: Any, keys: set[str]) -> None:
    if not isinstance(entry, Mapping) or set(entry) != keys:
        raise ReadingInvalid(f"入力は、キー {'・'.join(sorted(keys))} だけをすべて持つ JSON のオブジェクトにする")
