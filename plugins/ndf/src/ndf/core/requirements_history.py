"""履歴から要求仕様書の最終版を選ぶ（#4735 の決定 2。設計書の「消えた要求仕様書の最終版の選び方」）。

squash マージと確定仕様化で要求仕様書はツリーから消えるので、消した側の内容を git の履歴から選ぶ。要求仕様書と Issue は
1 対 1 なので（決定 11）、番号ごとに読むのは番号のパスの削除だけである。見つけた順では決めず、調べる履歴をすべて読んでから
1 つに決める。決められなければ `RequirementsError("precondition")` で止まる。
祖先の判定は読み出した親の表をメモリ上でたどるので、削除の候補が増えても git の起動は増えない。
履歴と本文は利用者の設定と置換参照を読まない同じ環境（`Git.isolated`）で読み、手元に無いオブジェクトは取得せずに止まる。
"""

from __future__ import annotations

import functools
import posixpath
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional, TypeVar

from ndf.adapters.git import REGULAR_MODES, Git, GitError
from ndf.core import issue_docs
from ndf.core.requirements_decide import RequirementsError

# 要求仕様書を置くディレクトリ
_FOLDER = posixpath.dirname(issue_docs.requirements_path(1))

_Read = Callable[[Sequence[str]], list[Optional[tuple[str, Any]]]]
_T = TypeVar("_T")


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
    """1 回の照会の結果と、候補をまとめて 1 回で読んだ内容。`touches` は `_within` で番号のパスに絞ったもの。"""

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
        self.touches = list(touches)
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

        比べるのは、削除したコミットと親が 3 つ以上のマージとそれぞれの親、`tip`。
        """
        yield from (self.deletions[path][commit] for (path, commit), mode in self.modes.items() if mode in REGULAR_MODES)
        deleted = [commit for commits in self.deletions.values() for commit in commits]
        commits = [at for commit in (*deleted, *self.octopus) for at in (commit, *self.parents_of(commit))]
        if commits and tip is not None:
            commits.append(tip)
        yield from (f"{at}:{_FOLDER}" for at in dict.fromkeys(commits))

    def tree(self, commit: str) -> Mapping[str, tuple[str, str]]:
        got = self.found.get(f"{commit}:{_FOLDER}")
        return got[1] if got is not None and got[0] == "tree" else {}

    def entry(self, commit: str, path: str) -> Optional[tuple[str, str]]:
        """`commit` のツリーの `path` の（モード・id）。無ければ None。"""
        return self.tree(commit).get(posixpath.basename(path))

    def held(self, commit: str) -> set[str]:
        """`commit` のツリーにある、調べる番号の要求仕様書のパスの集合。有無を見るだけで、モードは問わない。順序は呼び出し元が決める。"""
        return {path for path in map(issue_docs.requirements_path, self.numbers) if self.entry(commit, path) is not None}

    def _octopus_adds(self) -> list[Touch]:
        """親が 3 つ以上のマージで足された要求仕様書（全部の親に無く、マージにある）。再マージの差分が出ないのでツリーから拾う。"""
        out = []
        for merge in self.octopus:
            # 親ごとに同じ集合へ足し、親の数だけ集合を同時に持たない
            before: set[str] = set()
            for parent in self.parents_of(merge):
                before.update(self.held(parent))
            after = self.held(merge)
            out.extend(Touch(merge, path, "A", "0" * len(merge)) for path in sorted(after - before))
        return out

    def check_octopus(self, number: int, starts: Starts) -> None:
        """親が 3 つ以上のマージが `number` の要求仕様書を消し、消した内容を特定できなければ止まる。"""
        path = issue_docs.requirements_path(number)
        for merge in self.octopus:
            if self.entry(merge, path) is not None:
                continue
            if any(self.entry(parent, path) is not None for parent in self.parents_of(merge)):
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


def _paths(numbers: Iterable[int]) -> dict[str, int]:
    """番号の要求仕様書のパスから番号への表。履歴のパスはこの表と一致するものだけを読み、パスから番号を判定しない。

    一致だけを見るので、末尾に改行を持つ名前（`cat-file` の指定の行を崩す）も読まない。
    """
    return {issue_docs.requirements_path(n): n for n in numbers}


def _relevant(touches: Iterable[Touch], numbers: Iterable[int]) -> tuple[list[Touch], dict[str, int]]:
    """`touches` を番号のパスの変更だけに絞り、絞った変更と `_paths` の表を返す。"""
    wanted = _paths(numbers)
    return _within(touches, wanted, lambda t: t.path), wanted


def _within(items: Iterable[_T], wanted: Mapping[str, int], path: Callable[[_T], str]) -> list[_T]:
    """`items` のうち、パス（`path` で取り出す）が `wanted`（`_paths` の表）にあるものだけを返す。パスの絞り込みはここだけで行う。"""
    return [item for item in items if path(item) in wanted]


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
    1 回だけ呼ぶ。`touches` に番号のパス以外の変更があっても読まない。
    """
    return _choose(_History(_relevant(touches, numbers)[0], parents, numbers, read, starts.tip), numbers, starts)


