"""`ndf supervisor` の外の口（`world.World`）のうち、変更が確かめる環境に届いたかを読む口（判定は `arrival`。#7245）。`World` が継ぐ。

変更のマージのコミットは、行の末尾が指す PR（バージョンの確認の Issue の行）か、本文で行の Issue を指す PR（`Refs`・`Closes`）から読む。
指す PR が無い Issue は、届くのを待つ変更が無いので待たせない。GitHub から読んだ値は `verify.arrival-read` の秒ごとに読み直し、使っている NDF の
バージョンと応答のヘッダーは毎回読む（前のバージョンへ戻したことに、次の周で気づくため）。
"""

from __future__ import annotations

import os
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional

from ndf import identity
from ndf.adapters import git, github
from ndf.contracts import limits
from ndf.core import branch_strategy
from ndf.core import settings as core_settings
from ndf.domains.queue import arrival, verify_plan
from ndf.domains.relay import registry
from ndf.domains.release import forms_decide, gather, names_decide, version_decide
from ndf.domains.run import arrived, destination, release_checks, step_settings, trackers
from ndf.domains.run.issues import referenced_numbers
from ndf.domains.run.outside import Failed

# 入っている NDF（`ndf supervisor` は NDF が上がると新しいバージョンで動き直す）と、中継の会話の呼び名
INSTALLED, CONVERSATION = "入っている NDF", "会話 {}"
# 1 回の GraphQL で引く Issue の数
_SEARCHES = 25
_PULL_FIELDS = "nodes { ... on PullRequest { number state body mergeCommit { oid } } }"
# 変更のマージのコミットから、待っているものを決める関数
Judge = Callable[[Sequence[str]], Optional[arrival.Wait]]


class Change(NamedTuple):
    """行が確かめる変更: 行の末尾が指す PR `pull`。指していなければ、行の Issue `issue` を指す PR。"""

    issue: int
    pull: Optional[int]


class Kept:
    """リポジトリ 1 つの、GitHub から読んだ値。`commits` は変更 → マージのコミット（まだマージされていなければ None）、
    `first` はコミット → 含む最初の Release のバージョン（まだ出ていなければ None）、`latest` は出ている最も新しいバージョン。"""

    def __init__(self) -> None:
        self.at: Optional[datetime] = None
        self.commits: dict[Change, Optional[list[str]]] = {}
        self.first: dict[str, Optional[str]] = {}
        self.latest: Optional[str] = None

    def refresh(self, now: datetime) -> bool:
        """読み直す時期なら、変わりうる値を捨てて真。"""
        if self.at is not None and now - self.at < timedelta(seconds=limits.value(arrived.LIMIT, "interval")):
            return False
        self.at, self.commits = now, {}
        self.first = {c: v for c, v in self.first.items() if v is not None}  # 出た Release は変わらない
        return True


def change_in(row: Mapping[str, Any]) -> Change:
    return Change(int(row["issue"]), release_checks.row_pull(str(row["text"])))


def used_versions(state_dir: Path) -> dict[str, Optional[str]]:
    """入っている NDF と、中継で動いている会話の NDF のバージョン。"""
    found = registry.conversation_versions(state_dir)
    return {INSTALLED: identity.version_of(identity.ROOT), **{CONVERSATION.format(name): v for name, v in found.items()}}


def declared_strategy(main: Path) -> Optional[branch_strategy.Strategy]:
    """リポジトリのブランチ戦略。セクションが無ければ None、壊れていれば `StrategyError`。"""
    return branch_strategy.load(main) if branch_strategy.SECTION in destination.config_in(main) else None


def makes_release(strategy: Optional[branch_strategy.Strategy]) -> bool:
    """GitHub Release を作るリポジトリか（タグの書式 `release.tag` と `release.github_release` を持つ）。"""
    if strategy is None:
        return False
    facts = forms_decide.facts_of(strategy.section, strategy.production)
    return facts.tag is not None and facts.github_release


