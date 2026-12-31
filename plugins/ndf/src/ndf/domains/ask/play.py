"""遊んで確かめる質問（区分 `ndf-ask:play`）: 作業場所で動く物を遊んでもらい、選ぶだけの回答を受ける（#6702）。

検証リクエスト（`verify`）と違い、回答は対象の Issue を変えず、`ndf run` の次の工程を選ぶ。選択肢と質問の文は工程の定義が持つので、形は質問
（`ask.schema.json` の question）にする。遊ぶ所の URL は `links` の `kind: preview` で渡す。回答は人だけが選択肢の名前で記録する。
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.core import places
from ndf.domains.ask import brief, files, store, window

SOURCE = "ndf-ask:play"
HUMAN_ONLY = "遊んで確かめる回答は人だけが記録する。AI の中で動くコマンドからは受けない（人が遊んで回答するのを待つ）"


def open_question(main: Path, form: Mapping[str, Any], issue: int, title: str, url: str) -> dict[str, Any]:
    """工程の定義の質問 `form`（依頼の 6 見出しの 3 つの欄とすぐ起きることを持つ）に、対象（動かした時刻をバージョンにする）と、遊ぶ所のリンクと根拠（Issue）を付けて残す。オーガナイザーの受け付けは通さず、人へ直に出す。`title` が空なら、読めなかったと書く。"""
    evidence = dict(kind="issue", ref=f"#{issue}", excerpt=title or brief.NO_TITLE, clipped=False, redacted=False)
    links = [window.preview_link(url)]
    target = dict(kind="url", place=url, title=brief.issue_named(f"#{issue}", title), version=files.now())
    return window.put_question(dict(form, source=SOURCE, evidence=[evidence], links=links, asks_for="choice", target=target), main, main)


def find_question(main: Path, ident: str) -> Optional[dict[str, Any]]:
    """残した質問と今の状態。無いか、取り下げられていれば None（もう一度質問する）。"""
    found = store.question_of(places.resolve("ndf-ask", main), ident)
    return None if found is None or found["state"] == files.RETRACTED else found


def is_unanswered(main: Path, ident: str) -> bool:
    """人の回答を待っているか。"""
    found = find_question(main, ident)
    return found is not None and found["state"] == files.WAITING
