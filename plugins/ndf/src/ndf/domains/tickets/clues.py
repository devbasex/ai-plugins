"""対象のチケットの抽出条件を決める手がかり（#7179）: このリポジトリで扱ったチケットの番号（見本）と、リポジトリの名前と README の語。

番号は、GitHub の PR の題・本文・ブランチの名前、コミットのメッセージ、手元のブランチの名前から拾う。語は公開してよいリポジトリの側の文だけから
作る。チケットの文から語を作ると、題や本文が設定に写るためである。Redmine は読まない。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import git, github
from ndf.contracts import limits
from ndf.core import places, tracker

LIMIT = "tickets.scan"
_PAGE = 100
# Redmine がコミットのメッセージからチケットへ結び付ける語と、記号だけの番号（`refs #12`）
_KEYWORD = re.compile(r"\b(?:refs?|references|issues?|fix(?:e[sd])?|close[sd]?|resolve[sd]?)\s*:?\s+#([0-9]+)\b", re.IGNORECASE)
_HEADING = re.compile(r"^#\s+(.+?)\s*#*$", re.MULTILINE)
# 見出しを語に分ける形: 英数字の並び・片仮名の並び・漢字の並び
_WORDS = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*[A-Za-z0-9]|[ァ-ヶー]{2,}|[一-鿿]{2,}")
_SPLIT = re.compile(r"[-_.\s]+")


class Clues(NamedTuple):
    """手がかり。`numbers` は扱ったチケットの番号（新しい順。重なり無し）、`names` はリポジトリの名前と README の見出し（全体）、
    `words` はそれを分けた語、`unread` は読めなかったものの理由。"""

    numbers: tuple[int, ...]
    names: tuple[str, ...]
    words: tuple[str, ...]
    unread: tuple[str, ...] = ()


def pull_rows(repo: str) -> list[dict[str, Any]]:
    """GitHub の PR（新しい順に、方針 `tickets.scan` の `count` 件まで）。読めなければ `GitHubError`。"""
    hub = github.GitHub(repo, github.client())
    rows: list[dict[str, Any]] = []
    for page in range(1, int(limits.value(LIMIT, "count")) // _PAGE + 1):
        got = hub.rest("GET", f"/repos/{repo}/pulls", params={"state": "all", "per_page": _PAGE, "page": page})
        rows += got
        if len(got) < _PAGE:
            break
    return rows


def _git_text(main: Path, *args: str) -> str:
    done = git.Git(main).attempt(*args)
    return done.stdout if done.returncode == 0 else ""


def _ref_forms(cfg: tracker.RedmineConfig) -> list[re.Pattern[str]]:
    """本文・メッセージ・ブランチの名前から、チケットの番号と読む形。"""
    forms = [rf"{tracker.TICKET_MARK_FORMS}([0-9]+)\b", rf"(?:^|(?<=[\s/])){re.escape(cfg.branch_prefix)}([0-9]+)(?=[-_\s]|$)"]
    forms += [rf"{re.escape(base)}/issues/([0-9]+)\b" for base in {cfg.url, cfg.endpoint} if base]
    return [re.compile(form, re.MULTILINE) for form in forms]


def ticket_numbers(cfg: tracker.RedmineConfig, texts: Iterable[str], pulls: Iterable[int]) -> tuple[int, ...]:
    """文 `texts` が指すチケットの番号（出た順。重なり無し）。`refs #12` の形は、GitHub の PR の番号 `pulls` と同じなら数えない。"""
    forms, own = _ref_forms(cfg), set(pulls)
    found: dict[int, None] = {}
    for text in texts:
        found.update(dict.fromkeys(int(n) for form in forms for n in form.findall(text)))
        found.update(dict.fromkeys(n for n in map(int, _KEYWORD.findall(text)) if n not in own))
    return tuple(found)


def _pull_mentions(row: Mapping[str, Any]) -> str:
    return "\n".join(str(part) for part in (row["title"], row["body"], row["head"]["ref"]) if part)


def _readme_heading(main: Path) -> Optional[str]:
    """根の README の最初の見出し。無ければ None。"""
    for path in sorted(main.glob("README*")):
        found = _HEADING.search(path.read_text(encoding="utf-8", errors="replace")) if path.is_file() else None
        if found is not None:
            return found[1]
    return None


def plain_name(text: str) -> str:
    """名前どうしを比べるため、大文字と小文字・区切りの違いを除いた形。"""
    return _SPLIT.sub("", text).casefold()


def _repo_words(names: Iterable[str]) -> tuple[str, ...]:
    """リポジトリの名前と見出しを分けた語（2 文字以下の英数字は、ほかの語の一部に当たりやすいので除く）。"""
    parts = [part for name in names for word in _WORDS.findall(name) for part in (word, *_SPLIT.split(word))]
    return tuple(dict.fromkeys(p for p in parts if len(p) > 2 or (len(p) == 2 and not p.isascii())))


def collect_clues(main: Path, cfg: tracker.RedmineConfig) -> Clues:
    """メインディレクトリ `main` のリポジトリの手がかりを集める。PR を読めなければ、理由を残してコミットとブランチだけから集める。"""
    _, repo = places.repo_ids(main)
    pulls: list[dict[str, Any]] = []
    unread: tuple[str, ...] = ()
    try:
        pulls = [] if repo is None else pull_rows(repo)
    except github.GitHubError as exc:
        unread = (f"GitHub の PR を読めないので、コミットとブランチの名前だけから見本を集めた: {exc}",)
    log = _git_text(main, "log", "--format=%B", f"--max-count={int(limits.value(LIMIT, 'count'))}")
    refs = git.Git(main).ref_rows("%(refname:short)", "refs/heads", "refs/remotes").stdout
    texts = [*map(_pull_mentions, pulls), log, refs]
    heading = _readme_heading(main)
    names = (main.name if repo is None else repo.partition("/")[2], *(() if heading is None else (heading,)))
    return Clues(ticket_numbers(cfg, texts, (int(p["number"]) for p in pulls)), names, _repo_words(names), unread)
