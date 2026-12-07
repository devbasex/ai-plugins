"""履歴から要求仕様書の最終版を選ぶ（#4735 の決定 2。設計書の「消えた要求仕様書の最終版の選び方」）。

squash マージと確定仕様化で要求仕様書はツリーから消えるので、消した側の内容を git の履歴から選ぶ。要求仕様書と Issue は
1 対 1 なので（決定 11）、番号ごとに読むのは番号のパスの削除だけである。見つけた順では決めず、調べる履歴をすべて読んでから
1 つに決める。決められなければ `RequirementsError("precondition")` で止まる。
祖先の判定は読み出した親の表をメモリ上でたどるので、削除の候補が増えても git の起動は増えない。
履歴は書き換えないので、番号ごとに新しい形（`issues/<番号>/requirements.md`）と旧い形（`issues/issue-<番号>-requirements.md`）の
両方を候補にする（#5300 の決定 3「履歴を読む経路」）。旧い形を消したコミットが同じ番号の新しい形を残すなら、配置の変更であって削除でない。
履歴と本文は利用者の設定と置換参照を読まない同じ環境（`Git.isolated`）で読み、手元に無いオブジェクトは取得せずに止まる。
"""

from __future__ import annotations

import contextlib
import functools
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any, NamedTuple, Optional, TypeVar

from ndf import contracts
from ndf.adapters.git import REGULAR_MODES, Git, GitError, LogEntry, mask_urls
from ndf.core import issue_docs
from ndf.core.requirements_decide import Doc, RequirementsError, parse_doc

# 結果 JSON の `source` の値。並びはスキーマの列挙のとおりで、最後の `release` はリリースで本番へ入れた内容の読み出しが使う
SOURCES: tuple[str, ...] = tuple(
    contracts.load_json("schemas/io/records.result.schema.json")["properties"]["items"]["items"]["properties"]["source"]["enum"]
)
RELEASE = SOURCES[-1]

