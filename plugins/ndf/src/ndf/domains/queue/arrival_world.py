"""`ndf supervisor` の外の口（`world.World`）のうち、変更が確かめる環境に届いたかを読む口（判定は `arrival`。#7245）。`World` が継ぐ。

変更のマージのコミットは、行の末尾が指す PR（バージョンの確認の Issue の行）か、本文で行の Issue を指す PR（`Refs`・`Closes`）から読む。
指す PR が無い Issue は、届くのを待つ変更が無いので待たせない。GitHub から読んだ値は `verify.arrival-read` の秒ごとに読み直し、使っている NDF の
バージョンと応答のヘッダーは毎回読む（前のバージョンへ戻したことに、次の周で気づくため）。
"""

from __future__ import annotations

import os
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from functools import cache
from http import HTTPStatus
from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional

from jsonschema import Draft202012Validator
from ndf import identity
from ndf.adapters import git, github, http
from ndf.contracts import limits
from ndf.core import branch_strategy
from ndf.core import settings as core_settings
from ndf.domains.queue import arrival, deploy_paths, verify_plan
from ndf.domains.relay import registry
from ndf.domains.release import forms_decide, gather, names_decide, version_decide
from ndf.domains.run import destination, release_checks, step_settings, trackers
from ndf.domains.run.issues import referenced_numbers
from ndf.domains.run.outside import Failed

# 入っている NDF（`ndf supervisor` は NDF が上がると新しいバージョンで動き直す）と、中継の会話の呼び名
INSTALLED, CONVERSATION = "入っている NDF", "会話 {}"
# GitHub から読み直す間隔と、応答のヘッダーを待つ上限の秒
LIMIT = "verify.arrival-read"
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
        if self.at is not None and now - self.at < timedelta(seconds=limits.value(LIMIT, "interval")):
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


def arrival_setting(found: core_settings.Settings) -> Mapping[str, Any]:
    """設定 `verify.arrival`。形が違えば `SettingsError`（URL を直に書いたかもしれないので、書いてある値は理由に出さない）。"""
    got = found.resolve(arrival.ARRIVAL_KEY)
    if not Draft202012Validator(got.definition.schema).is_valid(got.value):
        raise core_settings.SettingsError(
            f"{got.path} の {arrival.ARRIVAL_KEY} は形が違う。by は session_ndf（ほかの項目は書かない）か commit_header で、"
            "commit_header には url_env（URL を渡す環境変数の名前。URL は書けない）と header を書き、deploy_paths（反映が必要なパスの glob の並び。1 つ以上）を足せる"
        )
    return dict(got.value)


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
        found = local_commit(self.git, commit)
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


def local_commit(repo_git: git.Git, commit: str) -> Optional[str]:
    """コミット `commit` の完全な SHA。手元に無ければリモートのブランチを取得してから読み、それでも無ければ None。"""
    found = repo_git.commit_or_none(commit)
    if found is None:
        repo_git.fetch(repo_git.remote())
        found = repo_git.commit_or_none(commit)
    return found


def header_judge(repo_git: git.Git, setting: Mapping[str, Any]) -> Judge:
    """URL の応答のヘッダーを 1 度だけ読み、そこにあるコミットが変更のコミットをどれも含むかで決める。読めなければ届いていないとする。
    URL は説明に出さない。反映が不要な変更は、ヘッダーを読まずに届いたとする。"""
    read_running = cache(lambda: running_commit(repo_git, setting))

    def judge(commits: Sequence[str]) -> Optional[arrival.Wait]:
        if "deploy_paths" in setting and needs_no_deploy(repo_git, setting["deploy_paths"], commits):
            return None
        unread, running = read_running()
        if running is None:
            return arrival.held_until(arrival.ARRIVAL, f"環境で動いているコミットを読めない: {unread}")
        found = [local_commit(repo_git, c) for c in commits]
        return arrival.commit_wait(running, all(c is not None and repo_git.is_ancestor(c, running) for c in found))

    return judge


def merged_files(repo_git: git.Git, commit: str) -> Optional[list[str]]:
    """マージのコミット `commit` で変えたファイル（1 つ目の親との差。名前を変えたファイルは元のパスも数える）。読めなければ None。"""
    found = local_commit(repo_git, commit)
    if found is None:
        return None
    done = repo_git.attempt("diff-tree", "-r", "--name-only", "-z", f"{found}^", found)
    return git.nul_paths(done.stdout) if done.returncode == 0 else None


def needs_no_deploy(repo_git: git.Git, globs: Sequence[str], commits: Sequence[str]) -> bool:
    """マージのコミット `commits` で変えたファイルが、反映が必要なパス `globs` に 1 つも当たらないか。読めないコミットがあれば偽。"""
    files = [merged_files(repo_git, c) for c in commits]
    return not any(f is None or deploy_paths.any_deployed(f, globs) for f in files)


def running_commit(repo_git: git.Git, setting: Mapping[str, Any]) -> tuple[str, Optional[str]]:
    """応答のヘッダーにあるコミットの、（読めない理由, 完全な SHA）。読めれば理由は空、読めなければ SHA が None。"""
    name = str(setting["url_env"])
    url = os.environ.get(name)
    if not url:
        return f"環境変数 {name} が無い", None
    try:
        value = http.read_header(url, str(setting["header"]), limits.seconds(LIMIT))
    except http.FetchError as exc:
        return str(exc), None
    shown = arrival.commit_in(value)
    running = None if shown is None else local_commit(repo_git, shown)
    return ("" if running is not None else f"ヘッダー {setting['header']} の値に、このリポジトリのコミットが無い"), running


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
        setting = arrival_setting(found)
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
        if method == arrival.COMMIT_HEADER:
            judge = header_judge(repo_git, setting)
        else:
            if strategy is None or not makes_release(strategy):
                raise Failed(f"{arrival.ARRIVAL_KEY} の {method} には、設定の release.tag と release.github_release が必要")
            releases = Releases(repo_git, hub, strategy)
            if renewed:
                gather.fetch_tags(repo_git, repo_git.remote())
                kept.latest = releases.latest()
            used = used_versions(identity.load().state_dir) if method == arrival.SESSION_NDF else None
            judge = release_judge(releases, kept, used)
        waits = {c: _wait_of(kept.commits[c], judge) for c in dict.fromkeys(changes.values())}
        return {key: wait for key, change in changes.items() if (wait := waits[change]) is not None}
