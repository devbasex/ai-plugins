"""別のセッションへの引き継ぎの頼みを見分け、Skill `session-transfer` を会話へ 1 行で示す guard（#7600）。

会話の AI が、引き渡しの操作（`ndf supervisor --transfer`）を知らないまま手順を組み立てないようにする。見分ける語と例の文は
`contracts/hooks/transfer-phrases.json` が持つ。表に無い言い方は見落とし、Skill の説明と目録が受ける。

フロントから届く文は、Stop の hook の知らせの包みに入って UserPromptSubmit に届く。包みを外し、端末の文と同じ関数で見分ける。
同じ包みで届く NDF 自身の知らせ（計画の見張りなど。Issue の題を含む）と、ほかの知らせ（裏の作業の終わり）は見ない。
応答の途中に届いたフロントの文は、フロントの hook が会話へ直に入れるので、ここには届かない。
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.domains.hooks import organizer, tables
from ndf.domains.hooks.guards import butler
from ndf.domains.hooks.verdict import Verdict, advise

PHRASES = "hooks/transfer-phrases.json"
SKILL = "session-transfer"
TEXT = f"【ndf-transfer】別のセッションへの引き継ぎの頼みなら、Skill {SKILL} の手順で進める（コマンドやソースを探して手順を組み立てない）。"
# NDF 自身の知らせの頭（`【ndf-queue】`・`【ndf-relay】` など）
_OWN_NOTICE = "【ndf-"
_NOTICE_TAG = "<task-notification>"
# hook の終了コード 2 の文が届く形（Claude Code 2.1.358 の実測。どの事象の hook でも要約は Stop hook feedback になる）
_HOOK_NOTICE = re.compile(
    r"<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>\n<system-reminder>\n"
    r'Stop hook blocking error from command "[^"\n]*": (.*?)\n*</system-reminder>',
    re.DOTALL,
)
_SENTENCE_END = re.compile(r"[。!?\n]")


def said_texts(prompt: str) -> list[str]:
    """入力のうち、人が書いた文。知らせの包みなら、NDF の知らせでない中身だけ。"""
    texts = _HOOK_NOTICE.findall(prompt) if prompt.lstrip().startswith(_NOTICE_TAG) else [prompt]
    return [text for text in texts if not text.lstrip().startswith(_OWN_NOTICE)]


def sentences_of(text: str) -> list[str]:
    """語の表を当てる文の並び。NFKC にして文の終わりで分け、空白を除き、英字を小文字にする。"""
    return ["".join(s.split()).lower() for s in _SENTENCE_END.split(unicodedata.normalize("NFKC", text))]


def asks_move(text: str, phrases: Mapping[str, Any]) -> bool:
    """渡す先と動きのそろった頼みの文があるか（guard `repo-split` も同じ形の表で使う）。"""
    return any(_sentence_asks(sentence, phrases) for sentence in sentences_of(text))


def _sentence_asks(sentence: str, phrases: Mapping[str, Any]) -> bool:
    def has(kind: str) -> bool:
        return any(re.search(pattern, sentence) for pattern in phrases[kind])

    return (has("alone") or (has("destinations") and has("moves"))) and not has("excludes")


def person_says(ctx, svc, table: str, means: Callable[[str, Mapping[str, Any]], bool]) -> bool:
    """NDF を使うリポジトリの会話で、人が書いた文に、語の表 `table` で `means` に当たるものがあるか。"""
    prompt = ctx.payload.get("prompt")
    if not isinstance(prompt, str) or butler.is_ndf_ai(ctx, svc):
        return False
    phrases = tables.load(table)
    if not any(means(text, phrases) for text in said_texts(prompt)):
        return False
    return organizer.uses_ndf(Path(ctx.cwd) if ctx.cwd else None, os.environ)


def check(ctx, svc) -> Optional[Verdict]:
    return advise(TEXT) if person_says(ctx, svc, PHRASES, asks_move) else None