# `git ls-tree` の、ディレクトリのエントリのモード
_TREE_MODE = "040000"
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
        self._without_moves()

    def _specs(self, tip: Optional[str]) -> Iterable[str]:
        """通常ファイルの削除直前の内容と、比べるコミットの `issues/` のツリーと番号ごとの Issue のディレクトリのツリー。

        比べるのは、削除したコミットと親が 3 つ以上のマージとそれぞれの親、`tip`。ツリーはどれも同じ読み出しに入れる
        （コミットごとに `ls-tree` を起動しない）。
        """
        yield from (self.deletions[path][commit] for (path, commit), mode in self.modes.items() if mode in REGULAR_MODES)
        deleted = [commit for commits in self.deletions.values() for commit in commits]
        commits = [at for commit in (*deleted, *self.octopus) for at in (commit, *self.parents_of(commit))]
        if commits and tip is not None:
            commits.append(tip)
        for at in dict.fromkeys(commits):
            yield f"{at}:{issue_docs.folder()}"
            yield from (f"{at}:{issue_docs.folder()}/{n}" for n in sorted(self.numbers))

    def tree(self, commit: str) -> Mapping[str, tuple[str, str]]:
        got = self.found.get(f"{commit}:{issue_docs.folder()}")
        return got[1] if got is not None and got[0] == "tree" else {}

    def entry(self, commit: str, path: str) -> Optional[tuple[str, str]]:
        """`commit` のツリーの `path` の（モード・id）。無ければ None。`path` は `issues/<名前>` か `issues/<番号>/<名前>`。

        Issue のディレクトリのツリーが、一覧にエントリがあるのに読めないとき（部分クローンで欠けた）は止まる。
        """
        head, sep, tail = path.removeprefix(issue_docs.folder() + "/").partition("/")
        top = self.tree(commit).get(head)
        if not sep or top is None:
            return top if not sep else None
        sub = self.found.get(f"{commit}:{issue_docs.folder()}/{head}")
        if sub is None and top[0] == _TREE_MODE:
            raise RequirementsError(
                "precondition", f"コミット {commit} の {issue_docs.folder()}/{head} を読めない。`git fetch` の後で実行する"
            )
        return sub[1].get(tail) if sub is not None and sub[0] == "tree" else None

    def held(self, commit: str) -> set[str]:
        """`commit` のツリーにある、調べる番号の要求仕様書のパス（新旧の形）の集合。有無を見るだけで、モードは問わない。順序は呼び出し元が決める。"""
        return {path for path in _paths(self.numbers) if self.entry(commit, path) is not None}

    def _without_moves(self) -> None:
        """旧い形を消したコミットのうち、結果のツリーに同じ番号の新しい形があるもの（配置の変更）を、削除から外す。

        新しい形を同じコミットで足したか、前のコミットから置いてあったかは問わない。
        """
        for number in self.numbers:
            new, legacy = issue_docs.requirements_pair(number)
            if legacy not in self.deletions:
                continue
            kept = {c: blob for c, blob in self.deletions[legacy].items() if self.entry(c, new) is None}
            if kept:
                self.deletions[legacy] = kept
            else:
                del self.deletions[legacy]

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
        new, legacy = issue_docs.requirements_pair(number)
        for merge in self.octopus:
            # 新しい形を持つマージが旧い形を消したのは、配置の変更で捨てたのではない
            if self.entry(merge, new) is not None:
                continue
            for path in (new, legacy):
                if self._deleted_undecided(merge, path, starts):
                    raise _undecidable("3 親以上のマージは再マージの差分が出ず、消した内容を特定できない", {path: {merge: ""}})

    def _deleted_undecided(self, merge: str, path: str, starts: Starts) -> bool:
        """`merge` が持たない `path` を親のどれかが持ち、消した内容を特定できないか。"""
        if self.entry(merge, path) is not None:
            return False
        return any(self.entry(parent, path) is not None for parent in self.parents_of(merge)) and self._undecided(merge, path, starts)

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

    def last_deletion(self, number: int, starts: Starts) -> Optional[tuple[str, list[str]]]:
        """番号の要求仕様書を消したパスと、その削除のコミット。無ければ None。

        新旧の形の削除を番号でまとめ、`heads` の履歴を先に探し、どちらの形の削除も無いときだけ `fallback` の履歴を探す（パスごとに
        履歴を選ぶと、新旧で優先する履歴が混ざり、承認済みのコミットの本文より別のバージョンを採るため）。同じ履歴に新旧の両方の削除があれば、
        履歴の上で後の形を採る。同じコミットで両方を消したなら、削除の前のツリーに `chosen_path` を当てて決める。
        優先する履歴の削除の後で、同じ番号の文書（新旧どちらの形でも）を作り直していれば、その履歴の削除は最終版でないので
        次の履歴を探す。次の履歴では、優先する履歴から届く削除（共通の履歴の古い削除など）を候補から外す。外した後に削除が
        残らなければ、優先する履歴の削除を採る。
        """
        found: dict[str, list[str]] = {}
        seen: frozenset[str] = frozenset()
        for history in (starts.heads, starts.fallback):
            on = self.reachable(tuple(history))
            here = {
                path: commits
                for path in reversed(issue_docs.requirements_pair(number))
                if path in self.deletions and (commits := [c for c in self.deletions[path] if c in on and c not in seen])
            }
            if here:
                found = here
                if not self._recreated(number, here, on):
                    break
            seen = on
        if len(found) < 2:
            return next(iter(found.items()), None)
        (first, before), (second, after) = found.items()
        for later, commits, olds in ((second, after, before), (first, before, after)):
            if all(any(self._deleted_after(old, c, number, later) for c in commits) for old in olds):
                return later, list(commits)
        raise _undecidable("新旧の形の削除の前後が分からない", {path: self.deletions[path] for path in found})

    def _recreated(self, number: int, found: Mapping[str, Sequence[str]], on: frozenset[str]) -> bool:
        """`on` の履歴に、`found` のすべての削除より後で番号の文書（新旧どちらの形でも）を足すか変えたコミットがあるか。"""
        deleted = [c for commits in found.values() for c in commits]
        return any(
            t.status != "D" and t.commit in on and all(c in self.ancestors(t.commit) for c in deleted)
            for path in issue_docs.requirements_pair(number)
            for t in (self.by_path[path] if path in self.by_path else ())
        )

    def _deleted_after(self, old: str, commit: str, number: int, later: str) -> bool:
        """`commit` の削除が `old` の削除より後か。同じコミットなら、削除の前のツリーで `chosen_path` が `later` を採るとき後とみなす。"""
        if old != commit:
            return old in self.ancestors(commit)
        pair = issue_docs.requirements_pair(number)
        before = {path for path in pair if any(self.entry(parent, path) is not None for parent in self.parents_of(commit))}
        return issue_docs.chosen_path(*pair, before)[0] == later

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
    """番号の要求仕様書のパス（新しい形と旧い形の両方）から番号への表。履歴のパスはこの表と一致するものだけを読み、パスから番号を判定しない。

    一致だけを見るので、末尾に改行を持つ名前（`cat-file` の指定の行を崩す）も読まない。同じ名前（`requirements.md`）を
    2 つの番号が持つコミットでも、パス全体で見るので番号を取り違えない。
    """
    return {path: n for n in numbers for path in issue_docs.requirements_pair(n)}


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
        picked = history.last_deletion(number, starts)
        if picked is not None:
            out[number] = history.last_content(*picked)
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
    with _git_stops():
        shallow, objects, head = git.history_start()
        same = head == base
        if shallow and not same:
            raise _shallow()
        with git.isolated(objects, len(head)) as local:
            log = [] if same else local.name_status_log([head], [base])
            return _read_history(local, log, numbers, Starts([head], tip=head), also, after)


