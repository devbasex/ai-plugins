"""履歴から要求仕様書の最終版を選ぶ（#4735 の決定 2。設計書の「消えた要求仕様書の最終版の選び方」）。

squash マージと確定仕様化で要求仕様書はツリーから消えるので、消した側の内容を git の履歴から選ぶ。見つけた順では
決めず、調べる履歴をすべて読んでから 1 つに決める。決められなければ `RequirementsError("precondition")` で止まる。
祖先の判定は読み出した親の表をメモリ上でたどるので、削除の候補が増えても git の起動は増えない。
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import NamedTuple, Optional

from ndf.adapters.git import Git, GitError
from ndf.core import issue_docs
from ndf.core.requirements_decide import RequirementsError

_Blobs = Callable[[Sequence[str]], list[Optional[bytes]]]


class Touch(NamedTuple):
    """履歴の中で要求仕様書を変えた 1 件。`status` は `A`・`M`・`D`、`old` は変更前の blob の id。"""

    commit: str
    path: str
    status: str
    old: str


class Deleted(NamedTuple):
    """消えた要求仕様書の最終版。`commit` はそのパスにその内容があるコミット。"""

    commit: str
    raw: bytes


class _History:
    """1 回の照会の結果と、候補をまとめて 1 回で読んだ内容。"""

    def __init__(
        self,
        touches: Sequence[Touch],
        parents: Mapping[str, tuple[str, ...]],
        numbers: frozenset[int],
        blobs: _Blobs,
    ) -> None:
        self.parents = parents
        self.touches = [t for t in touches if _issues(t.path) & numbers]
        # パスごとの、削除したコミットと削除直前の blob の id
        self.deletions: dict[str, dict[str, str]] = {}
        for t in self.touches:
            if t.status == "D":
                self.deletions.setdefault(t.path, {})[t.commit] = t.old
        self.ancestors = functools.cache(lambda commit: self.reachable(self.parents_of(commit)))
        paths = sorted({t.path for t in self.touches})
        self.others = {p: [o for o in paths if o != p and _issues(o) & _issues(p) & numbers] for p in self.deletions}
        specs = list(dict.fromkeys(self._specs()))
        self.found = dict(zip(specs, blobs(specs))) if specs else {}

    def _specs(self) -> Iterable[str]:
        """削除直前の内容、親が持つ内容、削除したコミットのツリーにある同じ番号の別の要求仕様書。"""
        for path, commits in self.deletions.items():
            for commit, old in commits.items():
                yield old
                yield from (f"{parent}:{path}" for parent in self.parents_of(commit))
                yield from (f"{commit}:{other}" for other in self.others[path])

    def parents_of(self, commit: str) -> tuple[str, ...]:
        """調べた範囲の外のコミットは、親を持たないものとして読む。"""
        return self.parents[commit] if commit in self.parents else ()

    def reachable(self, starts: Iterable[str]) -> frozenset[str]:
        """`starts` とその祖先（調べた範囲の中）。"""
        seen: set[str] = set()
        todo = list(starts)
        while todo:
            commit = todo.pop()
            if commit not in seen:
                seen.add(commit)
                todo.extend(self.parents_of(commit))
        return frozenset(seen)

    def is_old_version(self, path: str, number: int) -> bool:
        """統合・分割で消えた旧版か。ほかの削除より前の削除（消して戻した経過）は見ない。"""
        others = [o for o in self.others[path] if number in _issues(o)]
        commits = self.deletions[path]
        latest = [c for c in commits if not any(c in self.ancestors(later) for later in commits)]
        added = [t.commit for t in self.touches if t.status == "A" and t.path in others]
        return any(
            any(self.found.get(f"{c}:{o}") is not None for o in others) or any(c in self.ancestors(a) for a in added) for c in latest
        )

    def last_content(self, path: str, heads: Sequence[str], fallback: Sequence[str]) -> Optional[Deleted]:
        """`path` の削除直前の内容。`heads` の履歴に削除が 1 つも無いときだけ `fallback` の履歴を読む。"""
        deleted = self.deletions[path]
        on_heads = self.reachable(heads)
        commits = [c for c in deleted if c in on_heads]
        if not commits:
            on_fallback = self.reachable(fallback)
            commits = [c for c in deleted if c in on_fallback]
        if not commits:
            return None
        if len({deleted[c] for c in commits}) > 1:
            commits = [c for c in commits if all(o == c or o in self.ancestors(c) for o in commits)]
            if not commits:
                raise _undecidable("前後の分からない削除で内容が違う", {path: self.deletions[path]})
        raw = self.found.get(deleted[commits[0]])
        for commit in commits:
            for parent in self.parents_of(commit):
                if raw is not None and self.found.get(f"{parent}:{path}") == raw:
                    return Deleted(parent, raw)
        raise _undecidable("削除直前の内容を持つコミットが無い（マージの解消で両側の直しを消した）", {path: self.deletions[path]})


def _issues(path: str) -> frozenset[int]:
    # 末尾に改行を持つ名前は `cat-file` の指定の行を崩すので読まない
    return issue_docs.requirements_issues(path) if path.endswith(".md") else frozenset()


def _undecidable(reason: str, candidates: Mapping[str, Mapping[str, str]]) -> RequirementsError:
    listed = "、".join(f"{path}（削除コミット {'・'.join(commits)}）" for path, commits in sorted(candidates.items()))
    return RequirementsError("precondition", f"消えた要求仕様書の最終版を決められない: {reason}: {listed}。要求仕様書を置き直して打ち直す")


def final_version(
    touches: Sequence[Touch],
    parents: Mapping[str, tuple[str, ...]],
    numbers: frozenset[int],
    heads: Sequence[str],
    fallback: Sequence[str],
    blobs: _Blobs,
) -> dict[str, Deleted]:
    """番号ごとに 1 つの削除直前の内容を選び、パスをキーにして返す（削除の無い番号は含めない）。

    `touches` は調べる履歴をすべて読み終えたもの、`parents` はその範囲のすべてのコミットの親。`blobs` は 1 回だけ呼ぶ。
    """
    history = _History(touches, parents, numbers, blobs)
    out: dict[str, Deleted] = {}
    for number in sorted(numbers):
        left = [p for p in history.deletions if number in _issues(p) and not history.is_old_version(p, number)]
        if len(left) > 1:
            raise _undecidable(f"#{number} の要求仕様書が 2 つ以上残る", {p: history.deletions[p] for p in left})
        found = history.last_content(left[0], heads, fallback) if left else None
        if found is not None:
            out[left[0]] = found
    return out


def branch_deleted(git: Git, base: str, numbers: frozenset[int]) -> dict[str, Deleted]:
    """`<base>..HEAD` で消えた要求仕様書の最終版を返す。`base` はコミットの完全な SHA。

    git を読めない・履歴が浅いときは `RequirementsError("precondition")`。
    """
    try:
        if git.is_shallow():
            raise RequirementsError("precondition", "履歴が浅いので消えた要求仕様書を探せない。`git fetch --unshallow` の後で打ち直す")
        head = git.rev_parse("HEAD")
        log = git.name_status_log([head], [base])
        touches = [Touch(commit, path, status, old) for commit, _, files in log for status, path, old in files]
        parents = {commit: above for commit, above, _ in log}
        return final_version(touches, parents, numbers, [head], [], lambda specs: git.blobs(*specs))
    except GitError as exc:
        raise RequirementsError("precondition", f"{exc}。`git fetch` で取得してから打ち直す") from None
