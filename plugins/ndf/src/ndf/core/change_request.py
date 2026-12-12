"""変更要求の指摘への処理の記録（結果の `outputs.change_request`）の形の確かめと秘匿（#4431）。

記録は項目の並び `{"items": [{"finding", "outcome", "reason"?}]}` で、`outcome` は `fixed`（直した）か `deferred`（見送った）。
見送りは理由を持つ。worker・cross-review・承認ゲートの待ちが同じ順序で通す。

1. 形の確かめ（`check_items`）を、担当が書いたままの値で行う。外れた項目は秘匿に通さず、本文も保存しない
2. 形を通った項目の `finding`・`reason` を伏せる（`guard_items`）。秘密の形の値（`run_log.redact`）と、非公開のリポジトリへの
   参照（`Publisher.guarded(assume_public=True)`）の両方を通す。照会に失敗したら本文を残さず `withheld` の項目にする
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git, github, run_log
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.publish import Publisher

log = logging.getLogger(__name__)

# 結果の `outputs` のキー・作業の入力の名前・`when_input` のキーで同じ名前を使う
OUTPUT_KEY = "change_request"
FIXED = "fixed"
DEFERRED = "deferred"

# 本文の並びを伏せた並びにする関数。照会に失敗したら None
Guard = Callable[[Sequence[str]], Optional[list[str]]]


def _filled(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _item_errors(index: int, item: Any, guarded: bool) -> list[str]:
    where = f"items[{index}]"
    if not isinstance(item, Mapping):
        return [f"{where} が項目（オブジェクト）でない"]
    if item.get("outcome") not in (FIXED, DEFERRED):
        return [f"{where}.outcome を {FIXED} か {DEFERRED} にする"]
    withheld = item.get("withheld")
    if withheld is not None and withheld is not True:
        return [f"{where}.withheld は true だけを書ける"]
    if withheld:
        if not guarded:
            return [f"{where}.withheld は NDF が書く値で、担当は書けない（見送りの理由を reason に書く）"]
        return (
            []
            if item.get("finding") is None and item.get("reason") is None
            else [f"{where} は withheld なので finding・reason は null にする"]
        )
    errs = [] if _filled(item.get("finding")) else [f"{where}.finding が無いか空"]
    if item["outcome"] == DEFERRED and not _filled(item.get("reason")):
        errs.append(f"{where} は {DEFERRED} なので reason（見送りの理由）が必要")
    return errs


def check_items(raw: Any, *, guarded: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    """記録 `raw` を項目の並びと、形の誤りの文の並びに分ける。誤りがあれば項目の並びは空。

    `guarded` は NDF が秘匿した後の記録を確かめるとき真にする（`withheld` の項目を受け付ける）。誤りの文に値は入れない。
    """
    items = raw.get("items") if isinstance(raw, Mapping) else None
    if not isinstance(items, list) or not items:
        return [], ["items が無いか空（項目を 1 つ以上書く）"]
    errs = [e for i, item in enumerate(items) for e in _item_errors(i, item, guarded)]
    return ([] if errs else [dict(item) for item in items]), errs


def guard_items(items: Sequence[Mapping[str, Any]], guard: Guard) -> list[dict[str, Any]]:
    """形を通った項目の `finding`・`reason` を伏せる。照会に失敗したら `withheld` の項目にする（本文を残さない）。"""
    out: list[dict[str, Any]] = []
    for item in items:
        outcome = item["outcome"]
        reason = item.get("reason")
        texts = [item["finding"], *([reason] if isinstance(reason, str) else [])]
        got = guard(texts)
        if got is None or len(got) != len(texts):
            out.append({"finding": None, "outcome": outcome, "reason": None, "withheld": True})
            continue
        out.append({"finding": got[0], "outcome": outcome, **({"reason": got[1]} if len(got) > 1 else {})})
    return out


def publisher_guard(publisher: Publisher) -> Guard:
    """`run_log.redact` の後に `publisher.guarded(assume_public=True)` を通す `Guard`。公開範囲を照会できなければ None。"""

    def guard(texts: Sequence[str]) -> Optional[list[str]]:
        redacted = [run_log.redact(t) for t in texts]
        try:
            guarded: Optional[list[str]] = publisher.guarded(*redacted, assume_public=True)[0]
        except GitHubError:
            log.warning("公開範囲を照会できなかったため、処理の記録の本文を保存しない")
            guarded = None
        return guarded

    return guard


def remote_guard(cwd: Path) -> Guard:
    """作業場所のリモートの GitHub で伏せる `Guard`。クライアントは記録のある起動で初めて使うときに作り、作れなければ None を返す。"""
    cached: list[Optional[Guard]] = []

    def guard(texts: Sequence[str]) -> Optional[list[str]]:
        if not cached:
            try:
                hub = github.GitHub(git.Git(cwd).remote_repo(), github.client())
                cached.append(publisher_guard(Publisher(hub)))
            except (git.GitError, OSError, GitHubError):
                log.warning("GitHub のクライアントを作れなかったため、処理の記録の本文を保存しない")
                cached.append(None)
        return cached[0](texts) if cached[0] is not None else None

    return guard