def _read_history(
    local: Git,
    log: Sequence[LogEntry],
    numbers: frozenset[int],
    starts: Starts,
    also: Callable[[Git, frozenset[int]], Sequence[str]],
    after: Callable[[Git, frozenset[int]], Sequence[str]],
) -> tuple[dict[int, Deleted], dict[str, Optional[tuple[str, Any]]]]:
    """`log`（`name_status_log` の結果）から番号ごとの最終版を選び、`also`・`after` の指定と一緒に `cat-file` の起動 1 回以下で読む。

    `branch_deleted_reading` と `release_docs` が共有する。引数の意味は `branch_deleted_reading` と同じ。
    """
    with local.object_reader() as reader:
        # 照会の番号のパスだけを 1 回で絞り、削除の記録の有無と最終版の選択の両方に使う。`Touch` は絞った変更だけに作る
        wanted = _paths(numbers)
        files = _within(((commit, f) for commit, _, changed in log for f in changed), wanted, lambda item: item[1][1])
        touches = [Touch(commit, path, status, old, mode) for commit, (status, path, old, mode) in files]
        removed = {wanted[t.path] for t in touches if t.status == "D"}
        rest = numbers - removed
        extra = list(dict.fromkeys(also(local, rest))) if rest else []
        parents = {commit: above for commit, above, _ in log}
        read: dict[str, Optional[tuple[str, Any]]] = {}

        def objects_with_extra(specs: Sequence[str]) -> list[Optional[tuple[str, Any]]]:
            asked = set(specs)
            names = [*specs, *(name for name in extra if name not in asked)]
            got = reader(*names)
            read.update(zip(names, got))
            return got[: len(specs)]

        history = _History(touches, parents, numbers, objects_with_extra, starts.tip)
        deleted = _choose(history, numbers, starts)
        # 削除の記録が無い番号の指定は `also` で組み立て済みなので、`after` には渡さない
        left = numbers - deleted.keys() - rest
        later = list(dict.fromkeys(after(local, frozenset(left)))) if left else []
        # 履歴の本文を読まなかった（読む候補が無かった）ときは、`also` の指定もここで読む
        more = [name for name in dict.fromkeys([*extra, *later]) if name not in read]
        read.update(zip(more, reader(*more)))
        return deleted, read


def _shallow() -> RequirementsError:
    return RequirementsError("precondition", "履歴が浅いので消えた要求仕様書を探せない。`git fetch --unshallow` の後で打ち直す")


@contextlib.contextmanager
def _git_stops() -> Iterator[None]:
    """git の失敗を `precondition` にする。"""
    try:
        yield
    except GitError as exc:
        # 古い git（`--diff-merges=remerge` を受けない）は見分けない（決定 13）。取得しても直らないので、先にバージョンを確かめさせる
        raise RequirementsError(
            "precondition",
            f"{exc}。`git --version` が 2.36 より前なら git を 2.36 以上へ更新し、そうでなければ `git fetch` で取得してから打ち直す",
        ) from None


class _Shas(NamedTuple):
    """対応の記録の SHA。`heads` は PR の head（`release_head` と `runs` の `head`）、`starts` は `git log` の始点、`oldest` は最も古く
    マージされた PR の `base`（無ければ None）。"""

    commit: str
    heads: tuple[str, ...]
    starts: tuple[str, ...]
    oldest: Optional[str]


def _shas(mapping: Mapping[str, Any], oldest: Optional[str]) -> _Shas:
    """対応の記録（`acceptance` の JSON）から、読み出しに使う SHA を取り出す。"""
    runs = mapping["runs"]
    release_head = mapping["release_head"] if "release_head" in mapping and mapping["release_head"] else None
    heads: tuple[str, ...] = tuple(dict.fromkeys([*([release_head] if release_head else []), *(str(r["head"]) for r in runs)]))
    starts: tuple[str, ...] = tuple(dict.fromkeys([str(mapping["commit"]), *heads, *(str(r["base"]) for r in runs)]))
    return _Shas(mapping["commit"], heads, starts, oldest)