class Releases:
    """`strategy` のタグの書式で読む、変更を含む Release。"""

    def __init__(self, repo_git: git.Git, hub: github.GitHub, strategy: branch_strategy.Strategy) -> None:
        self.git, self.hub, self.unit = repo_git, hub, strategy.release_plugin
        self.formats = names_decide.formats_of(strategy.section["release"])
        self.channels = strategy.stable is not None

    def _version(self, tag: str) -> Optional[str]:
        if self.unit is not None:
            return self.formats.version_of_tag(self.unit, tag)
        found = self.formats.unit_of_tag(tag)
        return None if found is None else found[1]

    def _versions(self, *options: str) -> dict[str, str]:
        """`git tag <options>` のタグのうち書式に合うものの、バージョン → タグ（古い順）。stable と dev のチャンネルを持つリポジトリでは、
        dev の番号を Release に数えない（#7451）。"""
        found = {v: t for t in self.git.run("tag", *options).splitlines() if (v := self._version(t)) is not None}
        if self.channels:
            found = {v: t for v, t in found.items() if not version_decide.is_dev(v)}
        return {v: found[v] for v in sorted(found, key=version_decide.parse)}

    def latest(self) -> Optional[str]:
        return next((v for v, tag in reversed(self._versions("--list").items()) if self._published(tag)), None)

    def first(self, commit: str) -> Optional[str]:
        """コミット `commit` を含む最初の、公開された Release のバージョン。"""
        found = arrived.local_commit(self.git, commit)
        tags = {} if found is None else self._versions("--contains", found)
        return next((v for v, tag in tags.items() if self._published(tag)), None)

    def _published(self, tag: str) -> bool:
        try:
            self.hub.rest("GET", f"/repos/{self.hub.repo}/releases/tags/{tag}")
        except github.GitHubError as exc:
            if exc.status != HTTPStatus.NOT_FOUND:
                raise
            return False
        return True


def merged_commits(hub: github.GitHub, issues: trackers.Tracker, changes: Sequence[Change]) -> dict[Change, Optional[list[str]]]:
    """変更 `changes` ごとのマージのコミット。指す PR が無ければ空、あってもどれもマージされていなければ None。"""
    named = {c: c.pull for c in changes if c.pull is not None}
    pulls = hub.pulls(named.values()) if named else {}
    out: dict[Change, Optional[list[str]]] = {}
    for c, number in named.items():
        pull = pulls[number]
        out[c] = [pull.merge_sha] if pull is not None and pull.merged else None
    rest = [c for c in changes if c.pull is None]
    for start in range(0, len(rest), _SEARCHES):
        out.update(_searched_commits(hub, issues, rest[start : start + _SEARCHES]))
    return out


def _searched_commits(hub: github.GitHub, issues: trackers.Tracker, changes: Sequence[Change]) -> dict[Change, Optional[list[str]]]:
    """本文で Issue を指す PR のマージのコミット。マージしたばかりの PR を検索の索引の遅れで落とさないよう、マージ済みに絞らずに引く。"""
    terms = {f"q{n}": f'repo:{hub.repo} is:pr in:body "{issues.ref(c.issue)}" sort:created-desc' for n, c in enumerate(changes)}
    params = ", ".join(f"${name}: String!" for name in terms)
    fields = " ".join(f"{name}: search(query: ${name}, type: ISSUE, first: 50) {{ {_PULL_FIELDS} }}" for name in terms)
    got = hub.graphql(f"query({params}) {{ {fields} }}", terms)
    out: dict[Change, Optional[list[str]]] = {}
    for n, change in enumerate(changes):
        pulls = [p for p in got[f"q{n}"]["nodes"] if p and _points_at(issues, str(p["body"]), change.issue) and p["state"] != "CLOSED"]
        merged = [str(p["mergeCommit"]["oid"]) for p in pulls if p["state"] == "MERGED" and p["mergeCommit"]]
        out[change] = merged if merged or not pulls else None
    return out


def _points_at(issues: trackers.Tracker, body: str, number: int) -> bool:
    """PR の本文 `body` が Issue `number` を `Refs` か閉じる指示で指すか（文の中の言及は数えない）。"""
    text = body.replace("\r\n", "\n")
    return number in referenced_numbers(text, issues.referenced) or number in issues.closing_numbers(text)


