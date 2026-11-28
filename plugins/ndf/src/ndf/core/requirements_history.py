"""履歴から要求仕様書の最終版を選ぶ（#4735 の決定 2。設計書の「消えた要求仕様書の最終版の選び方」）。

squash マージと確定仕様化で要求仕様書はツリーから消えるので、消した側の内容を git の履歴から選ぶ。見つけた順では
決めず、調べる履歴をすべて読んでから 1 つに決める。決められなければ `RequirementsError("precondition")` で止まる。
祖先の判定は読み出した親の表をメモリ上でたどるので、削除の候補が増えても git の起動は増えない。
手元に無いオブジェクトはリモートから取得せず、欠けていれば止まる。
"""

from __future__ import annotations

import dataclasses
import functools
import posixpath
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import NO_LAZY_FETCH, REGULAR_MODES, Git, GitError, GitVersionError
from ndf.core import issue_docs
from ndf.core.requirements_decide import RequirementsError

_Read = Callable[[Sequence[str]], list[Optional[tuple[str, Any]]]]


class Touch(NamedTuple):
    """履歴の中で要求仕様書を変えた 1 件。`status` は `A`・`M`・`D`、`old` と `mode` は変更前の blob の id とモード。"""

    commit: str
    path: str
    status: str
    old: str
    mode: str = REGULAR_MODES[0]


class Deleted(NamedTuple):
    """消えた要求仕様書の最終版。`commit` は `path` にその内容があるコミット。"""

    path: str
    commit: str
    raw: bytes


class Starts(NamedTuple):
    """履歴をたどる始点。削除は `heads` の履歴から探し、1 つも無いときだけ `fallback` の履歴を読む。

    `tip` は読み先のコミットで、そのツリーに残るパスは選ばない。
    """

    heads: Sequence[str]
    fallback: Sequence[str] = ()
    tip: Optional[str] = None


class _History:
    """1 回の照会の結果と、候補をまとめて 1 回で読んだ内容。"""

    def __init__(
        self,
        touches: Sequence[Touch],
        parents: Mapping[str, tuple[str, ...]],
        numbers: frozenset[int],
        read: _Read,
        tip: Optional[str],
    ) -> None:
        self.parents = parents
        self.touches = [t for t in touches if _issues(t.path) & numbers]
        # パスごとの、削除したコミットと削除直前の blob の id
        self.deletions: dict[str, dict[str, str]] = {}
        for t in self.touches:
            if t.status == "D":
                self.deletions.setdefault(t.path, {})[t.commit] = t.old
                if t.mode not in REGULAR_MODES:
                    raise _not_regular(t.path, t.commit)
        self.reachable = functools.cache(self._walk)
        self.ancestors = functools.cache(lambda commit: self.reachable(self.parents_of(commit)))
        specs = list(dict.fromkeys(self._specs(tip)))
        self.found = dict(zip(specs, read(specs))) if specs else {}
        # 読み先のコミットに残るパスは、消した後で戻したので候補にしない
        if tip is not None:
            for path in [p for p in self.deletions if self.entry(tip, p) is not None]:
                del self.deletions[path]

    def _specs(self, tip: Optional[str]) -> Iterable[str]:
        """削除直前の内容と、削除したコミット・その親・後で要求仕様書を足したコミット・`tip` の、要求仕様書のディレクトリのツリー。"""
        added = [t.commit for t in self.touches if t.status == "A"]
        ends = [] if tip is None else [tip]
        for path, commits in self.deletions.items():
            yield from commits.values()
            trees = [at for commit in commits for at in (commit, *self.parents_of(commit))]
            yield from (f"{at}:{posixpath.dirname(path)}" for at in (*trees, *added, *ends))

    def tree(self, commit: str, folder: str) -> Mapping[str, tuple[str, str]]:
        got = self.found.get(f"{commit}:{folder}")
        return got[1] if got is not None and got[0] == "tree" else {}

    def entry(self, commit: str, path: str) -> Optional[tuple[str, str]]:
        """`commit` のツリーの `path` の（モード・id）。無ければ None。"""
        return self.tree(commit, posixpath.dirname(path)).get(posixpath.basename(path))

    def successors(self, commit: str, path: str, number: int) -> list[str]:
        """`commit` のツリーにある、`number` を持つ `path` と別の要求仕様書。通常ファイルでないエントリは止まる。"""
        folder = posixpath.dirname(path)
        out = []
        for name, (mode, _) in self.tree(commit, folder).items():
            other = posixpath.join(folder, name)
            if other != path and number in _issues(other):
                if mode not in REGULAR_MODES:
                    raise _not_regular(other, commit)
                out.append(other)
        return out

    def parents_of(self, commit: str) -> tuple[str, ...]:
        """調べた範囲の外のコミットは、親を持たないものとして読む。"""
        return self.parents[commit] if commit in self.parents else ()

    def _walk(self, starts: tuple[str, ...]) -> frozenset[str]:
        """`starts` とその祖先（調べた範囲の中）。"""
        seen: set[str] = set()
        todo = list(starts)
        while todo:
            commit = todo.pop()
            if commit not in seen:
                seen.add(commit)
                todo.extend(self.parents_of(commit))
        return frozenset(seen)

    def on_history(self, path: str, heads: Sequence[str], fallback: Sequence[str]) -> list[str]:
        """`path` を削除したコミットのうち `heads` の履歴にあるもの。1 つも無いときだけ `fallback` の履歴のもの。"""
        deleted = self.deletions[path]
        for starts in (heads, fallback):
            on = self.reachable(tuple(starts))
            commits = [c for c in deleted if c in on]
            if commits:
                return commits
        return []

    def is_old_version(self, path: str, number: int, commits: Sequence[str]) -> bool:
        """統合・分割で消えた旧版か。後の削除のすべてで引き継ぎ先を確かめられたときだけ真。

        ほかの削除より前の削除（消して戻した経過）は見ない。
        """
        latest = [c for c in commits if not any(c in self.ancestors(later) for later in commits)]
        folder = posixpath.dirname(path)
        added = [
            t.commit
            for t in self.touches
            if t.status == "A" and t.path != path and number in _issues(t.path) and posixpath.dirname(t.path) == folder
        ]
        replaced = []
        for c in latest:
            later = [a for a in added if c in self.ancestors(a)]
            # 後で足されたファイルも、通常ファイルでなければ止まる
            found = [s for at in (c, *later) for s in self.successors(at, path, number)]
            replaced.append(bool(found or later))
        return bool(latest) and all(replaced)

    def remaining(self, number: int, starts: Starts) -> dict[str, list[str]]:
        """`number` の旧版でないパスと、読む履歴にあるそのパスの削除コミット。"""
        found = {p: self.on_history(p, starts.heads, starts.fallback) for p in self.deletions if number in _issues(p)}
        return {p: commits for p, commits in found.items() if commits and not self.is_old_version(p, number, commits)}

    def last_content(self, path: str, commits: Sequence[str]) -> Deleted:
        """`commits`（`path` を削除したコミット）の削除直前の内容。"""
        deleted = self.deletions[path]
        candidates = {path: deleted}
        if len({deleted[c] for c in commits}) > 1:
            commits = [c for c in commits if all(o == c or o in self.ancestors(c) for o in commits)]
            if not commits:
                raise _undecidable("前後の分からない削除で内容が違う", candidates)
        old = deleted[commits[0]]
        got = self.found.get(old)
        if got is None or got[0] != "blob":
            raise _undecidable("削除直前の内容が手元に無い（部分 clone の未取得か、マージの解消で両側の直しを消した）", candidates)
        for parent in (above for commit in commits for above in self.parents_of(commit)):
            entry = self.entry(parent, path)
            if entry is not None and entry[1] == old:
                if entry[0] not in REGULAR_MODES:
                    raise _not_regular(path, parent)
                return Deleted(path, parent, got[1])
        raise _undecidable("削除直前の内容を持つコミットが無い（マージの解消で両側の直しを消した）", candidates)


