"""守りの検査の、作った物の場面: コードの中の宛て先と繰り返しを、設計の表と比べる。

見るのは、コードに書かれた URL・待ちの秒・終わらない繰り返しだけである。変数は、文字か数を 1 通りだけ入れた名前なら値で読み、
読み切れなければ断定せずに「気をつける」にする。コードの外から URL を丸ごと受け取る宛て先は見つけられない。
待ちは同じファイルに、繰り返しは同じファイルか読み込む先のファイルに、自分の手元でない宛て先があるときだけ見る（画面の動きの
タイマーを要求と取り違えない）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional
from urllib.parse import urlsplit

from ndf.domains.safety import judge
from ndf.domains.safety.judge import Found, Row

_URL = re.compile(r"https?://[^\s'\"`<>)\\]+", re.IGNORECASE)
_HOST = re.compile(r"[a-z0-9.:-]+")
# `"https://" + shop` と `"https://" . $shop`（文字列の `.length` などは除く）
_JOINED = re.compile(r"https?://[\"'`]\s*(?:\+|\.(?!\w))\s*([\w.$]+)", re.IGNORECASE)
_AUTHORITY = re.compile(r"(?<=://)(?:[$#]?\{[^{}]*\}|[^/?#])*")
# URL の中の、変数の値が入る所
_HOLE = re.compile(r"[$#]?\{([^{}]*)\}|\$(\w+)|%s")
_NAME = re.compile(r"\$?(?:\w+\.)*(\w+)")
_ASSIGNED = re.compile(r"\b(\w+)\s*(?::[^=\n]{0,40})?([-+*/]?)=(?![=>])\s*([^;\n]*)")
_LOOPED = re.compile(r"\bfor\s*\(?\s*(?:const\s+|let\s+|var\s+)?(\w+)\s+(?:in|of)\b")
_LITERAL = re.compile(r"(?:([\"'`])(?P<text>[^\"'`]*)\1|(?P<number>\d[\d_]*\.?\d*|\.\d+))\s*(?:(?:#|//).*)?")
_NUMBER = re.compile(r"\d[\d_]*\.?\d*|\.\d+")

Lookup = Callable[[str], Optional[str]]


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


def _given_values(text: str) -> dict[str, set[Optional[str]]]:
    """名前ごとの、入れている値の全部。文字と数のほか（計算・関数の結果・繰り返しの変数）は None。"""
    values: dict[str, set[Optional[str]]] = {}
    for name, changed, given in _ASSIGNED.findall(text):
        literal = None if changed else _LITERAL.fullmatch(given.strip())
        values.setdefault(name, set()).add(literal and (literal["text"] or literal["number"]))
    for name in _LOOPED.findall(text):
        values.setdefault(name, set()).add(None)
    return values


def lookups(sources: list[Source]) -> dict[str, Lookup]:
    """ファイルごとの、変数の値の引き方。値が 1 通りに決まる名前だけを返し、同じファイルの値を先に使う。"""
    owns = {source.name: _given_values(source.text) for source in sources}
    everyone: dict[str, set[Optional[str]]] = {}
    for own in owns.values():
        for name, values in own.items():
            everyone.setdefault(name, set()).update(values)

    def lookup_in(own: dict[str, set[Optional[str]]]) -> Lookup:
        def lookup(expression: str) -> Optional[str]:
            name = _NAME.fullmatch(expression.strip())
            if name is None or name[1] not in everyone:
                return None
            values = own[name[1]] if name[1] in own else everyone[name[1]]
            return next(iter(values)) if len(values) == 1 else None

        return lookup

    return {name: lookup_in(own) for name, own in owns.items()}


def _named_host(url: str, lookup: Lookup) -> Optional[str]:
    """URL のホスト。変数の値を読み切れなければ、変数のままの形で、組み立てた宛て先と分かるように返す（設計の表のどの宛て先とも合わない）。"""

    def filled(hole: re.Match[str]) -> str:
        name = hole[1] or hole[2]
        return (name and lookup(name)) or hole[0]

    url = _AUTHORITY.sub(lambda authority: _HOLE.sub(filled, authority[0]), url, count=1)
    host = _host(url)
    authority = _AUTHORITY.search(url)
    if host is None and authority is not None and re.search(r"[{$]|%s", authority[0]):
        return f"{authority[0]}（変数で組み立てた宛て先）"
    return host


def hosts(table: Row, source: Source, lookup: Lookup) -> list[str]:
    """コードに書かれた、自分の手元でない宛て先。人が押すだけのリンクは数えない。"""
    ignored = {*table["local_hosts"], *table["code"]["ignored_hosts"]}
    text = re.sub(table["code"]["link"], r"\1", source.text, flags=re.IGNORECASE)
    urls = [*_URL.findall(text), *(f"https://{{{name}}}" for name in _JOINED.findall(text))]
    named = (_named_host(url, lookup) for url in urls)
    return list(dict.fromkeys(host for host in named if host is not None and host not in ignored))


def _loaded(table: Row, sources: list[Source]) -> dict[str, set[str]]:
    """ファイルごとの、読み込む先のファイル（先の先も含む）。同じ HTML が読み込むファイルどうしは、互いに使えると見なす。"""
    line = re.compile(table["code"]["import"], re.MULTILINE)
    by_stem: dict[str, set[str]] = {}
    for one in sources:
        by_stem.setdefault(Path(one.name).stem, set()).add(one.name)
    loads: dict[str, set[str]] = {}
    for one in sources:
        used = set(re.findall(r"[\w-]+", " ".join(line.findall(one.text))))
        loads[one.name] = {name for word in used & by_stem.keys() for name in by_stem[word]}
    for page in (one.name for one in sources if one.suffix == ".html"):
        for name in tuple(loads[page]):
            loads[name] |= loads[page]
    reached: dict[str, set[str]] = {}
    for start in loads:
        seen, rest = {start}, [start]
        while rest:
            new = loads[rest.pop()] - seen
            seen |= new
            rest += new
        reached[start] = seen
    return reached


def _call_arguments(text: str, start: int) -> str:
    """`start`（開きの括弧の次）から、対になる閉じの括弧までの文字列。"""
    depth = 1
    for at in range(start, len(text)):
        depth += (text[at] == "(") - (text[at] == ")")
        if depth == 0:
            return text[start:at]
    return ""


def _last_argument(arguments: str) -> str:
    """最後の引数。括弧の中のカンマでは分けない。"""
    depth, start = 0, 0
    arguments = arguments.strip().removesuffix(",")
    for at, letter in enumerate(arguments):
        depth += (letter in "([{") - (letter in ")]}")
        if letter == "," and depth == 0:
            start = at + 1
    return arguments[start:].strip()


def _product(expression: str, lookup: Lookup) -> Optional[float]:
    """数・値の決まる名前と、その掛け算の値。読み切れなければ None。"""
    product = 1.0
    for factor in expression.split("*"):
        text = factor.strip()
        value = text if _NUMBER.fullmatch(text) else lookup(text)
        if value is None or not _NUMBER.fullmatch(value):
            return None
        product *= float(value)
    return product


def wait_seconds(table: Row, source: Source, lookup: Lookup) -> list[Optional[float]]:
    """コードにある待ちの秒。読み切れない待ちは None。0 秒の待ちは、待ちと数えない。"""
    found: list[Optional[float]] = []
    for wait in table["code"]["waits"]:
        if source.suffix not in wait["suffixes"]:
            continue
        for call in re.finditer(rf"\b{re.escape(wait['call'])}\s*\(", source.text):
            argument = _last_argument(_call_arguments(source.text, call.end()))
            number = _product(argument, lookup)
            if argument and number != 0:
                found.append(None if number is None else number * wait["seconds"])
    return found


def _pace_found(table: Row, own: Mapping[str, Row], destination: Row, where: str, wait: float) -> Optional[Found]:
    """設計の表より短い待ち。上限にも当たれば上限の結果を、当たらなければ表との違いを返す。"""
    if wait >= destination["interval_seconds"]:
        return None
    given = judge.spaced(destination, wait)
    row = next(one for one in table["limits"] if one["field"] == "interval_seconds")
    differs = own["faster_than_plan"]
    return judge.limit_found(row, given, where) or judge.finding(differs, differs["level"], where, wait, destination["interval_seconds"])


def _care(own: Mapping[str, Row], rule: str, where: str) -> Found:
    """決まり `rule` の、段階を決まりのままにした結果。"""
    return judge.finding(own[rule], own[rule]["level"], where)


def _waits_found(table: Row, own: Mapping[str, Row], source: Source, lookup: Lookup, used: list[Row]) -> list[Found]:
    """ファイルの待ちを、使っている設計の表の宛て先 `used` と比べた結果。いちばん短い待ちで比べ、読み切れない待ちは「気をつける」にする。"""
    if not used:
        return []
    pauses = wait_seconds(table, source, lookup)
    shortest = min((one for one in pauses if one is not None), default=None)
    paces = () if shortest is None else (_pace_found(table, own, one, f"{source.name}（{one['host']}）", shortest) for one in used)
    unreadable = [_care(own, "unreadable_wait", source.name)] if None in pauses else []
    return [*(one for one in paces if one is not None), *unreadable]


def check_code(table: Row, plan: Row, sources: list[Source]) -> list[Found]:
    """コードの宛て先・待ち・繰り返しを、設計の表 `plan` と比べる。"""
    code = table["code"]
    own: dict[str, Any] = {row["id"]: row for row in code["rules"]}
    planned = {one["host"]: one for one in plan["destinations"]}
    lookup = lookups(sources)
    named = {source.name: hosts(table, source, lookup[source.name]) for source in sources}
    loaded = _loaded(table, sources)
    undeclared = dict.fromkeys(host for one in named.values() for host in one if host not in planned)
    found = [_care(own, "undeclared_destination", host) for host in undeclared]
    for source in sources:
        if not any(named[name] for name in loaded[source.name]):
            continue
        used = [planned[host] for host in named[source.name] if host in planned]
        found += _waits_found(table, own, source, lookup[source.name], used)
        if re.search(code["endless_loop"], source.text) and not re.search(code["any_wait"], source.text):
            found.append(_care(own, "loop_without_wait", source.name))
    return found