def header_judge(repo_git: git.Git, setting: Mapping[str, Any]) -> Judge:
    """環境の応答のヘッダーから読んだ届き方（`arrived.header_reader`）で決める。読めなければ届いていないとする。"""
    read = arrived.header_reader(repo_git, setting)

    def judge(commits: Sequence[str]) -> Optional[arrival.Wait]:
        got = read(commits)
        return None if got.state in arrived.NOTHING_TO_WAIT else arrival.held_until(arrival.ARRIVAL, got.note)

    return judge


def release_judge(releases: Releases, kept: Kept, used: Optional[Mapping[str, Optional[str]]]) -> Judge:
    """変更を含む Release が出たかで決める。使っている NDF のバージョン `used` があれば、それが届いたかも見る。"""

    def judge(commits: Sequence[str]) -> Optional[arrival.Wait]:
        for commit in commits:
            if commit not in kept.first:
                kept.first[commit] = releases.first(commit)
        first = arrival.first_for_all([kept.first[c] for c in commits])
        return arrival.release_wait(first, kept.latest) if used is None else arrival.version_wait(first, kept.latest, used)

    return judge


def _wait_of(commits: Optional[Sequence[str]], judge: Judge) -> Optional[arrival.Wait]:
    if commits is None:
        return arrival.held_until(arrival.RELEASE, "変更の PR がまだマージされていない")
    return judge(commits) if commits else None  # 指す PR が無ければ、待つ変更が無い


class ArrivalOps:
    """確かめる行の変更が届いたかの読み取り。"""

    def built_issues(self: Any, main: str, numbers: Sequence[int], fresh: Collection[int] = ()) -> set[int]:
        """Issue `numbers` のうち、本文で指すマージ済みの PR があるもの（作りが済んだ Issue。#7246）。
        `fresh` の Issue は、作りが済んでいないと覚えていても読み直す。マージの直後に、まだ作っていないと決めないためである（#7453）。"""
        kept = self._built[main]
        kept.refresh(datetime.now(timezone.utc))
        changes = [Change(n, None) for n in numbers]
        if unread := [c for c in changes if c not in kept.commits or (c.issue in fresh and not kept.commits[c])]:
            kept.commits.update(merged_commits(self._hub(main), self._issues(main), unread))
        return {c.issue for c in changes if kept.commits[c]}

    def arrivals(self: Any, main: str, rows: Sequence[Mapping[str, Any]]) -> dict[str, arrival.Wait]:
        """確かめる行 `rows`（`check:`・`human:`）のうち、変更がまだ届いていないものの、行のキー（`verify_plan.line_key`）→ 待っているものと説明。"""
        found = core_settings.Settings(Path(main), Path(main), os.environ)
        setting = arrived.arrival_setting(found)
        strategy = declared_strategy(Path(main))
        method = arrival.method_of(setting, step_settings.settled_on_staging(found), makes_release(strategy))
        if not rows or method == arrival.BY_MERGE:  # 確かめる行は、マージの後にだけ残る
            return {}
        repo_git, hub, kept = self._git(main), self._hub(main), self._arrived[main]
        renewed = kept.refresh(datetime.now(timezone.utc))
        changes = {verify_plan.line_key(r): change_in(r) for r in rows}
        unread = [c for c in dict.fromkeys(changes.values()) if c not in kept.commits]
        if unread:
            kept.commits.update(merged_commits(hub, self._issues(main), unread))
        if method == arrived.COMMIT_HEADER:
            judge = header_judge(repo_git, setting)
        else:
            if strategy is None or not makes_release(strategy):
                raise Failed(f"{arrived.ARRIVAL_KEY} の {method} には、設定の release.tag と release.github_release が必要")
            releases = Releases(repo_git, hub, strategy)
            if renewed:
                gather.fetch_tags(repo_git, repo_git.remote())
                kept.latest = releases.latest()
            used = used_versions(identity.load().state_dir) if method == arrival.SESSION_NDF else None
            judge = release_judge(releases, kept, used)
        waits = {c: _wait_of(kept.commits[c], judge) for c in dict.fromkeys(changes.values())}
        return {key: wait for key, change in changes.items() if (wait := waits[change]) is not None}
