"""棚卸しが拾った PR のうち、依存の更新の PR の扱いを、AI を呼ばずに規則で決める（#8175）。

| 依存の更新の PR（外部サービスが出したもの） | 扱い |
| --- | --- |
| 同じファイルの同じ依存を更新する PR がほかに無く、更新の前の値が今のブランチに残る | そのまま進める |
| 依存の名前と変えるファイルの組が同じ PR が 2 件以上あり、すべて棚卸しが扱える | 新しいバージョンのものを上の行と同じ条件で進め、ほかを閉じる |
| 下書き・名前かバージョンかファイルを読めない・変えるファイルの一部だけが重なる・どちらが新しいか決まらない | 決めない（AI に渡す） |

依存の名前は変えるファイルに書かれないことがあるので（Renovate の独自の読み取り）、名前とバージョンは PR の本文から、更新の前の値は差分の
変更前の行から読む。CI の失敗は条件に入れない。計画が PR の中で直す。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters.github import GitHub
from ndf.adapters.github_pulls import text_of
from ndf.adapters.github_queue import contents_text
from ndf.domains.queue import dependency_services
from ndf.domains.queue.dependency_version import read_numbered
from ndf.domains.queue.stocktake_pulls import CLOSE, PROCEED, Board

# Dependabot の本文の 1 行: `Bumps [名前](URL) from 前 to 後.`（まとめた更新の本文はこの形にならない）
_BUMPS = re.compile(r"Bumps (?:\[(?P<linked>[^\]]+)\]\([^)]*\)|(?P<plain>\S+)) from (?P<before>\S+) to (?P<after>\S+?)\.?")
# Renovate の本文の表の見出しと、セルの中の名前・バージョン
_PACKAGE, _CHANGE = "Package", "Change"
_NAME = re.compile(r"\[(?P<linked>[^\]]+)\]|(?P<plain>\S+)")
_VERSIONS = re.compile(r"`(?P<before>[^`]+)`\s*(?:->|→)\s*`(?P<after>[^`]+)`")


class Update(NamedTuple):
    """1 つの依存の更新。"""

    name: str
    before: str
    after: str


class _Look(NamedTuple):
    """外部サービスの PR 1 件。`update` は本文から読んだ更新（読めなければ None）、`changes` は変えるファイルの REST の行。"""

    row: Mapping[str, Any]
    update: Optional[Update]
    changes: Sequence[Mapping[str, Any]]

    @property
    def base(self) -> str:
        return str(self.row["base"]["ref"])

    @property
    def files(self) -> frozenset[str]:
        return frozenset(c["filename"] for c in self.changes)


def _bumped(body: str) -> Optional[Update]:
    found = [m for line in body.splitlines() if (m := _BUMPS.fullmatch(line.strip()))]
    return Update(_linked_name(found[0]), found[0]["before"], found[0]["after"]) if len(found) == 1 else None


def _linked_name(found: re.Match[str]) -> str:
    return (found["linked"] or found["plain"]).strip("`")


def _tabled(body: str) -> Optional[Update]:
    """表のすべての行が、同じ 1 つの更新を書いているときだけ読む。"""
    found: set[Optional[Update]] = set()
    header: list[str] = []
    for line in body.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.lstrip().startswith("|") else []
        if not cells or not header:
            header = cells
        elif {_PACKAGE, _CHANGE} <= set(header) and not all(re.fullmatch(r":?-+:?", c) for c in cells):
            found.add(_row_update(dict(zip(header, cells, strict=False))))
    return found.pop() if len(found) == 1 else None


def _row_update(cells: Mapping[str, str]) -> Optional[Update]:
    if not {_PACKAGE, _CHANGE} <= set(cells):  # 見出しより短い行
        return None
    name, versions = _NAME.match(cells[_PACKAGE]), _VERSIONS.search(cells[_CHANGE])
    return None if name is None or versions is None else Update(_linked_name(name), versions["before"], versions["after"])


_READERS = {dependency_services.DEPENDABOT: _bumped, dependency_services.RENOVATE: _tabled}


def _read_update(row: Mapping[str, Any], repo: str) -> Optional[Update]:
    """外部サービスの PR の本文が書いている更新。読めないか、2 つ以上の依存をまとめていれば None。"""
    service = dependency_services.service_of(row, repo)
    return None if service is None or service.name not in _READERS else _READERS[service.name](text_of(row["body"]))


def _latest_pull(numbers: Sequence[int], looks: Mapping[int, _Look]) -> Optional[int]:
    """更新の後のバージョンが最も新しい PR。比べられないか、同じバージョンなら None。"""
    if len(numbers) == 1:
        return numbers[0]
    read = {n: read_numbered(looks[n].update.after) for n in numbers}  # type: ignore[union-attr]
    versions = {n: v for n, v in read.items() if v is not None}
    if len(versions) < len(read) or len({v.family for v in versions.values()}) > 1:
        return None
    first, second = sorted(versions, key=lambda n: versions[n].numbers, reverse=True)[:2]
    return None if versions[first].numbers == versions[second].numbers else first


def _has_version(lines: Sequence[str], sign: str, version: str) -> bool:
    """差分の `sign` の行に `version` があるか（`1.2.3` を `11.2.3` や `1.2.34` と読まない）。"""
    wanted = re.compile(rf"(?<![\d.]){re.escape(version)}(?![\w.])")
    return any(line.startswith(sign) and wanted.search(line[1:]) for line in lines)


def _touched_hunks(patch: str, version: str) -> list[list[str]]:
    """差分のまとまりのうち、`version` を含む行を消すもの。"""
    hunks = [h.split("\n")[1:] for h in re.split(r"^(?=@@ )", patch, flags=re.MULTILINE) if h]
    return [h for h in hunks if _has_version(h, "-", version)]


def _is_kept(hunk: Sequence[str], now: str) -> bool:
    """差分のまとまりの変更前の行が、今のファイル `now` にそのまま残っているか。"""
    old = "\n".join(line[1:] for line in hunk if line[:1] in (" ", "-"))
    return f"\n{old}\n" in f"\n{now}\n"


def _is_from_now(hub: GitHub, look: _Look) -> bool:
    """更新の前の値が、マージ先のブランチの今の値と同じか: 前の値を後の値へ変える差分の、変更前の行がそのまま残っている。"""
    update, is_found = look.update, False
    for change in look.changes:
        if update is None or "patch" not in change:  # 大きいファイルの差分を GitHub は返さない
            return False
        touched = _touched_hunks(change["patch"], update.before)
        if not touched:
            continue
        now = contents_text(hub, hub.repo, change["filename"], look.base)
        if now is None or not all(_is_kept(h, now) and _has_version(h, "+", update.after) for h in touched):
            return False
        is_found = True
    return is_found


def _is_shared(numbers: Sequence[int], looks: Mapping[int, _Look]) -> bool:
    """`numbers`（名前とファイルの組が同じ PR）のほかに、同じファイルの同じ依存を更新する PR か、何を更新するかを読めない PR があるか。"""
    mine = looks[numbers[0]]
    others = [look for n, look in looks.items() if n not in numbers and look.base == mine.base and look.files & mine.files]
    return any(o.update is None or o.update.name == mine.update.name for o in others)  # type: ignore[union-attr]


def _reason(look: _Look, newest: Optional[int] = None) -> str:
    """定型の理由。名前とファイルは、PR へのコメントで通知や参照にならないようコードにする。"""
    name, before, after = look.update  # type: ignore[misc]
    said = f"依存の更新: `{name}` を `{before}` から `{after}` へ（変えるファイル: {'・'.join(f'`{f}`' for f in sorted(look.files))}）"
    return said if newest is None else f"{said}。同じ依存を新しいバージョンへ更新する #{newest} がある"


def _rule_answer(number: int, look: _Look, newest: int) -> dict[str, Any]:
    """扱いを決める回答（`stocktake_pulls.SCHEMA`）の 1 件。"""
    is_old = number != newest
    return {
        "pr": number, "action": CLOSE if is_old else PROCEED, "reason": _reason(look, newest if is_old else None),
        "issue": None, "issue_title": None, "issue_body": None, "evidence": f"#{newest}" if is_old else None,
    }  # fmt: skip


def _pull_to_proceed(hub: GitHub, board: Board, numbers: Sequence[int], looks: Mapping[int, _Look]) -> Optional[int]:
    """`numbers`（名前とファイルの組が同じ PR）のうち、規則で進める PR。規則で決まらなければ None。"""
    newest = _latest_pull(numbers, looks)
    if newest is None or not all(n in board.pulls for n in numbers) or _is_shared(numbers, looks):
        return None
    return newest if not looks[newest].row["draft"] and _is_from_now(hub, looks[newest]) else None


def decide_by_rule(hub: GitHub, board: Board) -> list[dict[str, Any]]:
    """規則で決まった PR の扱い。決まらない PR は入れない。"""
    updates = {n: _read_update(row, hub.repo) for n, row in board.updates.items()}
    if not any(updates[n] for n in updates if n in board.pulls):
        return []
    files = f"/repos/{hub.repo}/pulls/{{}}/files"
    looks = {n: _Look(row, updates[n], hub.pages(files.format(n))) for n, row in board.updates.items()}
    groups: dict[tuple[str, str, frozenset[str]], list[int]] = {}
    for number, look in looks.items():
        if look.update is not None:
            groups.setdefault((look.base, look.update.name, look.files), []).append(number)
    decided = []
    for numbers in groups.values():
        newest = _pull_to_proceed(hub, board, numbers, looks)
        if newest is not None:
            decided += [_rule_answer(n, looks[n], newest) for n in numbers]
    return decided
