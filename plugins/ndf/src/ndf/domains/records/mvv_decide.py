"""MVV の設定と本文から、状態（承認済み・未承認・食い違い）と項目の一覧を決める（純粋な関数。N8b・#2603）。"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from pathlib import PurePosixPath
from typing import Any, Optional

from ndf.contracts import facts
from ndf.domains.records import files
from ndf.domains.records import mvv_material_decide as mm


# 本文の `## <名前>` の見出しと、Value のセクションの行頭の番号
_H2 = re.compile(r"^##[ \t]+(.+?)[ \t\r]*$", re.MULTILINE)
_NUMBERED = re.compile(r"^([0-9]+)\.[ \t]", re.MULTILINE)
# 項目を拾う本文のセクション
MISSION, VISION, VALUE, REDLINES = "Mission", "Vision", "Value", "必ず人の承認が要る操作"


class MvvError(ValueError):
    """MVV の設定・本文が読めないか壊れている。"""


def latest(decl: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    """設定の現行のバージョンの記録（versions の最後）。無ければ None。"""
    versions = decl.get("versions")
    if isinstance(versions, list) and versions and isinstance(versions[-1], Mapping):
        return versions[-1]
    return None


def current_version(decl: Mapping[str, Any]) -> Optional[int]:
    """設定の現行のバージョン（versions の最後の version）。無ければ None。"""
    last = latest(decl)
    v = last.get("version") if last is not None else None
    return v if isinstance(v, int) else None


class State:
    """MVV の状態の語（承認ゲートの検査 1 の `MvvFacts.status` と同じ綴り）。"""

    APPROVED = "approved"
    MISMATCH = "mismatch"
    UNAPPROVED = "unapproved"
    ABSENT = "absent"
    UNREADABLE = "unreadable"


def status(decl: Optional[Mapping[str, Any]], body_sha256: Optional[str]) -> str:
    """設定と本文の sha256 から MVV の状態を決める（設定が無ければ absent、本文が承認の記録と違えば mismatch）。"""
    if decl is None:
        return State.ABSENT
    last = latest(decl)
    if last is None or not isinstance(last.get("sha256"), str):
        return State.UNAPPROVED
    if body_sha256 is None:
        return State.UNREADABLE
    return State.APPROVED if last["sha256"] == body_sha256 else State.MISMATCH


def approved_form(decl: Optional[Mapping[str, Any]], body: bytes) -> bytes:
    """本文のバイト列を、承認の記録の sha256 と合う改行の形にして返す（合う形が無ければ元のまま）。

    `core.autocrlf`・`eol=crlf` は作業場所と Git の blob で改行だけを変えるので、どちらで承認した記録も、どちらのバイト列
    からも同じに判定する。改行のほかの違いは合う形が無いので `mismatch` のまま残る。
    """
    last = latest(decl) if decl is not None else None
    approved = last.get("sha256") if last is not None else None
    lf = body.replace(b"\r\n", b"\n")
    for form in (body, lf, lf.replace(b"\n", b"\r\n")):
        if hashlib.sha256(form).hexdigest() == approved:
            return form
    return body


def body_path(decl: Mapping[str, Any]) -> str:
    """本文のパス（リポジトリの根からの POSIX のパス）。設定の `body`（文字列でなければ既定）を設定のディレクトリから解く。

    絶対パス・`..` を含む値・空は `MvvError`。
    """
    held = decl.get("body")
    body = held if isinstance(held, str) else facts.value("ndf-files", "mvv-body", "path")
    path = PurePosixPath(body)
    if not body or path.is_absolute() or ".." in path.parts:
        raise MvvError(f"MVV の設定の body は設定のディレクトリの中の相対パスにする: {body!r}")
    return str(PurePosixPath(files.relpath("mvv")).parent / path)


def _section_items(name: str, text: str) -> list[str]:
    if name in (MISSION, VISION):
        return [name]
    if name == VALUE:
        return [f"{VALUE} {no}" for no in _NUMBERED.findall(text)]
    return list(mm.redlines(text)) if name == REDLINES else []


def items_of(body: str, principles: str) -> tuple[str, ...]:
    """MVV の本文と共通原則の本文に実在する項目（`Mission`・`Value 1`・`P1`・`C3` など）。重ねずに出た順。"""
    heads = list(_H2.finditer(body))
    ends = [h.start() for h in heads[1:]] + [len(body)]
    got = [i for h, end in zip(heads, ends, strict=True) for i in _section_items(h.group(1), body[h.end() : end])]
    return tuple(dict.fromkeys([*got, *mm.redlines(principles)]))
