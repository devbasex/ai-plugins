"""まとめたリリースの回答の値と、回答の形の確かめ（`ndf.progress.plan` が公開する名前の元。#4513）。

`plan/__init__.py` が 1,000 行の上限に近いので、DB を読まない部分（回答の型・バージョンの保存先の種類・`version` の形の確かめ）を移した。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from ndf import contracts
from ndf.contracts import internal
from ndf.contracts.worker_kinds import PRODUCT_VERSION, store_kind_of
from ndf.core import branch_strategy, production_delivery
from ndf.progress.plan.status_view import RELEASED


@dataclass(frozen=True)
class ReleaseAnswer:
    """まとめたリリースの回答。`result` は released か rejected、`version` と `release` は出したバージョンとリリース記録の PR。

    `store` と `delivery` は、オーガナイザーがリリースしたリポジトリの設定から記録の時点に決めた、バージョンの保存先の種類
    （`none`・`versioned`・`unknown`）と本番の届け先の 1 行（#4513）。レーンは回答を受け取る時点の設定で決め直さない。
    """

    result: str
    reason: str
    version: Optional[str] = None
    release: Optional[str] = None
    store: Optional[str] = None
    delivery: Optional[dict[str, Any]] = None


def released_where(strategy: Optional[branch_strategy.Strategy]) -> tuple[str, Optional[dict[str, Any]]]:
    """リリースしたリポジトリの設定 `strategy`（読めなければ None）から決まる、バージョンの保存先の種類と本番の届け先の 1 行（#4513）。

    届け先は種類が `none` で、本番に届く行が 1 つに決まるときだけ返す（`none` 以外は worker が `delivery` を返す）。
    """
    kind = store_kind_of(None if strategy is None else strategy.has_version_number)
    row = production_delivery.production_delivery(strategy.section) if strategy is not None and not strategy.has_version_number else None
    return kind, row


def release_answer_errors(result: str, version: Optional[str]) -> list[str]:
    """まとめたリリースの回答の `version` が、文脈の `product_version`（1 行のリリースの識別子）に合わない誤り（#4513）。

    `released` の回答だけを確かめる（`rejected` は `version` を持たなくてよい）。オーガナイザーの記録（`record_release`）と
    外のオーガナイザーの回答のファイル（`external.read_answer`）の 2 つの受け口で同じ規則を使う。
    """
    if result != RELEASED:
        return []
    return contracts.schema_errors({PRODUCT_VERSION: version}, internal.CONTEXT)
