"""Renovate の CLI が今のバージョンしか返さない依存（Actions・git の参照・サブモジュール）の新しいバージョンを、`gh` の認証と `git ls-remote` で調べる（#7716。決定 4）。

CLI には GitHub のトークンを渡さないので、GitHub からバージョンを引く依存はここで調べる。

| 今の書き方 | 探すもの |
| --- | --- |
| 数字のバージョンのタグ（`v4`・`v4.1.2`） | 同じ書き方で、より新しいタグ |
| コミット | ブランチの先頭。GitHub なら、待つ日数を過ぎた最も新しいコミットで、今のコミットを含むもの |
| ブランチの名前だけ | 探さない（いつも先頭を使っていて、上げるバージョンが無い） |
"""

from __future__ import annotations

import bisect
import functools
from collections.abc import Mapping
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, NamedTuple, Optional
from urllib.parse import quote

from ndf.adapters.git import TAGS, Git
from ndf.adapters.git_parse import repo_of_url
from ndf.adapters.git_remote import remote_refs
from ndf.adapters.github import GitHub
from ndf.domains.queue.dependency_version import Numbered, read_numbered


class Pin(NamedTuple):
    """今のバージョンの書き方。`url` は取得元、`tag` は数字のバージョンのタグ、`commit` はコミット、`branch` は見るブランチ（無ければ既定のブランチ）。"""

    url: str
    tag: Optional[str] = None
    commit: Optional[str] = None
    branch: Optional[str] = None


class Release(NamedTuple):
    """新しいバージョン 1 つ。`published` は公開日時（読めなければ None）。"""

    version: str
    published: Optional[datetime]


class Note(NamedTuple):
    """GitHub のリリース 1 件。`published` は公開日時（下書きかプレリリースなら None）。"""

    tag: str
    text: str
    published: Optional[datetime]


class Answer(NamedTuple):
    """調べた結果。`release` は今のバージョンより新しいバージョン（公開日時を読めれば、待つ時間を過ぎた最も新しいもの。無ければ None）、`latest` は最も新しいバージョンの公開日時
    （新しいバージョンが無ければ今のバージョンのもの。読めなければ None）。"""

    release: Optional[Release] = None
    latest: Optional[datetime] = None


class Asked(NamedTuple):
    """調べる条件。`wait` は公開から待つ時間、`now` は今。"""

    wait: timedelta
    now: datetime


def read_time(text: str) -> datetime:
    """ISO 8601 の日時（UTC の `Z` を含む）。"""
    return datetime.fromisoformat(text)


def find_newer_release(pin: Pin, asked: Asked, git: Git, hub: GitHub) -> Answer:
    """今のバージョンより新しいバージョンを探す。読めなければ `GitError` か `GitHubError`。"""
    slug = repo_of_url(pin.url)
    source = hub.of_repo(slug) if slug else None
    now = read_numbered(pin.tag) if pin.tag else None
    if now is not None:
        later = _later_tags(pin.url, now, git)
        if source is None:
            return Answer(Release(later[0], None) if later else None)
        return _dated_tags(later, asked, source) if later else Answer(latest=_commit_time(source, str(pin.tag)))
    if pin.commit is None:
        return Answer()
    if source is None:
        return _newer_remote_head(pin, pin.commit, git)
    return _newer_commit(source, pin, pin.commit, asked)


def _later_tags(url: str, now: Numbered, git: Git) -> list[str]:
    """取得元のタグのうち、今のバージョンと同じ書き方で、より新しいもの（新しい順）。"""
    names = (name.removeprefix(TAGS) for name in remote_refs(git, url, tags_only=True))
    tags = {tag: found for tag in names if (found := read_numbered(tag))}
    # `v4` のような大きなバージョンだけの書き方は、同じ桁の数のタグとだけ比べる
    later = [
        tag
        for tag, found in tags.items()
        if found.family == now.family and len(found.numbers) == len(now.numbers) and found.numbers > now.numbers
    ]
    return sorted(later, key=lambda tag: tags[tag].numbers, reverse=True)


def _dated_tags(tags: list[str], asked: Asked, hub: GitHub) -> Answer:
    notes = {note.tag: note for note in read_notes(hub)}
    stable = [tag for tag in tags if tag not in notes or notes[tag].published]

    @functools.cache
    def published(tag: str) -> datetime:
        # リリースの無いタグは、コミットの日時を公開日時とみなす
        return (notes[tag].published if tag in notes else None) or _commit_time(hub, tag)

    # 1 日に何度も出る依存でも読む回数を抑えるため、新しい順のタグを二分して、待つ時間を過ぎた最初のものを探す
    at = bisect.bisect_left(stable, True, key=lambda tag: asked.now - published(tag) >= asked.wait)
    aged = Release(stable[at], published(stable[at])) if at < len(stable) else None
    return Answer(aged, published(stable[0]) if stable else None)


def read_notes(hub: GitHub) -> list[Note]:
    """リポジトリの直近 100 件のリリース（新しい順）。"""
    rows = (SimpleNamespace(**row) for row in hub.rest("GET", f"/repos/{hub.repo}/releases", params={"per_page": 100}))
    return [
        Note(row.tag_name, row.body or "", None if row.draft or row.prerelease else read_time(row.published_at))  # noqa: NDF501 ネットワーク: 本文の無いリリースは null
        for row in rows
    ]


def _commit_time(hub: GitHub, ref: str) -> datetime:
    return _committed_at(hub.rest("GET", "/".join(("/repos", hub.repo, "commits", quote(ref, safe="")))))


def _committed_at(commit: Mapping[str, Any]) -> datetime:
    return read_time(commit["commit"]["committer"]["date"])


def _newer_commit(hub: GitHub, pin: Pin, now: str, asked: Asked) -> Answer:
    until = {"until": (asked.now - asked.wait).isoformat()} if asked.wait else {}
    branch = {"sha": pin.branch} if pin.branch else {}
    rows = hub.rest("GET", f"/repos/{hub.repo}/commits", params={"per_page": 1, **until, **branch})
    if not rows:
        return Answer()
    head, published = rows[0]["sha"], _committed_at(rows[0])
    # 今のコミットを含まない先頭（別のブランチ・今より古いコミット）へは上げない
    is_newer = not head.startswith(now) and hub.compare_contains(now, head)
    return Answer(Release(head, published) if is_newer else None, published)


def _newer_remote_head(pin: Pin, now: str, git: Git) -> Answer:
    ref = f"refs/heads/{pin.branch}" if pin.branch else "HEAD"
    head = remote_refs(git, pin.url, ref).get(ref)
    return Answer() if head is None or head.startswith(now) else Answer(Release(head, None))