class Released(list[Doc]):
    """`release_docs` の結果。並びは番号の順の `Doc`。`warnings` は、本番へ入れたコミットに新旧の形が並んで残り、新しい形を採った注意。"""

    warnings: tuple[str, ...] = ()


def release_docs(git: Git, remote: str, mapping: Mapping[str, Any], numbers: frozenset[int], repo: str, oldest: Optional[str]) -> Released:
    """対応の記録 `mapping`（`acceptance` の JSON）の本番へ入れたコミットと PR の head から、本番へ入れた要求仕様書を番号の順に返す。

    履歴は、最も古くマージされた PR の `base`（`oldest`。呼び出し元が記録から選ぶ。無ければ None）より後を読む。

    本番へ入れたコミットのツリーにあればその内容、確定仕様化で消えていれば PR の head の履歴（無ければ本番へ入れたコミットの
    履歴）の削除直前の内容を返す。どちらにも無い番号は返さない（呼び出し元が番号の差で扱う）。手元に無い SHA だけを、SHA を
    指定した `git fetch` 1 回で取得し、取得できなければ `precondition`。git の起動は、有無の確かめ・取得・`git log`・ツリーの
    一覧・内容の読み出しの各 1 回以下で、PR と Issue の数によらない。手元のブランチとベースブランチは読まない。
    本番へ入れたコミットに新旧の形が並んで残っていれば、`chosen_path` の警告を結果の `warnings` に入れる。
    """
    if not numbers:
        return Released()
    shas = _shas(mapping, oldest)
    paths = [path for n in sorted(numbers) for path in issue_docs.requirements_pair(n)]
    with _git_stops():
        shallow, objects, _ = git.history_start()
        if shallow:
            raise _shallow()
        with git.isolated(objects, len(shas.commit)) as local:
            _fetch_lacking(git, local, remote, shas.starts)
            listed = {path: (mode, object_id) for mode, _, object_id, path in local.tree_entries(shas.commit, *paths)}
            log = local.name_status_log(shas.starts, [shas.oldest] if shas.oldest else [])
            picks = {n: issue_docs.chosen_path(*issue_docs.requirements_pair(n), listed) for n in sorted(numbers)}
            chosen = {path for path, _ in picks.values() if path is not None}
            in_tree = [object_id for path, (mode, object_id) in listed.items() if path in chosen and mode in REGULAR_MODES]
            starts = Starts(shas.heads, (shas.commit,), shas.commit)
            deleted, read = _read_history(local, log, numbers, starts, lambda _l, _r: in_tree, lambda _l, _r: in_tree)
    out = Released(_release_found(shas.commit, numbers, listed, deleted, read, repo))
    out.warnings = tuple(warning for _, warning in picks.values() if warning is not None)
    return out


def _fetch_lacking(git: Git, local: Git, remote: str, shas: Sequence[str]) -> None:
    """`shas` のうち手元に無いものだけを、SHA を指定した 1 回の `git fetch` で取得する。取得できなければ `precondition`。"""
    lacking = local.missing_objects(shas)
    if not lacking:
        return
    done = git.fetch_commits(remote, sorted(lacking))
    if done.returncode != 0:
        detail = f"記録のコミット {'・'.join(sorted(lacking))} を {remote} から取得できない: {mask_urls(done.stderr.strip())}"
        raise RequirementsError("precondition", f"{detail}。取得できる環境で打ち直す")


def _release_found(
    commit: str,
    numbers: frozenset[int],
    listed: Mapping[str, tuple[str, str]],
    deleted: Mapping[int, Deleted],
    read: Mapping[str, Optional[tuple[str, Any]]],
    repo: str,
) -> list[Doc]:
    """`release_docs` の番号ごとの `Doc`。ツリーにあればツリーの内容、無ければ消えた最終版。"""
    out = []
    for number in sorted(numbers):
        path = issue_docs.chosen_path(*issue_docs.requirements_pair(number), listed)[0]
        if path is not None:
            mode, object_id = listed[path]
            if mode not in REGULAR_MODES:
                raise _not_regular(path, commit)
            got = read.get(object_id)
            if got is None or got[0] != "blob":
                raise RequirementsError("precondition", f"コミット {commit} の {path} の内容が手元に無い。`git fetch` の後で打ち直す")
            out.append(parse_doc(path, got[1], source=RELEASE, commit=commit, repo=repo))
        elif number in deleted:
            gone = deleted[number]
            out.append(parse_doc(gone.path, gone.raw, source=RELEASE, commit=gone.commit, repo=repo))
    return out
