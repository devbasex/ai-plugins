"""変更要求の指摘への処理の記録（結果の `outputs.change_request`）の形の確かめと秘匿（#4431）。

記録は項目の並び `{"items": [{"finding", "outcome", "reason"?}]}` で、`outcome` は `fixed`（直した）か `deferred`（見送った）。
見送りは理由を持つ。worker・cross-review・承認ゲートの待ちが同じ順序で通す。

1. 形の確かめ（`check_items`）を、担当が書いたままの値で行う。外れた項目は秘匿に通さず、本文も保存しない
2. 形を通った項目の `finding`・`reason` を、記録の全体でまとめて伏せる（`guard_items`）。秘密の形の値と、公開と
   確かめられないパス・URL・リポジトリの完全名を `Publisher.guarded_each` が原文の上で同時に求める。公開範囲を照会できなかった参照を持つ項目は、
   本文を残さず `withheld` の項目にする

保存済みの記録の形は `contracts/workflow/context.schema.json` の `$defs/change_request` も表す。担当が書いたままの値は
そのスキーマで確かめない（スキーマの誤りの文は入力の値を含み、秘匿の前に外へ出るため）。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git, github
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.publish import Publisher
from ndf.contracts.worker_kinds import CHANGE_REQUEST_KEY

log = logging.getLogger(__name__)

# 結果の `outputs` のキー・作業の入力の名前・`when_input` のキーで同じ名前を使う
OUTPUT_KEY = CHANGE_REQUEST_KEY
FIXED = "fixed"
DEFERRED = "deferred"

# 項目に書ける欄
ITEM_KEYS = frozenset({"finding", "outcome", "reason", "withheld"})

# 本文の並びを伏せた並びにする関数。照会に失敗した参照を持つ本文は None。照会の用意ができなければ全体が None
Guard = Callable[[Sequence[str]], Optional[list[Optional[str]]]]


def _filled(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _item_errors(index: int, item: Any, guarded: bool) -> list[str]:
    where = f"items[{index}]"
    if not isinstance(item, Mapping):
        return [f"{where} が項目（オブジェクト）でない"]
    if not ITEM_KEYS.issuperset(item):
        return [f"{where} に finding・outcome・reason 以外の欄がある"]
    if item.get("outcome") not in (FIXED, DEFERRED):
        return [f"{where}.outcome を {FIXED} か {DEFERRED} にする"]
    if "withheld" in item:
        if not guarded:
            return [f"{where}.withheld は NDF が書く値で、担当は書けない（見送りの理由を reason に書く）"]
        held = {"finding": None, "outcome": item["outcome"], "reason": None, "withheld": True}
        return [] if item["withheld"] is True and item == held else [f"{where} は withheld を true に、finding・reason を null にする"]
    errs = [] if _filled(item.get("finding")) else [f"{where}.finding が無いか、空でない文字列でない"]
    reason = item.get("reason")
    if item["outcome"] == DEFERRED and not _filled(reason):
        errs.append(f"{where} は {DEFERRED} なので reason（見送りの理由）が必要")
    elif reason is not None and not isinstance(reason, str):
        errs.append(f"{where}.reason が文字列でない")
    return errs


def check_items(raw: Any, *, guarded: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    """記録 `raw` を項目の並びと、形の誤りの文の並びに分ける。誤りがあれば項目の並びは空。

    `guarded` は NDF が秘匿した後の記録を確かめるとき真にする（`withheld` の項目を受け付ける）。誤りの文に入力の値と未知のキーの名前は入れない。
    """
    if isinstance(raw, Mapping) and set(raw) - {"items"}:
        return [], ["items 以外の欄がある"]
    items = raw.get("items") if isinstance(raw, Mapping) else None
    if not isinstance(items, list) or not items:
        return [], ["items が無いか空（項目を 1 つ以上書く）"]
    errs = [e for i, item in enumerate(items) for e in _item_errors(i, item, guarded)]
    return ([] if errs else [dict(item) for item in items]), errs


def guard_items(items: Sequence[Mapping[str, Any]], guard: Guard) -> list[dict[str, Any]]:
    """形を通った項目の `finding`・`reason` を伏せる。照会に失敗した本文を持つ項目だけを `withheld` にする（本文を残さない）。

    照会を項目の数だけ直列に待たないように、記録の全体の本文を 1 回で `guard` に渡す。
    """
    pairs = [[item["finding"], *([item["reason"]] if isinstance(item.get("reason"), str) else [])] for item in items]
    texts = [t for pair in pairs for t in pair]
    got = guard(texts)
    safe = iter(got if got is not None and len(got) == len(texts) else [None] * len(texts))
    out: list[dict[str, Any]] = []
    for item, pair in zip(items, pairs):
        masked = [next(safe) for _ in pair]
        if None in masked:
            out.append({"finding": None, "outcome": item["outcome"], "reason": None, "withheld": True})
        else:
            out.append({"outcome": item["outcome"], **dict(zip(("finding", "reason"), masked))})
    return out


def publisher_guard(publisher: Publisher) -> Guard:
    """秘密と、公開と確かめられないパス・URL・リポジトリ名を `publisher.guarded_each` で伏せる `Guard`。

    先に `run_log.redact` を通さず原文のまま渡す。秘密を先に置き換えると、秘密と重なる参照が参照の形に一致しなくなり、
    組織名や Issue のパスが残るためである（秘密の規則は `guarded_each` が同じものを当てる）。
    """

    def guard(texts: Sequence[str]) -> Optional[list[Optional[str]]]:
        guarded = publisher.guarded_each(texts)
        if None in guarded:
            log.warning("公開範囲を照会できなかった参照を持つ項目は、処理の記録の本文を保存しない")
        return guarded

    return guard


def remote_guard(cwd: Path) -> Guard:
    """作業場所のリモートの GitHub で伏せる `Guard`。クライアントは記録のある起動で初めて使うときに作り、作れなければ None を返す。"""
    cached: list[Optional[Guard]] = []

    def guard(texts: Sequence[str]) -> Optional[list[Optional[str]]]:
        if not cached:
            try:
                hub = github.GitHub(git.Git(cwd).remote_repo(), github.client())
                cached.append(publisher_guard(Publisher(hub)))
            except (git.GitError, OSError, GitHubError):
                log.warning("GitHub のクライアントを作れなかったため、処理の記録の本文を保存しない")
                cached.append(None)
        return cached[0](texts) if cached[0] is not None else None

    return guard
