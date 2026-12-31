"""2 つのリポジトリの今の状態の調べ（#7704）: 段の表の `check` ごとに、満たす・満たさない・調べられないを返す。読むだけで何も書かない。

GitHub の上限と通信の失敗はそのまま返し（`GitHubError`）、権限が無いなどで 1 つの項目だけが読めないときは「調べられない」にする。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import IntEnum
from http import HTTPStatus
from typing import Any, NamedTuple, Optional
from urllib.parse import quote

from ndf.adapters import ci
from ndf.adapters.github import GitHub, GitHubError
from ndf.adapters.github_pulls import graphql_string, same_repo
from ndf.core.production_merge import PROJECT_FILE
from ndf.domains.repo_split.progress import Progress
from ndf.domains.repo_split.stages import Fact, Result

GONE = HTTPStatus.NOT_FOUND
_PULL_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)")
# 証拠の PR が無いときに見る、移す先の最近マージされた PR
_MERGED = "pullRequests(states: MERGED, first: 5, orderBy: {field: UPDATED_AT, direction: DESC}) { nodes { number headRefOid } }"
# 見つからないファイルを、理由にいくつまで挙げるか
_SHOWN_FILES = 5

_CHOOSE_WAY = (
    "範囲の承認で移し方を決める（段 1）。今のファイルが移す先の範囲に公開されて取り消せないことを人が承認したら、"
    "`ndf repo-split start` に --files-only を渡して記録する"
)


class Width(IntEnum):
    """公開の範囲（GitHub の `visibility`）の広さ。大きいほど広い。"""

    PRIVATE = 0
    INTERNAL = 1
    PUBLIC = 2


class Tree(NamedTuple):
    """ブランチの木（GitHub の応答の欄の名前）。`truncated` は、多すぎて GitHub が途中で切ったか。"""

    tree: list[dict[str, Any]]
    truncated: bool


class Repo(NamedTuple):
    """リポジトリの公開の範囲（知らない値なら None）と既定のブランチ。"""

    width: Optional[Width]
    branch: str


def _met_if(ok: bool, detail: str) -> Fact:
    return Fact(Result.MET if ok else Result.UNMET, detail)


def _cannot_tell(detail: str) -> Fact:
    return Fact(Result.UNKNOWN, detail)


def _inside(files: Sequence[str], path: str) -> list[str]:
    """`path`（ファイルかディレクトリ）に当たるファイル。"""
    return [f for f in files if f == path or f.startswith(f"{path}/")]


def _tail(file: str, path: str) -> str:
    """移すパス `path` の中での相対のパス。`path` そのものがファイルなら、その名前。"""
    return file.rsplit("/", 1)[-1] if file == path else file[len(path) + 1 :]


def _moved_to(files: Sequence[str], tail: str) -> Optional[str]:
    """移す先のファイル `files` のうち、相対のパス `tail` で終わる最初のもの。"""
    return next((f for f in files if f == tail or f.endswith(f"/{tail}")), None)


@dataclass
class Survey:
    """移す元 `source` と移す先の状態。同じリポジトリは 1 回だけ読む。"""

    source: GitHub
    progress: Progress
    _repos: dict[str, Repo] = field(default_factory=dict)

    def _target(self) -> GitHub:
        assert self.progress.target is not None  # 移す先の項目は、移す先が決まってから調べる（`facts`）
        return self.source.of_repo(self.progress.target)

    def repo(self, hub: GitHub) -> Repo:
        if hub.repo not in self._repos:
            raw = hub.rest("GET", f"/repos/{hub.repo}")
            self._repos[hub.repo] = Repo(Width.__members__.get(str(raw["visibility"]).upper()), str(raw["default_branch"]))
        return self._repos[hub.repo]

    def missing_paths(self) -> list[str]:
        """移すパスのうち、移す元の既定のブランチに無いもの。"""
        present = self._present(self.source, self.progress.paths)
        return [p for p in self.progress.paths if p not in present]

    def _present(self, hub: GitHub, paths: Sequence[str]) -> set[str]:
        """`paths`（ファイルかディレクトリ）のうち、既定のブランチにあるもの。"""
        names = {f"p{i}": path for i, path in enumerate(paths)}
        got = hub.aliased({name: f"object(expression: {graphql_string(f'HEAD:{path}')}) {{ __typename }}" for name, path in names.items()})
        return {path for name, path in names.items() if got[name] is not None}

    def _files(self, hub: GitHub) -> Optional[list[str]]:
        """既定のブランチのファイル。多すぎて GitHub が途中で切ったら None。"""
        raw = hub.rest("GET", f"/repos/{hub.repo}/git/trees/{quote(self.repo(hub).branch, safe='')}", params={"recursive": "1"})
        read = Tree(**{name: raw[name] for name in Tree._fields})
        return None if read.truncated else [str(row["path"]) for row in read.tree if row["type"] == "blob"]

    def _checks(self, hub: GitHub, sha: str) -> Optional[bool]:
        """コミットのチェックがすべて通ったか。1 つも無ければ None。"""
        checks = ci.latest(hub.check_runs(sha))
        return all(c.state == ci.State.DONE and not c.failed for c in checks) if checks else None

    def _evidence_pull(self, condition: str) -> Optional[tuple[str, int]]:
        """条件の証拠にある PR の、リポジトリと番号。"""
        entry = self.progress.done.get(condition)
        found = None if entry is None else _PULL_URL.search(entry.evidence)
        return None if found is None else (found[1], int(found[2]))

    # --- 段の表の `check` ごとの調べ ---

    def scope_pull(self) -> Fact:
        """範囲の設計書の PR がマージ済みか。"""
        if "1a" not in self.progress.done:
            return _cannot_tell("設計書の PR の記録が無い")
        named = self._evidence_pull("1a")
        if named is None or not same_repo(named[0], self.source.repo):
            return _met_if(False, f"証拠に {self.source.repo} の PR の URL が無い")
        return _met_if(self.source.pull(named[1]).merged, f"設計書の PR {named[0]}#{named[1]} がマージされたか")

    def visibility(self) -> Fact:
        """移す先があり、移す元より広く公開されていないか。広ければ、今のファイルだけを移す記録があるか（決定 5）。"""
        target = self._target()
        try:
            wide = self.repo(target).width
        except GitHubError as exc:
            if exc.status == GONE:
                return _met_if(False, f"移す先 {target.repo} が見えない（無いか、読む権限が無い）")
            raise
        narrow = self.repo(self.source).width
        if wide is None or narrow is None:
            return _cannot_tell("公開の範囲を比べられない（GitHub が知らない値を返した）")
        both = f"移す元 {narrow.name.lower()}・移す先 {wide.name.lower()}"
        if wide <= narrow:
            return _met_if(True, both)
        if self.progress.files_only:
            return _met_if(True, f"移す先の方が広い（{both}）が、今のファイルだけを移すと記録してある")
        return Fact(Result.UNMET, f"移す先の方が広く、履歴を移すと公開されて取り消せない（{both}）", _CHOOSE_WAY)

    def target_settings(self) -> Fact:
        return _met_if(bool(self._present(self._target(), [PROJECT_FILE])), f"移す先の {PROJECT_FILE} があるか")

    def target_pull(self) -> Fact:
        """移す先に、CI を通ってマージされた PR があるか。証拠の PR があればそれだけを、無ければ最近マージされた PR を見る。"""
        target, named = self._target(), self._evidence_pull("2c")
        if named is not None and same_repo(named[0], target.repo):
            pull = target.pull(named[1])
            merged = [(pull.number, pull.head_sha)] if pull.merged else []
        else:
            rows = target.aliased({"recent": _MERGED})["recent"]["nodes"]
            merged = [(int(row["number"]), str(row["headRefOid"])) for row in rows]
        for number, sha in merged:
            if self._checks(target, sha) is not False:
                return _met_if(True, f"{target.repo}#{number} が、チェックを通ったか、チェックの無いままマージされた")
        return _met_if(False, "チェックを通ってマージされた PR が見つからない")

    def moved_files(self) -> Fact:
        """移すパスのファイルが移す先にあるか。履歴ごと移すなら、1 つのファイルのコミットの作成時刻が移す元と重なるかも見る。"""
        target = self._target()
        ours, theirs = self._files(self.source), self._files(target)
        if ours is None or theirs is None:
            return _cannot_tell("ファイルが多く、GitHub が一覧を途中で切った")
        wanted = {f: _tail(f, p) for p in self.progress.paths for f in _inside(ours, p)}
        if not wanted:
            return _cannot_tell("移すパスのファイルが移す元にもう無く、比べられない")
        found = {f: _moved_to(theirs, tail) for f, tail in wanted.items()}
        missing = [f for f, t in found.items() if t is None]
        if len(missing) == len(wanted):
            return _met_if(False, "移すパスのファイルが移す先に 1 つも無い")
        if missing:
            return _cannot_tell(
                f"移す先に無いファイルが {len(missing)} 件ある（{'・'.join(missing[:_SHOWN_FILES])}）。移さないと決めたものかを確かめる"
            )
        if self.progress.files_only:
            return _met_if(True, f"{len(wanted)} 件のファイルが移す先にある")
        file, moved = next((f, t) for f, t in found.items() if t is not None)
        if self._authored(self.source, file) & self._authored(target, moved):
            return _met_if(True, f"{len(wanted)} 件のファイルと、{file} の履歴が移す先にある")
        return _cannot_tell(f"{len(wanted)} 件のファイルはあるが、{file} の履歴が移す先に見つからない")

    def _authored(self, hub: GitHub, path: str) -> set[str]:
        """ファイルのコミットの作成時刻。履歴を書き換えて移しても変わらない。"""
        rows = hub.rest("GET", f"/repos/{hub.repo}/commits", params={"path": path, "per_page": "100"})
        return {str(row["commit"]["author"]["date"]) for row in rows}

    def target_ci(self) -> Fact:
        target = self._target()
        passed = self._checks(target, self.repo(target).branch)
        if passed is None:
            return _cannot_tell("移す先の既定のブランチにチェックが無い。決めた確かめが通ったことを証拠に残す")
        return _met_if(passed, "移す先の既定のブランチのチェックがすべて通ったか")

    def source_files(self) -> Fact:
        left = sorted(self._present(self.source, self.progress.paths))
        return _met_if(not left, f"移す元に残っている: {'・'.join(left)}" if left else "移す元に残っていない")


# 段の表の `check` → 調べる関数
CHECKS: dict[str, Callable[[Survey], Fact]] = {
    "scope-pull": Survey.scope_pull,
    "visibility": Survey.visibility,
    "target-settings": Survey.target_settings,
    "target-pull": Survey.target_pull,
    "moved-files": Survey.moved_files,
    "target-ci": Survey.target_ci,
    "source-files": Survey.source_files,
}
# 移す先が未定でも調べられる項目
_SOURCE_ONLY = frozenset({"scope-pull", "source-files"})


def _fact(survey: Survey, name: str, check: Callable[[Survey], Fact]) -> Fact:
    if survey.progress.target is None and name not in _SOURCE_ONLY:
        return _cannot_tell("移す先が未定。決まったら `ndf repo-split start` に --target を渡して記録する")
    try:
        return check(survey)
    except GitHubError as exc:
        if exc.quota is not None or exc.unreached:
            raise
        return _cannot_tell(f"GitHub から読めない: {exc}")


def survey_repos(source: GitHub, progress: Progress) -> dict[str, Fact]:
    """段の表の `check` ごとの事実。GitHub の上限と通信の失敗は `GitHubError`。"""
    seen = Survey(source, progress)
    return {name: _fact(seen, name, check) for name, check in CHECKS.items()}


def missing_paths(source: GitHub, paths: Sequence[str]) -> list[str]:
    """`paths` のうち、移す元の既定のブランチに無いもの。"""
    return Survey(source, Progress(None, tuple(paths))).missing_paths()
