"""Issue に書いた人を、本人・メンバー・他人に分ける（#7580）。

メンバーは、nd-factory がセッションのコンテナに root で置く一覧の GitHub の利用者 ID だけで決まる。名前では照らさない。保存先は設定でも
環境変数でも変えられない（AI か他人が、自分をメンバーに足せるため）。一覧を使えなければメンバーを 0 人とし、理由を `Members.fault` で返す。
"""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, NamedTuple, Optional

PLACE = Path("/opt/nd-session/members.json")
# 一覧のオーナー（root）の利用者 ID と、知っている一覧のバージョン
OWNER_UID, LIST_VERSION = 0, 1
# これより前に確かめた一覧は使わない（チームを外れた人が残っているおそれがある）
MAX_AGE = timedelta(hours=24)
_ID = re.compile(r"[0-9]+")


class Role(StrEnum):
    """書いた人の区分。"""

    ME = "me"
    MEMBER = "member"
    OUTSIDER = "outsider"


class Members(NamedTuple):
    """本人とメンバーの利用者 ID。`fault` は一覧を使えない理由（使えれば None）、`unlinked` は GitHub をつないでいないメンバーの人数。"""

    me: int
    ids: frozenset[int] = frozenset()
    fault: Optional[str] = None
    unlinked: int = 0

    def role(self, user: Optional[int]) -> Role:
        """利用者 ID `user` の区分。だれか分からなければ他人。"""
        if user == self.me:
            return Role.ME
        return Role.MEMBER if user in self.ids else Role.OUTSIDER


class _Unusable(Exception):
    """一覧を使えない理由。"""


def _read_trusted() -> Any:
    """root だけが書けるファイルの中身。開いたファイルそのもののオーナーを見る（確かめた後の差し替えを読まない）。"""
    try:
        with open(os.open(PLACE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), encoding="utf-8") as opened:
            found = os.fstat(opened.fileno())
            if not stat.S_ISREG(found.st_mode) or found.st_uid != OWNER_UID or found.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
                raise _Unusable("一覧を root のほかの人が書ける")
            return json.load(opened)
    except FileNotFoundError:
        raise _Unusable("一覧が無い") from None
    except (OSError, ValueError) as exc:
        raise _Unusable(f"一覧を読めない（{type(exc).__name__}）") from None


def _parsed_members(raw: Any, now: datetime) -> tuple[frozenset[int], int]:
    if not isinstance(raw, Mapping) or raw.get("version") != LIST_VERSION:
        raise _Unusable("一覧のバージョンを知らない")
    ids, unlinked = raw.get("github_user_ids"), raw.get("unlinked")
    try:
        at = datetime.fromisoformat(raw["confirmed_at"])
        old = now - at > MAX_AGE
    except (KeyError, TypeError, ValueError):  # 日時が無い・日時でない・時差が無い
        raise _Unusable("一覧の形が違う") from None
    if not isinstance(ids, list) or not all(isinstance(i, str) and _ID.fullmatch(i) for i in ids) or type(unlinked) is not int:
        raise _Unusable("一覧の形が違う")
    if old:
        raise _Unusable("一覧が 24 時間より古い")
    return frozenset(int(i) for i in ids), unlinked


def read_members(me: int, on_github: bool, now: datetime) -> Members:
    """本人 `me` と、今の一覧のメンバー。`on_github` は Issue の管理先が GitHub か（一覧は GitHub の利用者 ID しか持たない）。"""
    try:
        if not on_github:
            raise _Unusable("管理先が GitHub でない")
        ids, unlinked = _parsed_members(_read_trusted(), now)
    except _Unusable as exc:
        return Members(me, fault=f"チームのメンバーの一覧を使えないので、本人のほかの人をすべて他人として扱う: {exc}")
    return Members(me, ids, None, unlinked)