def _issues(path: str) -> frozenset[int]:
    # 末尾に改行を持つ名前は `cat-file` の指定の行を崩すので読まない
    return issue_docs.requirements_issues(path) if path.endswith(".md") else frozenset()


def _undecidable(reason: str, candidates: Mapping[str, Mapping[str, str]]) -> RequirementsError:
    listed = "、".join(f"{path}（削除コミット {'・'.join(commits)}）" for path, commits in sorted(candidates.items()))
    return RequirementsError("precondition", f"消えた要求仕様書の最終版を決められない: {reason}: {listed}。要求仕様書を置き直して打ち直す")


def _not_regular(path: str, commit: str) -> RequirementsError:
    return RequirementsError("precondition", f"通常ファイルでない要求仕様書は読まない: {path}（コミット {commit}）。直して打ち直す")


def final_version(
    touches: Sequence[Touch],
    parents: Mapping[str, tuple[str, ...]],
    numbers: frozenset[int],
    starts: Starts,
    read: _Read,
) -> dict[int, Deleted]:
    """番号ごとに 1 つの削除直前の内容を選び、番号をキーにして返す（削除の無い番号は含めない）。

    `touches` は調べる履歴をすべて読み終えたもの、`parents` はその範囲のすべてのコミットの親。`read` は `Git.objects` の形で
    1 回だけ呼ぶ。
    """
    history = _History(touches, parents, numbers, read, starts.tip)
    out: dict[int, Deleted] = {}
    for number in sorted(numbers):
        left = history.remaining(number, starts)
        if len(left) > 1:
            raise _undecidable(f"#{number} の要求仕様書が 2 つ以上残る", {p: history.deletions[p] for p in left})
        for path, commits in left.items():
            out[number] = history.last_content(path, commits)
    return out


def branch_deleted(git: Git, base: str, numbers: frozenset[int]) -> dict[int, Deleted]:
    """`<base>..HEAD` で消えた要求仕様書の最終版を番号ごとに返す。`base` はコミットの完全な SHA。

    git を読めない・履歴が浅いときは `RequirementsError("precondition")`。
    """
    try:
        shallow, objects, head = git.history_start()
        if shallow:
            raise RequirementsError("precondition", "履歴が浅いので消えた要求仕様書を探せない。`git fetch --unshallow` の後で打ち直す")
        log = git.name_status_log([head], [base], objects)
        touches = [Touch(commit, path, status, old, mode) for commit, _, files in log for status, path, old, mode in files]
        parents = {commit: above for commit, above, _ in log}
        local = dataclasses.replace(git, env=NO_LAZY_FETCH)
        return final_version(touches, parents, numbers, Starts([head], tip=head), lambda specs: local.objects(*specs))
    except GitVersionError as exc:
        raise RequirementsError("precondition", str(exc)) from None
    except GitError as exc:
        raise RequirementsError("precondition", f"{exc}。`git fetch` で取得してから打ち直す") from None
