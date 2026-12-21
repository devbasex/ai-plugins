"""守りの検査の、作った物の場面: コードの中の宛て先と繰り返しを、設計の表と比べる。

見るのは、コードに書かれた URL・待ちの秒・終わらない繰り返しだけである。組み立てた宛て先と、変数で渡す待ちの秒は見つけられない。
待ちと繰り返しは、同じファイルに自分の手元でない宛て先があるときだけ見る（画面の動きのタイマーを要求と取り違えない）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional
from urllib.parse import urlsplit

from ndf.domains.safety import judge
from ndf.domains.safety.judge import Found, Row

_URL = re.compile(r"https?://[^\s'\"`<>)\\]+", re.IGNORECASE)
_HOST = re.compile(r"[a-z0-9.:-]+")
_LAST_NUMBER = re.compile(r"(?:^|,)\s*(\d*\.?\d+)\s*,?\s*$")


class Source(NamedTuple):
    """コードのファイル 1 つ。"""

    name: str
    suffix: str
    text: str


def read_sources(table: Row, top: Path) -> list[Source]:
    """`top`（ファイルかディレクトリ）の下のコード。読めないファイルは `OSError` で止まる（見落としを「通す」にしない）。"""
    code = table["code"]
    paths = [top] if top.is_file() else sorted(_files_under(top, code["skip_dirs"]))
    base = top.parent if top.is_file() else top
    comment = re.compile(code["comment"], re.MULTILINE)
    return [
        Source(
            str(path.relative_to(base)),
            path.suffix,
            comment.sub("", path.read_text(encoding="utf-8", errors="replace")),
        )
        for path in paths
        if path.suffix in code["suffixes"]
    ]


def _raise_unreadable(error: OSError) -> None:
    raise error


def _files_under(top: Path, skip: list[str]) -> Iterator[Path]:
    for here, dirs, names in os.walk(top, onerror=_raise_unreadable):
        dirs[:] = [name for name in dirs if name not in skip]
        yield from (Path(here, name) for name in names)


def _host(url: str) -> Optional[str]:
    """URL のホスト。変数で組み立てたものと、読めないものは None。"""
    try:
        host = urlsplit(url.rstrip(".,;")).hostname
    except ValueError:  # noqa: NDF401 ファイル: コードに書かれた URL の形をしていない文字列は宛て先でない
        return None
    return host if host is not None and _HOST.fullmatch(host) else None


def hosts(table: Row, source: Source) -> list[str]:
    """コードに書かれた、自分の手元でない宛て先（書かれた順）。"""
    ignored = {*table["local_hosts"], *table["code"]["ignored_hosts"]}
    named = (_host(url) for url in _URL.findall(source.text))
    return list(dict.fromkeys(host for host in named if host is not None and host not in ignored))


def _call_arguments(text: str, start: int) -> str:
    """`start`（開きの括弧の次）から、対になる閉じの括弧までの文字列。"""
    depth = 1
    for at in range(start, len(text)):
        depth += (text[at] == "(") - (text[at] == ")")
        if depth == 0:
            return text[start:at]
    return ""


def shortest_wait(table: Row, source: Source) -> Optional[float]:
    """コードに数で書かれた一番短い待ちの秒。0 秒の待ちは、待ちと数えない。"""
    found = []
    for wait in table["code"]["waits"]:
        if source.suffix not in wait["suffixes"]:
            continue
        for call in re.finditer(rf"\b{re.escape(wait['call'])}\s*\(", source.text):
            number = _LAST_NUMBER.search(_call_arguments(source.text, call.end()))
            if number is not None and float(number[1]) > 0:
                found.append(float(number[1]) * wait["seconds"])
    return min(found, default=None)


def _pace_found(table: Row, own: Mapping[str, Row], destination: Row, where: str, wait: float) -> Optional[Found]:
    """設計の表より短い待ち。上限にも当たれば上限の結果を、当たらなければ表との違いを返す。"""
    if wait >= destination["interval_seconds"]:
        return None
    given = judge.spaced(destination, wait)
    row = next(one for one in table["limits"] if one["field"] == "interval_seconds")
    differs = own["faster_than_plan"]
    return judge.limit_found(row, given, where) or judge.finding(differs, differs["level"], where, wait, destination["interval_seconds"])


def check_code(table: Row, plan: Row, sources: list[Source]) -> list[Found]:
    """コードの宛て先・待ち・繰り返しを、設計の表 `plan` と比べる。"""
    code = table["code"]
    own: dict[str, Any] = {row["id"]: row for row in code["rules"]}
    planned = {one["host"]: one for one in plan["destinations"]}
    found: list[Found] = []
    undeclared: dict[str, None] = {}
    for source in sources:
        named = hosts(table, source)
        if not named:
            continue
        undeclared.update(dict.fromkeys(host for host in named if host not in planned))
        wait = shortest_wait(table, source)
        if wait is not None:
            paces = (_pace_found(table, own, planned[host], f"{source.name}（{host}）", wait) for host in named if host in planned)
            found += [one for one in paces if one is not None]
        if re.search(code["endless_loop"], source.text) and not re.search(code["any_wait"], source.text):
            found.append(
                judge.finding(
                    own["loop_without_wait"],
                    own["loop_without_wait"]["level"],
                    source.name,
                )
            )
    return [judge.finding(own["undeclared_destination"], own["undeclared_destination"]["level"], host) for host in undeclared] + found
