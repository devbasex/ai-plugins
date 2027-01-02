"""`ndf supervisor` が、同じテーマの同じファイルを変えそうな Issue を同時に始めないための見分け（#7242）。

ファイルは次の 2 つから知り、計画の `theme_files` に残す。文書（`.md`）は、分割の見積もり（`run.split`）と同じく数えない。

- 本文に書かれたパス（`named_files`）
- 先に始めた Issue の作業場所で変わっているファイル（`run_files`）

どちらの Issue のファイルも分かれば、重なるかで決める。片方でも分からなければ、判断の AI の回答（計画の `theme_clashes`）で決める。AI に問うのは、
本文にパスの無い Issue だけで、同じ Issue は 2 度問わない。それでも分からない組は、同じファイルを変えそうとはみなさずに並べて流す。

待たせる相手は、始めてからまだ終わっていない Issue（`begun_issues`）である。人が止めた Issue と承認を待つ Issue も、変更が作業場所か PR に
残っているので含む。待つのはキューの Issue だけで、流している Issue の続きは止めない。

計画が起票したリファクタリングの Issue（`debt_first`。#7254）は、テーマによらず、流している Issue（`moving_issues`）と同じファイルを触る間は待つ。
止まった Issue と承認を待つ Issue は、いつ終わるか決まらないので、同じテーマのもののほかは待たない。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git_untracked
from ndf.adapters.git import Git, nul_paths
from ndf.core import places
from ndf.domains.queue.shape import (
    AGAIN,
    ANSWERS,
    APPROVALS,
    LAUNCH,
    THEME_CLASHES,
    THEME_FILES,
    THEMES,
    debt_issues,
    escalated_stops,
    fix_of,
    locked_issues,
    repeated_issues,
    unapproved_issues,
)

# 判断の材料の、AI に同じファイルを変えそうな相手を問う Issue の番号の項目
UNKNOWN = "theme_clash_unknown"
# `--status` の `waits` の種類: 同じファイルを変えそうな、同じテーマの先の Issue を待つ
SAME_FILES = "same_files"
_DOC = ".md"
_URL = re.compile(r"https?://[!-~]+")
# `/` のあるパスと、`/` の無いファイルの名前（設定のキーなどと見分けるため、コードの形で書いたソースの名前だけ）
_PATH = re.compile(r"(?<![\w/.:@~-])[\w.@-][\w.@()\[\]-]*/[\w.@()\[\]/-]*\.[A-Za-z]\w{0,9}(?![\w/])", re.ASCII)
_NAME = re.compile(
    r"`([\w.@-]+\.(?:py|[cm]?[jt]sx?|json|ya?ml|toml|s?css|html|sh|sql|go|rs|rb|php|java|kt|swift|vue|svelte|tf))`", re.ASCII
)


def _code_paths(paths: Iterable[str]) -> list[str]:
    return sorted({p.removeprefix("./") for p in paths if not p.endswith(_DOC)})


def named_files(body: Optional[str]) -> list[str]:
    """Issue の本文に書かれたファイルのパスと名前。URL の中のものは数えない。"""
    text = _URL.sub(" ", body or "")  # noqa: NDF501 外部コマンド: 本文の無い Issue を GitHub は null で返す
    return _code_paths([*_PATH.findall(text), *_NAME.findall(text)])


def run_files(records: Iterable[Mapping[str, Any]]) -> dict[int, list[str]]:
    """`ndf run` の記録ごとの、作業場所で変わっているファイル（コミットの前のものも）。作業場所の無いものは入らない。"""
    out: dict[int, list[str]] = {}
    for data in records:  # noqa: NDF201 上限: 同じテーマの始めた Issue の数（作業場所ごとに git を分けて読む）
        tree = data.get("worktree")
        if tree is None or not Path(tree).is_dir():
            continue
        git = Git(Path(tree))
        changed = git.changed_files(f"{data['remote']}/{data['base']}", "HEAD", "--no-renames")
        changed += nul_paths(git.run("diff", "--name-only", "--no-renames", "-z", "HEAD"))
        out[data["issue"]] = _code_paths([*changed, *git_untracked.untracked_files(git)])
    return out


def _lefts(entry: Mapping[str, Any]) -> list[list[int]]:
    """テーマごとの残りの Issue。"""
    return [theme["left"] for theme in entry[THEMES]] if THEMES in entry else []  # 前の形の計画の途中の周には項目が無い


def begun_issues(entry: Mapping[str, Any]) -> set[int]:
    """始めてからまだ終わっていない Issue（流している・ほかのマシンが流している・承認を待つ・止まった）。キューに戻ったものは、これから始めるので除く。"""
    rows = [*entry[APPROVALS], *entry[ANSWERS], *(s for s in entry["stuck"] if s.get("state") != LAUNCH)]
    stopped = {*(r["issue"] for r in rows), *unapproved_issues(entry), *repeated_issues(entry), *escalated_stops(entry)}
    begun = {*entry["running"], *entry[AGAIN], *locked_issues(entry), *stopped}
    return begun - set(entry["queue"])


def moving_issues(entry: Mapping[str, Any]) -> set[int]:
    """流している Issue（続きを起動するものと、ほかのマシンが流しているものを含む）。"""
    return {*entry["running"], *entry[AGAIN], *(a["issue"] for a in entry[ANSWERS]), *locked_issues(entry)}


def _compared_issues(entry: Mapping[str, Any], waiting: Collection[int]) -> set[int]:
    """作業場所の差分を読む、始めた Issue: 待たせる相手がキューにあるテーマの分と、まだ始めていないリファクタリングの Issue `waiting` があれば流している分。"""
    queue, begun = set(entry["queue"]), begun_issues(entry)
    holders = {n for left in _lefts(entry) if queue.intersection(left) for n in begun.intersection(left)}
    return holders | moving_issues(entry) if waiting else holders


def _named_files(rows: Iterable[Mapping[str, Any]], debts: Collection[int]) -> dict[int, list[str]]:
    """Issue ごとの、本文が挙げるファイル。負債の Issue `debts` の本文が測りの設定の保存先として挙げるファイルは、直す所ではないので除く。"""
    settings_file = places.file_relpath("release")
    return {row["number"]: [f for f in row["files"] if row["number"] not in debts or f != settings_file] for row in rows}


def put_files(entry: dict[str, Any], rows: Iterable[Mapping[str, Any]], read: Callable[[list[int]], Mapping[int, list[str]]]) -> None:
    """テーマの残りの Issue のファイルを計画へ書く。`rows` はテーマの行（`themes.theme_row`）、`read` は始めた Issue の作業場所の差分の読み手。
    まだ始めていないリファクタリングの Issue があれば、テーマの無い Issue の分も書く。"""
    debts = debt_issues(entry)
    waiting = debts - moving_issues(entry)
    changed = read(sorted(_compared_issues(entry, waiting)))
    live = {n for left in _lefts(entry) for n in left}
    # 判断の後にキューへ入る Issue も同じ周で見分けるので、開いている Issue のすべてを残す
    named = _named_files((row for row in rows if row["number"] in live or (waiting and row["open"])), debts)
    found = {n: {*files, *(changed[n] if n in changed else ())} for n, files in named.items()}
    entry[THEME_FILES] = [{"issue": n, "files": sorted(files)} for n, files in sorted(found.items()) if files]
    asked = entry[THEME_CLASHES] if THEME_CLASHES in entry else []
    entry[THEME_CLASHES] = [row for row in asked if row["issue"] in live]


def _same_file(one: str, other: str) -> bool:
    """同じファイルを指すか。片方がパスの後ろだけ（`queue/plan.py`・`plan.py`）でも同じとみる。"""
    return one == other or one.endswith(f"/{other}") or other.endswith(f"/{one}")


def same_files(entry: Mapping[str, Any], one: int, other: int) -> bool:
    """2 つの Issue が同じファイルを変えそうか。"""
    files = {row["issue"]: row["files"] for row in entry[THEME_FILES]}
    if one in files and other in files:
        return any(_same_file(a, b) for a in files[one] for b in files[other])
    told = {(row["issue"], n) for row in entry[THEME_CLASHES] for n in row["with"]}
    return (one, other) in told or (other, one) in told


def clash_holders(entry: Mapping[str, Any], number: int, starting: Collection[int] = ()) -> list[int]:
    """Issue `number` を今は始めない相手: 同じテーマの、始めた（`starting` はこの周に始めると決めた）同じファイルを変えそうな Issue。
    リファクタリングの Issue は、違うテーマの流している Issue も相手にする（#7254）。
    デフォルトブランチを直す Issue は、流している Issue がその直しをマージで待つので、待たせない。"""
    if THEME_FILES not in entry or number == fix_of(entry):  # 前の形の計画の途中の周には項目が無い
        return []
    mates = {n for left in _lefts(entry) if number in left for n in left}
    others = {*moving_issues(entry), *starting} if number in debt_issues(entry) else set()
    if not (mates | others) - {number}:  # 相手になりうる Issue が無い
        return []
    return [n for n in sorted((mates & {*begun_issues(entry), *starting} | others) - {number}) if same_files(entry, number, n)]


def clash_material(entry: Mapping[str, Any], issues: Sequence[Mapping[str, Any]]) -> dict[str, list[int]]:
    """判断の材料の、AI に同じファイルを変えそうな相手を問う Issue: ほかにも残りのあるテーマの、本文にパスの無い、まだ問うていないもの。
    本文を読まないと分からないので、材料 `issues` に本文の載ったものだけを問う。"""
    grouped = {n for left in _lefts(entry) if len(left) > 1 for n in left}
    asked = {row["issue"] for row in entry[THEME_CLASHES]}
    unread = [i["number"] for i in issues if i["body"] is not None and not named_files(i["body"])]
    return {UNKNOWN: [n for n in unread if n in grouped - asked]}


def keep_clashes(entry: dict[str, Any], asked: Sequence[int], told: Sequence[Mapping[str, Any]]) -> None:
    """AI に問うた Issue `asked` への回答 `told` を計画に残す。回答に無い Issue は、同じファイルを変えそうな相手が無いものとして残す。"""
    entry[THEME_CLASHES] = [*entry[THEME_CLASHES], *({"issue": n, "with": [t["with"] for t in told if t["issue"] == n]} for n in asked)]
