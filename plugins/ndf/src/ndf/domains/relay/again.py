"""打ち直しの環境変数（`NDF_RELAY_AGAIN`）の値の組み立てと読み取り（#5250 の決定 5・6）。

値を出すのは止まるラッパー（`Wrapper._resume_hint`）で、読むのは打ち直した `ndf relay run`（`cli._run`）である。値の形はこの
モジュールだけが持ち、名前と値の形の SSOT は環境変数の表（`contracts/domains/env.json` の行 `relay-again`）にある。

値は `start`・`new:<UUID>`・`first`・`first:<UUID>`・`resume:<UUID>` の 5 つと、同じ会話を開く 3 つ（`first`・`first:<UUID>`・
`resume:<UUID>`）の後ろに `+handover:<アカウントの名前>` を付けた 3 つである。`new:` の UUID は会話ではなく、止まったラッパーが
`ndf-next` のブロックを預けた預かりの ID（`again_ticket`）である。
"""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from ndf import identity
from ndf.domains.relay import accounts

NAME = identity.env_name("relay-again")
HANDOVER = "+handover:"
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class AgainError(ValueError):
    """値が形のどれでもない（値そのものは文に入れない）。"""


class Again(NamedTuple):
    """読んだ値。`kind` は `start`・`new`・`first`・`first:`・`resume`（`first:` はラッパーが ID を払い出した最初の会話、`first` は
    利用者が会話の指定で決めた最初の会話）。`session` は `first:`・`resume` の会話の ID と `new` の預かりの ID、
    `handover` は `+handover:` の後のアカウントの名前。
    """

    kind: str
    session: Optional[str] = None
    handover: Optional[str] = None


def _check(kind: str, session: Optional[str], handover: Optional[str]) -> None:
    with_session, fresh = kind in ("first:", "resume", "new"), kind in ("start", "new")  # ID を持つ種類・同じ会話を開かない種類
    if not (with_session or fresh or kind == "first"):
        raise AgainError("打ち直しの種類が違う")
    if (session is not None) != with_session or (session is not None and not _UUID.fullmatch(session)):
        raise AgainError("打ち直しの会話の ID が種類と合わない")
    if handover is not None and (fresh or not accounts.NAME_RE.fullmatch(handover)):
        raise AgainError("引継ぎのアカウントの名前が種類か形と合わない")


def format(kind: str, session: Optional[str] = None, handover: Optional[str] = None) -> str:  # noqa: A001 設計の名前（again.format）
    """値を組む。種類と会話の ID・アカウントの名前の組が合わなければ `AgainError`。"""
    _check(kind, session, handover)
    head = kind if session is None else (kind if kind == "first:" else kind + ":") + session
    return head if handover is None else head + HANDOVER + handover


def parse(value: str) -> Again:
    """値を読む。形のどれでもなければ `AgainError`。"""
    head, sep, handover = value.partition(HANDOVER)
    kind, session = head, None
    for prefix, name in (("first:", "first:"), ("resume:", "resume"), ("new:", "new")):
        if head.startswith(prefix):
            kind, session = name, head[len(prefix) :]
    got = Again(kind, session, handover if sep else None)
    _check(*got)
    return got
