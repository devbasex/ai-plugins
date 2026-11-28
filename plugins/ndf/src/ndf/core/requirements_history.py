"""履歴から要求仕様書の最終版を選ぶ（#4735 の決定 2。設計書の「消えた要求仕様書の最終版の選び方」）。

squash マージと確定仕様化で要求仕様書はツリーから消えるので、消した側の内容を git の履歴から選ぶ。見つけた順では
決めず、調べる履歴をすべて読んでから 1 つに決める。決められなければ `RequirementsError("precondition")` で止まる。
祖先の判定は読み出した親の表をメモリ上でたどるので、削除の候補が増えても git の起動は増えない。
履歴と本文は利用者の設定と置換参照を読まない同じ環境（`Git.isolated`）で読み、手元に無いオブジェクトは取得せずに止まる。
"""

from __future__ import annotations

import functools
import posixpath
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import REGULAR_MODES, Git, GitError, GitVersionError
from ndf.core import issue_docs
from ndf.core.requirements_decide import RequirementsError

# 要求仕様書を置くディレクトリ
_FOLDER = posixpath.dirname(issue_docs.requirements_path([1]))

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
        self.numbers = numbers
        self.touches = [t for t in touches if named_issues(t.path) & numbers]
        # パスごとの、削除したコミットと削除直前の blob の id
        self.deletions: dict[str, dict[str, str]] = {}
        # （パス・削除したコミット）ごとの削除直前のモード
        self.modes: dict[tuple[str, str], str] = {}
        for t in self.touches:
            if t.status == "D":
                self.deletions.setdefault(t.path, {})[t.commit] = t.old
                self.modes[t.path, t.commit] = t.mode
        # 親が 3 つ以上のマージは、再マージの差分が出ない
        self.octopus = [commit for commit, above in parents.items() if len(above) > 2]
        self.reachable = functools.cache(lambda starts: _walk(starts, self.parents_of))
        self.ancestors = functools.cache(lambda commit: self.reachable(self.parents_of(commit)))
        specs = list(dict.fromkeys(self._specs(tip)))
        self.found = dict(zip(specs, read(specs))) if specs else {}
        self.index = functools.cache(self._index)
        self.touches.extend(self._octopus_adds())
        self.by_path: dict[str, list[Touch]] = {}
        for t in self.touches:
            self.by_path.setdefault(t.path, []).append(t)
        # 読み先のコミットに残るパスは、消した後で戻したので候補にしない
        if tip is not None:
            for path in [p for p in self.deletions if self.entry(tip, p) is not None]:
                del self.deletions[path]

    def _specs(self, tip: Optional[str]) -> Iterable[str]:
        """通常ファイルの削除直前の内容と、比べるコミットの要求仕様書のディレクトリのツリー。

        比べるのは、削除したコミットと親が 3 つ以上のマージとそれぞれの親、後で要求仕様書を足したコミット、`tip`。
        """
        yield from (self.deletions[path][commit] for (path, commit), mode in self.modes.items() if mode in REGULAR_MODES)
        deleted = [commit for commits in self.deletions.values() for commit in commits]
        commits = [at for commit in (*deleted, *self.octopus) for at in (commit, *self.parents_of(commit))]
        if deleted:
            commits.extend(t.commit for t in self.touches if t.status == "A")
        if commits and tip is not None:
            commits.append(tip)
        yield from (f"{at}:{_FOLDER}" for at in dict.fromkeys(commits))

    def tree(self, commit: str) -> Mapping[str, tuple[str, str]]:
        got = self.found.get(f"{commit}:{_FOLDER}")
        return got[1] if got is not None and got[0] == "tree" else {}

    def entry(self, commit: str, path: str) -> Optional[tuple[str, str]]:
        """`commit` のツリーの `path` の（モード・id）。無ければ None。"""
        return self.tree(commit).get(posixpath.basename(path))

    def _index(self, commit: str) -> Mapping[int, list[tuple[str, str]]]:
        """`commit` のツリーの要求仕様書の、番号ごとの（パス・モード）。ツリーの走査はコミットごとに 1 回。"""
        out: dict[int, list[tuple[str, str]]] = {}
        for name, (mode, _) in self.tree(commit).items():
            path = posixpath.join(_FOLDER, name)
            for number in named_issues(path):
                out.setdefault(number, []).append((path, mode))
        return out

    def paths(self, commit: str, number: int) -> list[str]:
        """`commit` のツリーにある、`number` を持つ要求仕様書のパス。有無を見るだけで、モードは問わない。"""
        index = self.index(commit)
        return [path for path, _ in index[number]] if number in index else []

    def successors(self, commit: str, number: int, path: str = "") -> list[str]:
        """`path` を引き継ぐ先になる、`commit` のツリーの `number` の要求仕様書。通常ファイルでなければ止まる。"""
        index = self.index(commit)
        out = []
        for other, mode in index[number] if number in index else []:
            if other != path:
                if mode not in REGULAR_MODES:
                    raise _not_regular(other, commit)
                out.append(other)
        return out

    def _octopus_adds(self) -> list[Touch]:
        """親が 3 つ以上のマージで足された要求仕様書（全部の親に無く、マージにある）。再マージの差分が出ないのでツリーから拾う。"""
        out = []
        for merge in self.octopus:
            before = {p for parent in self.parents_of(merge) for n in self.numbers for p in self.paths(parent, n)}
            after = {p for n in self.numbers for p in self.paths(merge, n)}
            out.extend(Touch(merge, path, "A", "0" * len(merge)) for path in sorted(after - before))
        return out

    def check_octopus(self, number: int, starts: Starts) -> None:
        """親が 3 つ以上のマージが `number` の要求仕様書を消し、消した内容を特定できなければ止まる。"""
        for merge in self.octopus:
            if self.paths(merge, number):
                continue
            for path in sorted({p for parent in self.parents_of(merge) for p in self.paths(parent, number)}):
                if self._undecided(merge, path, starts):
                    raise _undecidable("3 親以上のマージは再マージの差分が出ず、消した内容を特定できない", {path: {merge: ""}})

    def _undecided(self, merge: str, path: str, starts: Starts) -> bool:
        """`merge` で消えた `path` が、照会を止める理由になるか。履歴の優先順位は `on_history` と同じ。"""
        recorded = self.on_history(path, starts.heads, starts.fallback) if path in self.deletions else []
        heads = self.reachable(tuple(starts.heads))
        if merge not in heads and (merge not in self.reachable(tuple(starts.fallback)) or any(c in heads for c in recorded)):
            return False
        restored = starts.tip is not None and self.entry(starts.tip, path) is not None
        deleted_later = any(merge in self.ancestors(c) for c in recorded)
        return not restored and not deleted_later and self._discarded(merge, path)

    def _discarded(self, merge: str, path: str) -> bool:
        """`merge` が、片側の削除が伝わったのではなく、自分で `path` の内容を捨てたか。

        すべての親が持てば捨てている。持つ親が、持たない親から分かれた後で `path` を変えていても捨てている。変えていなければ、
        持たない側の削除（起点より前の削除を含む）が伝わった。
        """
        parents = self.parents_of(merge)
        held = {parent: entry[1] for parent in parents if (entry := self.entry(parent, path)) is not None}
        if len(held) == len(parents):
            return True
        lacking = self.reachable(tuple(p for p in parents if p not in held))
        sides = {parent: self.reachable((parent,)) for parent in held}
        # 和集合は走査の範囲にだけ使うので、キャッシュする `reachable` へは組で渡さない
        firsts = self._first_changes(path, frozenset().union(*sides.values()) - lacking)
        for parent, blob in held.items():
            side = sides[parent]
            # 変える前の内容。`blob` がそれと同じなら、戻したので変えていない
            before = {t.old for t in firsts if t.commit in side}
            if before and before != {blob}:
                return True
        return False

    def _first_changes(self, path: str, scope: frozenset[str]) -> list[Touch]:
        """`scope` の中で、`path` を変えた祖先を持たない変更。変更の組は比べず、`scope` の中を子の側へ 1 回たどる。

        `scope` は、ある祖先で閉じた集合から別の祖先で閉じた集合を除いたもの（間のコミットが抜けない）。
        """

        def below(commit: str) -> list[str]:
            return [child for child in (self.children[commit] if commit in self.children else ()) if child in scope]

        touched = [t for t in (self.by_path[path] if path in self.by_path else ()) if t.commit in scope]
        later = _walk([child for t in touched for child in below(t.commit)], below)
        return [t for t in touched if t.commit not in later]

    @functools.cached_property
    def children(self) -> Mapping[str, list[str]]:
        out: dict[str, list[str]] = {}
        for commit, above in self.parents.items():
            for parent in above:
                out.setdefault(parent, []).append(commit)
        return out

    def parents_of(self, commit: str) -> tuple[str, ...]:
        """調べた範囲の外のコミットは、親を持たないものとして読む。"""
        return self.parents[commit] if commit in self.parents else ()

    def on_history(self, path: str, heads: Sequence[str], fallback: Sequence[str]) -> list[str]:
        """`path` を削除したコミットのうち `heads` の履歴にあるもの。1 つも無いときだけ `fallback` の履歴のもの。"""
        deleted = self.deletions[path]
        for starts in (heads, fallback):
            on = self.reachable(tuple(starts))
            commits = [c for c in deleted if c in on]
            if commits:
                return commits
        return []

    def is_old_version(self, path: str, number: int, commits: Sequence[str], starts: Starts) -> bool:
        """統合・分割で消えた旧版か。後の削除のすべてで引き継ぎ先を確かめられたときだけ真。

        ほかの削除より前の削除（消して戻した経過）は見ない。後で足されたファイルは、`commits` を集めたのと同じ履歴
        （`on_history` の優先順位）の中だけで数える。
        """
        heads = self.reachable(tuple(starts.heads))
        read = heads if any(c in heads for c in commits) else self.reachable(tuple(starts.fallback))
        latest = [c for c in commits if not any(c in self.ancestors(later) for later in commits)]
        added = [
            t.commit for t in self.touches if t.status == "A" and t.commit in read and t.path != path and number in named_issues(t.path)
        ]
        replaced = []
        for c in latest:
            later = [a for a in added if c in self.ancestors(a)]
            # 後で足されたファイルも、通常ファイルでなければ止まる
            found = [p for at in (c, *later) for p in self.successors(at, number, path)]
            replaced.append(bool(found or later))
        return bool(latest) and all(replaced)

    def remaining(self, number: int, starts: Starts) -> dict[str, list[str]]:
        """`number` の旧版でないパスと、読む履歴にあるそのパスの削除コミット。

        削除があるのに全部が旧版で、`tip` にも `number` の要求仕様書が無ければ、引き継ぎが循環しているので止まる。
        """
        found = {p: self.on_history(p, starts.heads, starts.fallback) for p in self.deletions if number in named_issues(p)}
        found = {p: commits for p, commits in found.items() if commits}
        left = {p: commits for p, commits in found.items() if not self.is_old_version(p, number, commits, starts)}
        if found and not left and starts.tip is not None and not self.successors(starts.tip, number):
            raise _undecidable(f"#{number} の引き継ぎ先がどれも消えている", {p: self.deletions[p] for p in found})
        return left

    def last_content(self, path: str, commits: Sequence[str]) -> Deleted:
        """`commits`（`path` を削除したコミット）の削除直前の内容。"""
        deleted = self.deletions[path]
        candidates = {path: deleted}
        if len({deleted[c] for c in commits}) > 1:
            commits = [c for c in commits if all(o == c or o in self.ancestors(c) for o in commits)]
            if not commits:
                raise _undecidable("前後の分からない削除で内容が違う", candidates)
        linked = [c for c in commits if self.modes[path, c] not in REGULAR_MODES]
        if linked:
            raise _not_regular(path, linked[0])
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