def _choose(history: _History, numbers: frozenset[int], starts: Starts) -> dict[int, Deleted]:
    """`final_version` の選び方。`history` は番号のパスに絞った変更から作ったもの。"""
    out: dict[int, Deleted] = {}
    for number in sorted(numbers):
        history.check_octopus(number, starts)
        path = issue_docs.requirements_path(number)
        commits = history.on_history(path, starts.heads, starts.fallback) if path in history.deletions else []
        if commits:
            out[number] = history.last_content(path, commits)
    return out


def branch_deleted(git: Git, base: str, numbers: frozenset[int]) -> dict[int, Deleted]:
    """`<base>..HEAD` で消えた要求仕様書の最終版を番号ごとに返す。`base` はコミットの完全な SHA。

    git を読めない・履歴が浅いときは `RequirementsError("precondition")`。
    """
    return branch_deleted_reading(git, base, numbers, lambda local, rest: ())[0]


def branch_deleted_reading(
    git: Git,
    base: str,
    numbers: frozenset[int],
    also: Callable[[Git, frozenset[int]], Sequence[str]],
    after: Callable[[Git, frozenset[int]], Sequence[str]] = lambda local, left: (),
) -> tuple[dict[int, Deleted], dict[str, Optional[tuple[str, Any]]]]:
    """`branch_deleted` の結果と、`also`・`after` の指定のオブジェクトを、本文の読み出し（`cat-file`）の起動 1 回以下で返す。

    `also` は、同じ環境の `Git` と、履歴に削除の記録が無い（履歴では見つからない）番号を受けて、履歴の本文と一緒に読む
    オブジェクトの指定を返す（起点のツリーの要求仕様書など）。そうした番号が無ければ呼ばない。`after` は、最終版を選んだ後に、
    同じ環境の `Git` と、削除の記録があるのに最終版に選ばれなかった番号を受けて、さらに読む指定を返す（消した後で戻した番号の
    起点の本文など）。削除の記録が無い番号は `also` が受け持つので渡さない。渡す番号が無ければ呼ばない。`after` の指定の
    うち、まだ読んでいないものだけを、履歴と同じ `cat-file` へ追加で頼む。
    `also`・`after` の失敗で照会全体が止まる。2 つ目の値は、その `cat-file` で読んだ指定ごとの（種類・中身）で、`also`・`after`
    の指定と履歴の本文を含む（呼び出し元は、履歴の本文と同じ id の本文を読み直さずに使える）。同じ指定は 1 回だけ読む。
    git を読めない・履歴が浅いときは `RequirementsError("precondition")`。`also`・`after` が送る `RequirementsError` はそのまま通す。
    HEAD が `base` と同じコミットなら削除を探す範囲は空なので、履歴を読まず、浅い履歴でも止まらない（`also` の指定だけを読む）。
    """
    try:
        shallow, objects, head = git.history_start()
        same = head == base
        if shallow and not same:
            raise RequirementsError("precondition", "履歴が浅いので消えた要求仕様書を探せない。`git fetch --unshallow` の後で打ち直す")
        with git.isolated(objects, len(head)) as local, local.object_reader() as reader:
            log = [] if same else local.name_status_log([head], [base])
            # 照会の番号のパスだけを 1 回で絞り、削除の記録の有無と最終版の選択の両方に使う。`Touch` は絞った変更だけに作る
            wanted = _paths(numbers)
            files = _within(((commit, f) for commit, _, changed in log for f in changed), wanted, lambda item: item[1][1])
            touches = [Touch(commit, path, status, old, mode) for commit, (status, path, old, mode) in files]
            removed = {t.path for t in touches if t.status == "D"}
            rest = frozenset(n for path, n in wanted.items() if path not in removed)
            extra = list(dict.fromkeys(also(local, rest))) if rest else []
            parents = {commit: above for commit, above, _ in log}
            read: dict[str, Optional[tuple[str, Any]]] = {}

            def objects_with_extra(specs: Sequence[str]) -> list[Optional[tuple[str, Any]]]:
                asked = set(specs)
                names = [*specs, *(name for name in extra if name not in asked)]
                got = reader(*names)
                read.update(zip(names, got))
                return got[: len(specs)]

            history = _History(touches, parents, numbers, objects_with_extra, head)
            deleted = _choose(history, numbers, Starts([head], tip=head))
            # 削除の記録が無い番号の指定は `also` で組み立て済みなので、`after` には渡さない
            left = numbers - deleted.keys() - rest
            later = list(dict.fromkeys(after(local, frozenset(left)))) if left else []
            # 履歴の本文を読まなかった（読む候補が無かった）ときは、`also` の指定もここで読む
            more = [name for name in dict.fromkeys([*extra, *later]) if name not in read]
            read.update(zip(more, reader(*more)))
            return deleted, read
    except GitError as exc:
        # 古い git（`--diff-merges=remerge` を受けない）は見分けない（決定 13）。取得しても直らないので、先にバージョンを確かめさせる
        raise RequirementsError(
            "precondition",
            f"{exc}。`git --version` が 2.36 より前なら git を 2.36 以上へ更新し、そうでなければ `git fetch` で取得してから打ち直す",
        ) from None