def _walk(starts: Iterable[str], step: Callable[[str], Iterable[str]]) -> frozenset[str]:
    """`starts` と、`step`（親か子）をたどって届くコミット。"""
    seen: set[str] = set()
    todo = list(starts)
    while todo:
        commit = todo.pop()
        if commit not in seen:
            seen.add(commit)
            todo.extend(step(commit))
    return frozenset(seen)


def named_issues(path: str) -> frozenset[int]:
    """要求仕様書のパスが名前に持つ番号の集合。違えば空集合。"""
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
        history.check_octopus(number, starts)
        left = history.remaining(number, starts)
        if len(left) > 1:
            raise _undecidable(f"#{number} の要求仕様書が 2 つ以上残る", {p: history.deletions[p] for p in left})
        for path, commits in left.items():
            out[number] = history.last_content(path, commits)
    return out


def branch_deleted(
    git: Git, base: str, numbers: frozenset[int], *, also: Sequence[str] = ()
) -> tuple[dict[int, Deleted], list[Optional[tuple[str, Any]]]]:
    """`<base>..HEAD` で消えた要求仕様書の最終版を番号ごとに返す。`base` はコミットの完全な SHA。

    `also`（`Git.objects` の指定）は、履歴の本文と同じ `cat-file` の 1 回で読み、`also` の順の結果を組の 2 つ目で返す。
    呼ぶ側が起点のツリーを別の起動で読まずに済ませるためである。git を読めない・履歴が浅いときは `RequirementsError("precondition")`。
    """
    try:
        shallow, objects, head = git.history_start()
        if shallow:
            raise RequirementsError("precondition", "履歴が浅いので消えた要求仕様書を探せない。`git fetch --unshallow` の後で打ち直す")
        with git.isolated(objects, len(head)) as local:
            log = local.name_status_log([head], [base])
            touches = [Touch(commit, path, status, old, mode) for commit, _, files in log for status, path, old, mode in files]
            parents = {commit: above for commit, above, _ in log}
            extra: list[list[Optional[tuple[str, Any]]]] = []

            def read(specs: Sequence[str]) -> list[Optional[tuple[str, Any]]]:
                got = local.objects(*specs, *also)
                extra.append(got[len(specs) :])
                return got[: len(specs)]

            deleted = final_version(touches, parents, numbers, Starts([head], tip=head), read)
            if not extra and also:  # 履歴に読む本文が無かった
                extra.append(local.objects(*also))
            return deleted, extra[0] if extra else []
    except GitVersionError as exc:
        raise RequirementsError("precondition", str(exc)) from None
    except GitError as exc:
        raise RequirementsError("precondition", f"{exc}。`git fetch` で取得してから打ち直す") from None
